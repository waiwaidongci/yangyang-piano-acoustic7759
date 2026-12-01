from uuid import uuid4

from psycopg.types.json import Jsonb


SHIFT_SUMMARY = "id, name, quota, created_at"
ROOM_SUMMARY = (
    "id, shift_id, label, dataset_id, state, key_count, components, cost, "
    "curve, allocation_token, request_key, created_at, collected_at, revoked_at"
)


# --- shifts -----------------------------------------------------------------

def insert_shift(conn, name, quota, actor_id):
    return conn.execute(
        "INSERT INTO transmission_shifts(id,name,quota,created_by) VALUES (%s,%s,%s,%s) "
        f"RETURNING {SHIFT_SUMMARY}",
        (uuid4(), name, quota, actor_id),
    ).fetchone()


def get_shift(conn, shift_id, lock=False):
    suffix = " FOR UPDATE" if lock else ""
    return conn.execute(
        f"SELECT * FROM transmission_shifts WHERE id=%s{suffix}", (shift_id,),
    ).fetchone()


def get_shift_by_name(conn, name):
    return conn.execute(
        f"SELECT {SHIFT_SUMMARY} FROM transmission_shifts WHERE name=%s", (name,),
    ).fetchone()


def list_shifts(conn, limit, offset):
    return conn.execute(
        f"SELECT {SHIFT_SUMMARY} FROM transmission_shifts "
        "ORDER BY created_at DESC, id DESC LIMIT %s OFFSET %s",
        (limit, offset),
    ).fetchall()


# --- rooms ------------------------------------------------------------------

def insert_room(conn, shift_id, label, dataset_id, key_count, components, curve, token, actor_id, request_key):
    return conn.execute(
        """INSERT INTO studio_rooms(
            id, shift_id, label, dataset_id, state, key_count, components, curve,
            allocation_token, request_key, created_by
        ) VALUES (%s,%s,%s,%s,'allocated',%s,%s,%s,%s,%s,%s)
        RETURNING """ + ROOM_SUMMARY,
        (uuid4(), shift_id, label, dataset_id, key_count, components, Jsonb(curve),
         token, request_key, actor_id),
    ).fetchone()


def get_room(conn, room_id, lock=False):
    suffix = " FOR UPDATE" if lock else ""
    return conn.execute(
        f"SELECT {ROOM_SUMMARY} FROM studio_rooms WHERE id=%s{suffix}", (room_id,),
    ).fetchone()


def get_room_by_label(conn, shift_id, label):
    return conn.execute(
        f"SELECT {ROOM_SUMMARY} FROM studio_rooms WHERE shift_id=%s AND label=%s",
        (shift_id, label),
    ).fetchone()


def get_room_by_request_key(conn, actor_id, request_key):
    if request_key is None:
        return None
    return conn.execute(
        f"SELECT {ROOM_SUMMARY} FROM studio_rooms WHERE created_by=%s AND request_key=%s",
        (actor_id, request_key),
    ).fetchone()


def list_rooms(conn, shift_id):
    return conn.execute(
        f"SELECT {ROOM_SUMMARY} FROM studio_rooms WHERE shift_id=%s ORDER BY label, id",
        (shift_id,),
    ).fetchall()


def reassign(conn, room_id, components, token):
    return conn.execute(
        "UPDATE studio_rooms SET components=%s, allocation_token=%s "
        "WHERE id=%s RETURNING " + ROOM_SUMMARY,
        (components, token, room_id),
    ).fetchone()


def mark_collected(conn, room_id):
    return conn.execute(
        "UPDATE studio_rooms SET state='collected', collected_at=now() "
        "WHERE id=%s AND state='allocated' RETURNING " + ROOM_SUMMARY,
        (room_id,),
    ).fetchone()


def mark_revoked(conn, room_id):
    return conn.execute(
        "UPDATE studio_rooms SET state='revoked', revoked_at=now() "
        "WHERE id=%s AND state='allocated' RETURNING " + ROOM_SUMMARY,
        (room_id,),
    ).fetchone()
