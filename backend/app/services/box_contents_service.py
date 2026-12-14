from sqlalchemy.orm import Session
from uuid import UUID

from app.models.box import Box
from app.models.box_inventory import BoxInventory
from app.models.item import Item

def get_box_contents(db: Session, box: Box) -> dict:
    inv_rows = db.query(BoxInventory, Item).join(Item, BoxInventory.item_id == Item.id).filter(BoxInventory.box_id == box.id).all()
    items = []
    total_units = 0
    for inv, item in inv_rows:
        items.append({
            "item_id": item.id,
            "name": item.name,
            "unit": item.unit,
            "quantity": inv.quantity
        })
        total_units += inv.quantity

    return {
        "box": box,
        "items": items,
        "total_units": total_units
    }

def get_box_by_token(db: Session, token: str) -> Box | None:
    try:
        token_value = UUID(str(token))
    except (ValueError, AttributeError, TypeError):
        return None
    return db.query(Box).filter(Box.token == token_value).first()


def get_box_by_nfc_tag(db: Session, nfc_tag: str) -> Box | None:
    return db.query(Box).filter(Box.nfc_tag == nfc_tag).first()
