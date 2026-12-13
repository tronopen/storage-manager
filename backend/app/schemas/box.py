from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class BoxCreate(BaseModel):
    description: str | None = Field(default=None, max_length=1000)
    location: str | None = Field(default=None, max_length=200)
    nfc_tag: str | None = Field(default=None, max_length=255)
    capacity_note: str | None = Field(default=None, max_length=100)


class BoxUpdate(BaseModel):
    description: str | None = Field(default=None, max_length=1000)
    location: str | None = Field(default=None, max_length=200)
    nfc_tag: str | None = Field(default=None, max_length=255)
    capacity_note: str | None = Field(default=None, max_length=100)
    active: bool | None = None


class BoxResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    code: str
    token: UUID
    description: str | None
    location: str | None
    nfc_tag: str | None
    capacity_note: str | None
    active: bool
    created_at: datetime
    updated_at: datetime
