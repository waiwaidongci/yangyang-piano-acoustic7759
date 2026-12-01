import threading

import pytest

from src.services import transmission

from .factories import piano_rows

THRESHOLD = 0.82


def create_shift(client, headers, name, quota):
    response = client.post("/api/transmission-shifts", json={"name": name, "quota": quota}, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


def add_room(client, headers, shift_id, label, dataset_id, key=None):
    request_headers = dict(headers)
    if key is not None:
        request_headers["Idempotency-Key"] = key
    return client.post(
        f"/api/transmission-shifts/{shift_id}/rooms",
        json={"label": label, "dataset_id": dataset_id},
        headers=request_headers,
    )


def test_shift_creation_permissions_and_readback(client, auth):
    analyst = auth("analyst")
    reader = auth("reader")

    denied = client.post("/api/transmission-shifts", json={"name": "no-perm", "quota": 100}, headers=reader)
    assert denied.status_code == 403

    unauth = client.post("/api/transmission-shifts", json={"name": "no-auth", "quota": 100})
    assert unauth.status_code == 401

    shift = create_shift(client, analyst, "morning-shift", 1000)
    assert shift["quota"] == 1000

    duplicate = client.post("/api/transmission-shifts", json={"name": "morning-shift", "quota": 500}, headers=analyst)
    assert duplicate.status_code == 409

    listing = client.get("/api/transmission-shifts", headers=reader).json()
    assert any(item["id"] == shift["id"] for item in listing)

    detail = client.get(f"/api/transmission-shifts/{shift['id']}", headers=reader).json()
    assert detail["used_quota"] == 0
    assert detail["remaining_quota"] == 1000
    assert detail["rooms"] == []


def test_room_charge_is_keys_times_components_and_passes_gate(client, auth, make_dataset):
    headers = auth("analyst")
    dataset = make_dataset("room-batch-a", piano_rows("a", 60))
    shift = create_shift(client, headers, "charge-shift", 10_000)

    response = add_room(client, headers, shift["id"], "room-a", dataset["id"])
    assert response.status_code == 201, response.text
    room = response.json()
    assert room["key_count"] == dataset["row_count"]
    assert room["cost"] == room["key_count"] * room["components"]
    assert room["variance_kept"] >= THRESHOLD
    assert room["eligible"] is True
    assert room["state"] == "allocated"

    detail = client.get(f"/api/transmission-shifts/{shift['id']}", headers=headers).json()
    assert detail["used_quota"] == room["cost"]
    assert detail["remaining_quota"] == shift["quota"] - room["cost"]

    readback = client.get(f"/api/transmission-shifts/rooms/{room['id']}", headers=headers).json()
    assert readback["components"] == room["components"]
    assert readback["allocation_token"] == room["allocation_token"]
    assert readback["remaining_quota"] == detail["remaining_quota"]


def test_tight_quota_rejects_room_that_cannot_fit(client, auth, make_dataset):
    headers = auth("analyst")
    # Two-factor data needs k>=2 to clear the gate, so the cheapest feasible cost is 2*n.
    dataset = make_dataset("tight-batch", piano_rows("t", 40))
    shift = create_shift(client, headers, "tight-shift", 50)  # < 2*40 = 80

    response = add_room(client, headers, shift["id"], "room-t", dataset["id"])
    assert response.status_code == 409
    assert response.json()["code"] == "quota_exhausted"

    detail = client.get(f"/api/transmission-shifts/{shift['id']}", headers=headers).json()
    assert detail["used_quota"] == 0
    assert detail["rooms"] == []


def test_collect_freezes_dimensions_and_retry_does_not_recharge(client, auth, make_dataset):
    headers = auth("analyst")
    dataset = make_dataset("freeze-batch", piano_rows("f", 60))
    shift = create_shift(client, headers, "freeze-shift", 10_000)
    room = add_room(client, headers, shift["id"], "room-f", dataset["id"]).json()

    body = {"allocation_token": room["allocation_token"], "components": room["components"], "payload": {"sample": 1}}
    first = client.post(f"/api/transmission-shifts/rooms/{room['id']}/samples", json=body, headers=headers)
    assert first.status_code == 202, first.text
    receipt = first.json()
    assert receipt["accepted"] is True
    assert receipt["state"] == "collected"
    assert receipt["components"] == room["components"]

    before_remaining = receipt["shift_remaining_quota"]
    retry = client.post(f"/api/transmission-shifts/rooms/{room['id']}/samples", json=body, headers=headers)
    assert retry.status_code == 202
    assert retry.json()["shift_remaining_quota"] == before_remaining  # no double charge

    # A different, still-valid dimension must be refused as a stale allocation.
    mismatched_dim = room["components"] - 1 if room["components"] > 1 else room["components"] + 1
    wrong_dim = dict(body, components=mismatched_dim)
    assert client.post(
        f"/api/transmission-shifts/rooms/{room['id']}/samples", json=wrong_dim, headers=headers
    ).status_code == 409

    # A later room admission must not move the collected room's frozen dimensions.
    other = make_dataset("freeze-batch-2", piano_rows("g", 60))
    add_room(client, headers, shift["id"], "room-g", other["id"]).raise_for_status()
    frozen = client.get(f"/api/transmission-shifts/rooms/{room['id']}", headers=headers).json()
    assert frozen["components"] == room["components"]
    assert frozen["cost"] == room["cost"]
    assert frozen["state"] == "collected"


def test_sample_against_rearranged_allocation_is_returned(client, auth, make_dataset):
    headers = auth("analyst")
    dataset_a = make_dataset("rearrange-a", piano_rows("ra", 40))
    dataset_b = make_dataset("rearrange-b", piano_rows("rb", 80))
    # The small room climbs to a high dimension; the large room then squeezes it down.
    shift = create_shift(client, headers, "rearrange-shift", 480)
    room_a = add_room(client, headers, shift["id"], "room-a", dataset_a["id"]).json()
    original_token = room_a["allocation_token"]
    assert room_a["components"] == 5

    add_room(client, headers, shift["id"], "room-b", dataset_b["id"]).raise_for_status()
    moved = client.get(f"/api/transmission-shifts/rooms/{room_a['id']}", headers=headers).json()
    assert moved["allocation_token"] != original_token
    assert moved["components"] < room_a["components"]

    stale = client.post(
        f"/api/transmission-shifts/rooms/{room_a['id']}/samples",
        json={"allocation_token": original_token, "components": room_a["components"], "payload": {"x": 1}},
        headers=headers,
    )
    assert stale.status_code == 409
    assert stale.json()["code"] == "allocation_stale"


def test_revoke_frees_quota_and_collected_room_cannot_be_revoked(client, auth, make_dataset):
    headers = auth("analyst")
    ds_a = make_dataset("revoke-a", piano_rows("va", 40))
    ds_b = make_dataset("revoke-b", piano_rows("vb", 40))
    shift = create_shift(client, headers, "revoke-shift", 10_000)
    room_a = add_room(client, headers, shift["id"], "room-a", ds_a["id"]).json()
    room_b = add_room(client, headers, shift["id"], "room-b", ds_b["id"]).json()

    detail = client.get(f"/api/transmission-shifts/{shift['id']}", headers=headers).json()
    used_before = detail["used_quota"]

    revoked = client.post(f"/api/transmission-shifts/rooms/{room_b['id']}/revoke", headers=headers)
    assert revoked.status_code == 200
    assert revoked.json()["state"] == "revoked"

    after = client.get(f"/api/transmission-shifts/{shift['id']}", headers=headers).json()
    assert after["used_quota"] == used_before - room_b["cost"]
    assert after["remaining_quota"] == shift["quota"] - after["used_quota"]
    assert all(room["id"] != room_b["id"] or room["state"] == "revoked" for room in after["rooms"])

    # Collect room A, then revocation must be refused.
    body = {"allocation_token": room_a["allocation_token"], "components": room_a["components"], "payload": {}}
    client.post(f"/api/transmission-shifts/rooms/{room_a['id']}/samples", json=body, headers=headers).raise_for_status()
    assert client.post(f"/api/transmission-shifts/rooms/{room_a['id']}/revoke", headers=headers).status_code == 409


def test_sample_for_revoked_allocation_is_returned(client, auth, make_dataset):
    headers = auth("analyst")
    dataset = make_dataset("revoked-sample-batch", piano_rows("rs", 40))
    shift = create_shift(client, headers, "revoked-sample-shift", 10_000)
    room = add_room(client, headers, shift["id"], "room-rs", dataset["id"]).json()
    token = room["allocation_token"]

    assert client.post(f"/api/transmission-shifts/rooms/{room['id']}/revoke", headers=headers).status_code == 200
    stale = client.post(
        f"/api/transmission-shifts/rooms/{room['id']}/samples",
        json={"allocation_token": token, "components": room["components"], "payload": {"v": 1}},
        headers=headers,
    )
    assert stale.status_code == 409
    assert stale.json()["code"] == "allocation_stale"


def test_collected_room_is_excluded_from_rearrangement(client, auth, make_dataset):
    headers = auth("analyst")
    ds_a = make_dataset("fixed-a", piano_rows("fa", 40))
    ds_b = make_dataset("fixed-b", piano_rows("fb", 40))
    ds_c = make_dataset("fixed-c", piano_rows("fc", 40))
    shift = create_shift(client, headers, "fixed-shift", 10_000)
    room_a = add_room(client, headers, shift["id"], "room-a", ds_a["id"]).json()
    body = {"allocation_token": room_a["allocation_token"], "components": room_a["components"], "payload": {}}
    client.post(f"/api/transmission-shifts/rooms/{room_a['id']}/samples", json=body, headers=headers).raise_for_status()

    add_room(client, headers, shift["id"], "room-b", ds_b["id"]).raise_for_status()
    add_room(client, headers, shift["id"], "room-c", ds_c["id"]).raise_for_status()

    frozen = client.get(f"/api/transmission-shifts/rooms/{room_a['id']}", headers=headers).json()
    assert frozen["state"] == "collected"
    assert frozen["components"] == room_a["components"]
    assert frozen["cost"] == room_a["cost"]
    assert frozen["allocation_token"] == room_a["allocation_token"]


def test_revoke_rolls_back_when_rearrangement_cannot_satisfy_gate(client, auth, make_dataset, monkeypatch):
    from src.domain import allocation as allocation_module

    headers = auth("analyst")
    ds_a = make_dataset("rollback-a", piano_rows("rba", 40))
    ds_b = make_dataset("rollback-b", piano_rows("rbb", 40))
    shift = create_shift(client, headers, "rollback-shift", 10_000)
    room_b = add_room(client, headers, shift["id"], "room-b", ds_b["id"]).json()
    add_room(client, headers, shift["id"], "room-a", ds_a["id"]).raise_for_status()

    def boom(*_args, **_kwargs):
        raise allocation_module.QualityUnattainable("room-a")

    monkeypatch.setattr(allocation_module, "solve", boom)
    response = client.post(f"/api/transmission-shifts/rooms/{room_b['id']}/revoke", headers=headers)
    assert response.status_code == 422
    assert response.json()["code"] == "quality_unattainable"

    # The revocation must have rolled back: room B is still allocated, not revoked.
    after = client.get(f"/api/transmission-shifts/rooms/{room_b['id']}", headers=headers).json()
    assert after["state"] == "allocated"
    monkeypatch.undo()


def test_idempotency_key_dedupes_room_requests(client, auth, make_dataset):
    headers = auth("analyst")
    dataset = make_dataset("idem-batch", piano_rows("i", 40))
    shift = create_shift(client, headers, "idem-shift", 10_000)

    first = add_room(client, headers, shift["id"], "room-i", dataset["id"], key="key-123")
    second = add_room(client, headers, shift["id"], "room-i", dataset["id"], key="key-123")
    assert first.status_code == 201 and second.status_code == 201
    assert first.json()["id"] == second.json()["id"]

    conflict = add_room(client, headers, shift["id"], "room-other", dataset["id"], key="key-123")
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "request_key_conflict"


def test_concurrent_admissions_never_oversell_quota(client, auth, make_dataset, accounts):
    headers = auth("analyst")
    datasets = [make_dataset(f"conc-batch-{i}", piano_rows(f"c{i}", 40)) for i in range(5)]
    shift = create_shift(client, headers, "conc-shift", 350)  # 4 rooms fit at k=2, the 5th is rejected
    errors, room_ids = [], []
    barrier = threading.Barrier(len(datasets))
    actor_id = accounts["analyst"]["id"]

    def worker(index, dataset):
        from src.schemas.transmission import RoomInput
        from src.services import transmission as service

        barrier.wait()
        try:
            room = service.add_room(
                shift["id"], RoomInput(label=f"room-{index}", dataset_id=dataset["id"]), actor_id, None,
            )
            room_ids.append(room["id"])
        except Exception as exc:
            assert getattr(exc, "code", None) == "quota_exhausted"
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i, ds)) for i, ds in enumerate(datasets)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(errors) >= 1
    detail = client.get(f"/api/transmission-shifts/{shift['id']}", headers=headers).json()
    active = [room for room in detail["rooms"] if room["state"] == "allocated"]
    assert sum(room["cost"] for room in active) <= shift["quota"]
    assert len(active) == len(room_ids)
    assert all(room["eligible"] for room in active)
    # No room label was admitted twice under concurrent requests.
    assert len({room["label"] for room in active}) == len(active)


def test_concurrent_same_idempotency_key_never_500(client, auth, make_dataset, accounts):
    from src.schemas.transmission import RoomInput
    from src.services import transmission as service
    from src.errors import Problem

    headers = auth("analyst")
    dataset = make_dataset("race-batch", piano_rows("rk", 40))
    shift = create_shift(client, headers, "race-shift", 100_000)
    actor_id = accounts["analyst"]["id"]
    barrier = threading.Barrier(2)
    outcomes = []

    def worker(label):
        barrier.wait()
        try:
            room = service.add_room(
                shift["id"], RoomInput(label=label, dataset_id=dataset["id"]), actor_id, "shared-key",
            )
            outcomes.append((201, room["label"]))
        except Problem as exc:
            outcomes.append((exc.status, exc.code))
        except Exception as exc:  # pragma: no cover - must not happen
            outcomes.append(("unexpected", type(exc).__name__))

    threads = [threading.Thread(target=worker, args=(f"room-{i}",)) for i in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(outcomes) == 2
    # Exactly one admission succeeds; the loser gets a 409 conflict, never a 500.
    assert sorted(status for status, _ in outcomes) == [201, 409]
    conflict_codes = {detail for status, detail in outcomes if status == 409}
    assert conflict_codes <= {"request_key_conflict", "room_label_conflict"}
    detail = client.get(f"/api/transmission-shifts/{shift['id']}", headers=headers).json()
    assert len([room for room in detail["rooms"] if room["state"] == "allocated"]) == 1
