from uuid import uuid4

from psycopg import errors as pg_errors

from src.database import pool
from src.domain import allocation
from src.domain.decision import RULE
from src.domain.allocation import AllocationError, QuotaExhausted
from src.enums import RoomState
from src.errors import Problem
from src.models import audit, datasets, transmission

THRESHOLD = RULE["threshold"]


def _variance(room):
    return next(
        option["variance_kept"] for option in room["curve"] if option["components"] == room["components"]
    )


def _totals(rooms):
    active = [room for room in rooms if room["state"] != RoomState.REVOKED]
    used = sum(room["cost"] for room in active)
    return used


def _room_view(room, quota, used):
    variance = _variance(room)
    return {
        **room,
        "used_quota": used,
        "remaining_quota": quota - used,
        "variance_kept": variance,
        "eligible": variance >= THRESHOLD,
    }


def create_shift(data, actor_id):
    with pool.connection() as conn:
        if transmission.get_shift_by_name(conn, data.name) is not None:
            raise Problem(409, "shift_name_conflict", "That shift name already identifies a quota pool.")
        shift = transmission.insert_shift(conn, data.name, data.quota, actor_id)
        audit.record(conn, actor_id, "shift.created", shift["id"], {"quota": data.quota})
    return shift


def list_shifts(limit, offset):
    with pool.connection() as conn:
        return transmission.list_shifts(conn, limit, offset)


def shift_detail(shift_id):
    with pool.connection() as conn:
        shift = transmission.get_shift(conn, shift_id)
        if shift is None:
            raise Problem(404, "shift_missing", "Transmission shift was not found.")
        rooms = transmission.list_rooms(conn, shift_id)
        used = _totals(rooms)
        return {
            **shift,
            "used_quota": used,
            "remaining_quota": shift["quota"] - used,
            "rooms": [_room_view(room, shift["quota"], used) for room in rooms],
        }


def room_detail(room_id):
    with pool.connection() as conn:
        room = transmission.get_room(conn, room_id)
        if room is None:
            raise Problem(404, "room_missing", "Piano room was not found.")
        shift = transmission.get_shift(conn, room["shift_id"])
        used = _totals(transmission.list_rooms(conn, room["shift_id"]))
        return _room_view(room, shift["quota"], used)


def _candidate_set(rooms):
    candidates = {}
    fixed_cost = 0
    for room in rooms:
        if room["state"] == RoomState.ALLOCATED:
            candidates[room["label"]] = {"key_count": room["key_count"], "curve": room["curve"]}
        elif room["state"] == RoomState.COLLECTED:
            fixed_cost += room["cost"]
    return candidates, fixed_cost


def _apply_solve(conn, rooms, solved):
    """Reassign rearrangeable rooms; rotate the token whenever dimensions move."""
    for room in rooms:
        if room["state"] != RoomState.ALLOCATED:
            continue
        new_components = solved[room["label"]]
        if new_components != room["components"]:
            transmission.reassign(conn, room["id"], new_components, uuid4())


def add_room(shift_id, data, actor_id, request_key):
    # Validate the batch and run the held-out curve before taking the write lock.
    with pool.connection() as conn:
        if transmission.get_shift(conn, shift_id) is None:
            raise Problem(404, "shift_missing", "Transmission shift was not found.")
        dataset = datasets.retrieve(conn, data.dataset_id)
        if dataset is None:
            raise Problem(404, "dataset_missing", "Observation batch was not found.")
    try:
        curve = allocation.option_curve(dataset["rows"])
    except AllocationError as error:
        raise Problem(422, "room_invalid", str(error)) from None

    with pool.connection() as conn:
        try:
            shift = transmission.get_shift(conn, shift_id, lock=True)
            if request_key is not None:
                prior = transmission.get_room_by_request_key(conn, actor_id, request_key)
                if prior is not None:
                    if (
                        prior["shift_id"] == shift_id
                        and prior["label"] == data.label
                        and prior["dataset_id"] == data.dataset_id
                    ):
                        rooms = transmission.list_rooms(conn, shift_id)
                        used = _totals(rooms)
                        return _room_view(prior, shift["quota"], used)
                    raise Problem(409, "request_key_conflict", "Use a different idempotency key for this room.")
            existing = transmission.get_room_by_label(conn, shift_id, data.label)
            if existing is not None:
                if existing["dataset_id"] == data.dataset_id:
                    rooms = transmission.list_rooms(conn, shift_id)
                    used = _totals(rooms)
                    return _room_view(existing, shift["quota"], used)
                raise Problem(409, "room_label_conflict", "That room label already identifies a different batch.")

            rooms = transmission.list_rooms(conn, shift_id)
            candidates, fixed_cost = _candidate_set(rooms)
            candidates[data.label] = {"key_count": dataset["row_count"], "curve": curve}
            try:
                solved = allocation.solve(candidates, fixed_cost, shift["quota"], THRESHOLD)
            except QuotaExhausted as error:
                raise Problem(409, "quota_exhausted", str(error)) from None
            except AllocationError as error:
                raise Problem(422, "quality_unattainable", str(error)) from None

            _apply_solve(conn, rooms, solved)
            room = transmission.insert_room(
                conn, shift_id, data.label, data.dataset_id, dataset["row_count"],
                solved[data.label], curve, uuid4(), actor_id, request_key,
            )
            audit.record(
                conn, actor_id, "room.allocated", room["id"],
                {"shift_id": str(shift_id), "components": room["components"], "cost": room["cost"]},
            )
            used = _totals(transmission.list_rooms(conn, shift_id))
            return _room_view(room, shift["quota"], used)
        except pg_errors.UniqueViolation as error:
            constraint = getattr(getattr(error, "diag", None), "constraint_name", "")
            if constraint == "studio_rooms_created_by_request_key_key":
                raise Problem(409, "request_key_conflict", "Use a different idempotency key for this room.") from None
            raise Problem(409, "room_label_conflict", "That room label already identifies a different batch.") from None


def _locked_room_and_shift(conn, room_id):
    room = transmission.get_room(conn, room_id, lock=True)
    if room is None:
        raise Problem(404, "room_missing", "Piano room was not found.")
    shift = transmission.get_shift(conn, room["shift_id"], lock=True)
    return room, shift


def collect_sample(room_id, data, actor_id):
    with pool.connection() as conn:
        room, shift = _locked_room_and_shift(conn, room_id)
        if room["state"] == RoomState.REVOKED or room["allocation_token"] != data.allocation_token:
            raise Problem(409, "allocation_stale", "Sample references a revoked or rearranged allocation. Return it.")
        if data.components != room["components"]:
            raise Problem(409, "allocation_stale", "Sample dimensions do not match the current allocation. Return it.")
        if room["state"] != RoomState.COLLECTED:
            room = transmission.mark_collected(conn, room_id)
            audit.record(conn, actor_id, "room.collected", room_id, {"components": room["components"], "cost": room["cost"]})
        used = _totals(transmission.list_rooms(conn, room["shift_id"]))
        return {
            "room_id": room["id"],
            "state": room["state"],
            "components": room["components"],
            "cost": room["cost"],
            "accepted": True,
            "shift_remaining_quota": shift["quota"] - used,
        }


def revoke_room(room_id, actor_id):
    with pool.connection() as conn:
        room, shift = _locked_room_and_shift(conn, room_id)
        if room["state"] != RoomState.ALLOCATED:
            raise Problem(409, "room_not_rearrangeable", "Only an allocated room can be revoked.")
        revoked = transmission.mark_revoked(conn, room_id)
        rooms = transmission.list_rooms(conn, room["shift_id"])
        candidates, fixed_cost = _candidate_set(rooms)
        if candidates:
            try:
                solved = allocation.solve(candidates, fixed_cost, shift["quota"], THRESHOLD)
            except AllocationError as error:
                raise Problem(422, "quality_unattainable", str(error)) from None
            _apply_solve(conn, rooms, solved)
        audit.record(conn, actor_id, "room.revoked", room_id, {"shift_id": str(room["shift_id"])})
        used = _totals(transmission.list_rooms(conn, room["shift_id"]))
        return _room_view(revoked, shift["quota"], used)
