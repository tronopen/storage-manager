from typing import Any
from pydantic import BaseModel, ConfigDict, Field

class ItemCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    category_id: int
    unit: str = Field(default="ud", max_length=20)
    attributes: dict[str, Any] = Field(default_factory=dict)
    aliases: list[str] = Field(default_factory=list)

class ItemUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    category_id: int | None = None
    unit: str | None = Field(default=None, max_length=20)
    active: bool | None = None
    attributes: dict[str, Any] | None = None

class ItemAliasCreate(BaseModel):
    alias: str = Field(..., min_length=1, max_length=200)

class ItemMergeRequest(BaseModel):
    into_item_id: int

class SimilarItem(BaseModel):
    id: int
    name: str
    similarity: float

class ItemBoxStockResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    box_id: int
    code: str
    description: str | None
    quantity: int

class ItemDetailResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    normalized: str
    description: str | None
    unit: str
    active: bool
    attributes: dict[str, Any]
    category_id: int
    total_quantity: int
    boxes: list[ItemBoxStockResponse]
    aliases: list[str] = Field(default_factory=list)
    similar_items: list[SimilarItem] = Field(default_factory=list)

class ItemListResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    normalized: str
    description: str | None
    unit: str
    active: bool
    category_id: int
    total_quantity: int = 0
