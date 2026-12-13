import pytest
from datetime import datetime, timezone
from uuid import UUID

from pydantic import ValidationError

from app.schemas.box import BoxCreate, BoxUpdate, BoxResponse


def test_create_box_with_valid_data():
    box = BoxCreate(
        description="Material de electrónica",
        location="Armario del despacho",
        nfc_tag="NFC-001",
    )

    assert box.description == "Material de electrónica"
    assert box.location == "Armario del despacho"
    assert box.nfc_tag == "NFC-001"


def test_create_box_without_optional_fields():
    box = BoxCreate()

    assert box.description is None
    assert box.location is None
    assert box.nfc_tag is None


def test_create_box_rejects_excessive_location_length():
    with pytest.raises(ValidationError):
        BoxCreate(location="A" * 201)


def test_update_box_accepts_partial_data():
    update = BoxUpdate(location="Trastero")

    assert update.location == "Trastero"
    assert update.active is None


def test_box_response_contains_code():
    box = BoxResponse(
        id=1,
        code="CAJ-001",
        token=UUID("00000000-0000-0000-0000-000000000001"),
        description=None,
        location="Armario",
        nfc_tag=None,
        capacity_note=None,
        active=True,
        created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        updated_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )

    assert box.code == "CAJ-001"
    assert box.active is True
