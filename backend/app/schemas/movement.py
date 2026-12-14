from datetime import datetime
from typing import Any
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.box import BoxResponse

class MovementCreate(BaseModel):
    item_id: int
    movement_type: str = Field(..., pattern="^(ADD|REMOVE|TRANSFER|ADJUST)$")
    quantity: int = Field(..., ge=0)
    source_box_id: int | None = None
    destination_box_id: int | None = None
    source: str = Field(default="WEB", pattern="^(WEB|NFC|HA|API|IMPORT)$")
    notes: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def _quantity_positive_unless_adjust(self) -> "MovementCreate":
        # ADJUST registra una cantidad contada, que puede ser 0 (caja vacía).
        if self.movement_type == "ADJUST":
            if self.quantity < 0:
                raise ValueError("quantity must be >= 0 for ADJUST")
            if not self.destination_box_id:
                raise ValueError("destination_box_id is required for ADJUST")
            if self.source_box_id is not None:
                raise ValueError("source_box_id must be empty for ADJUST")
        elif self.quantity < 1:
            raise ValueError("quantity must be > 0")
        return self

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
