from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from src.enums import RoomState


class ShiftInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=3, max_length=120, pattern=r"^[^/\\]+$")
    quota: int = Field(ge=1, le=1_000_000_000)


class RoomInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    label: str = Field(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9._-]+$")
    dataset_id: UUID


class SampleInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    allocation_token: UUID
    components: int = Field(ge=1, le=5)
    payload: dict = Field(default_factory=dict)


class ShiftItem(BaseModel):
    id: UUID
    name: str
    quota: int
    created_at: datetime


class RoomItem(BaseModel):
    id: UUID
    shift_id: UUID
    label: str
    dataset_id: UUID
    state: RoomState
    key_count: int
    components: int
    cost: int
    used_quota: int
    remaining_quota: int
    variance_kept: float
    eligible: bool
    allocation_token: UUID
    created_at: datetime
    collected_at: datetime | None
    revoked_at: datetime | None


class ShiftDetail(ShiftItem):
    remaining_quota: int
    used_quota: int
    rooms: list[RoomItem]


class SampleReceipt(BaseModel):
    room_id: UUID
    state: RoomState
    components: int
    cost: int
    accepted: bool
    shift_remaining_quota: int
