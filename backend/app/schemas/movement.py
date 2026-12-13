from datetime import datetime
from typing import Any
from pydantic import BaseModel, ConfigDict, Field

from app.schemas.box import BoxResponse

class MovementCreate(BaseModel):
    item_id: int
    movement_type: str = Field(..., pattern="^(ADD|REMOVE|TRANSFER|ADJUST)$")
    quantity: int = Field(..., gt=0)
    source_box_id: int | None = None
    destination_box_id: int | None = None
    source: str = Field(default="WEB", pattern="^(WEB|NFC|HA|API|IMPORT)$")
    notes: str | None = Field(default=None, max_length=1000)

class BoxStockResult(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    box_id: int
    code: str
    quantity: int

class MovementResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    item_id: int
    movement_type: str
    source_box_id: int | None
    destination_box_id: int | None
    quantity: int
    source: str
    notes: str | None
    created_at: datetime
    affected_boxes: list[BoxStockResult] = Field(default_factory=list)

class BoxItemContent(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    item_id: int
    name: str
    unit: str
    quantity: int

class BoxContentsResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    box: "BoxResponse"
    items: list[BoxItemContent]
    total_units: int


BoxContentsResponse.model_rebuild()
