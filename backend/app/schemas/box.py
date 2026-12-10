from pydantic import BaseModel, ConfigDict, Field


class BoxCreate(BaseModel):
    description: str | None = Field(default=None, max_length=1000)
    location: str | None = Field(default=None, max_length=200)
    nfc_tag: str | None = Field(default=None, max_length=255)


class BoxUpdate(BaseModel):
    description: str | None = Field(default=None, max_length=1000)
    location: str | None = Field(default=None, max_length=200)
    nfc_tag: str | None = Field(default=None, max_length=255)
    active: bool | None = None


class BoxResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    code: str
    description: str | None
    location: str | None
    nfc_tag: str | None
    active: bool
