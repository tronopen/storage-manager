from sqlalchemy import text
from sqlalchemy.orm import Session
from datetime import datetime, timezone

from app.models.box import Box
from app.schemas.box import BoxCreate, BoxUpdate


def create_box(db: Session, data: BoxCreate) -> Box:
    try:
        box_id = db.execute(
            text("SELECT nextval(pg_get_serial_sequence('boxes', 'id'))")
        ).scalar_one()
    except Exception:
        # SQLite or other DB fallback
        box = Box(
            description=data.description,
            location=data.location,
            nfc_tag=data.nfc_tag,
            capacity_note=data.capacity_note,
        )
        db.add(box)
        db.flush()
        box.code = f"CAJ-{box.id:03d}"
        db.commit()
        db.refresh(box)
        return box

    box = Box(
        id=box_id,
        code=f"CAJ-{box_id:03d}",
        description=data.description,
        location=data.location,
        nfc_tag=data.nfc_tag,
        capacity_note=data.capacity_note,
    )

    db.add(box)
    db.commit()
    db.refresh(box)

    return box


def get_boxes(db: Session, include_inactive: bool = False) -> list[Box]:
    query = db.query(Box)

    if not include_inactive:
        query = query.filter(Box.active.is_(True))

    return query.order_by(Box.id).all()


def get_box(db: Session, box_id: int) -> Box | None:
    return db.query(Box).filter(Box.id == box_id).first()


def update_box(db: Session, box: Box, data: BoxUpdate) -> Box:
    changes = data.model_dump(exclude_unset=True)

    for field, value in changes.items():
        setattr(box, field, value)

    box.updated_at = datetime.now(timezone.utc)

    db.commit()
    db.refresh(box)

    return box
