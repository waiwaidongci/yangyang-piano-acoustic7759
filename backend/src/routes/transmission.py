from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query

from src.cache import write_allowed
from src.enums import Role
from src.errors import Problem
from src.principal import current_user, require
from src.schemas.transmission import (
    RoomInput,
    RoomItem,
    SampleInput,
    SampleReceipt,
    ShiftDetail,
    ShiftInput,
    ShiftItem,
)
from src.services import transmission

router = APIRouter(prefix="/transmission-shifts", tags=["Transmission shifts"])


@router.get("", response_model=list[ShiftItem])
def list_shifts(
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
    _user=Depends(current_user),
):
    return transmission.list_shifts(limit, offset)


@router.post("", response_model=ShiftItem, status_code=201)
def create_shift(data: ShiftInput, user=Depends(require(Role.ANALYST))):
    if not write_allowed(f"shift:{user['id']}", 20):
        raise Problem(429, "shift_limited", "Shift quota reached.")
    return transmission.create_shift(data, user["id"])


@router.get("/{shift_id}", response_model=ShiftDetail)
def shift_detail(shift_id: UUID, _user=Depends(current_user)):
    return transmission.shift_detail(shift_id)


@router.post("/{shift_id}/rooms", response_model=RoomItem, status_code=201)
def add_room(
    shift_id: UUID,
    data: RoomInput,
    user=Depends(require(Role.ANALYST)),
    key: Annotated[str | None, Header(alias="Idempotency-Key", min_length=1, max_length=96)] = None,
):
    if not write_allowed(f"room:{user['id']}", 30):
        raise Problem(429, "room_limited", "Room quota reached.")
    return transmission.add_room(shift_id, data, user["id"], key)


@router.get("/rooms/{room_id}", response_model=RoomItem)
def room_detail(room_id: UUID, _user=Depends(current_user)):
    return transmission.room_detail(room_id)


@router.post("/rooms/{room_id}/samples", response_model=SampleReceipt, status_code=202)
def collect_sample(room_id: UUID, data: SampleInput, user=Depends(require(Role.ANALYST))):
    if not write_allowed(f"sample:{user['id']}", 60):
        raise Problem(429, "sample_limited", "Sample quota reached.")
    return transmission.collect_sample(room_id, data, user["id"])


@router.post("/rooms/{room_id}/revoke", response_model=RoomItem)
def revoke_room(room_id: UUID, user=Depends(require(Role.ANALYST))):
    return transmission.revoke_room(room_id, user["id"])
