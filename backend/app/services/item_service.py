from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session
from app.models.item import Item
from app.models.item_alias import ItemAlias
from app.models.box_inventory import BoxInventory
from app.models.box import Box
from app.schemas.item import ItemCreate, ItemUpdate
from app.services.normalize import normalize_name

def get_items(
    db: Session,
    q: str | None = None,
    category_id: int | None = None,
    include_inactive: bool = False,
    limit: int = 50,
    offset: int = 0,
):
    query = db.query(Item)

    if not include_inactive:
        query = query.filter(Item.active.is_(True))

    if category_id is not None:
        query = query.filter(Item.category_id == category_id)

    if q:
        norm_q = normalize_name(q)
        query = query.filter(
            or_(
                Item.name.ilike(f"%{q}%"),
                Item.normalized.ilike(f"%{norm_q}%"),
                Item.id.in_(
                    select(ItemAlias.item_id).filter(ItemAlias.alias_normalized.ilike(f"%{norm_q}%"))
                )
            )
        )
        try:
            query = query.order_by(func.similarity(Item.name, q).desc())
        except Exception:
            query = query.order_by(Item.id)
    else:
        query = query.order_by(Item.id)

    total_count = query.count()
    items = query.offset(offset).limit(limit).all()

    result = []
    for item in items:
        tot_qty = db.query(func.sum(BoxInventory.quantity)).filter(BoxInventory.item_id == item.id).scalar() or 0
        setattr(item, "total_quantity", tot_qty)
        result.append(item)

    return result, total_count

def get_item_detail(db: Session, item_id: int) -> dict | None:
    item = db.query(Item).filter(Item.id == item_id).first()
    if not item:
        return None

    tot_qty = db.query(func.sum(BoxInventory.quantity)).filter(BoxInventory.item_id == item.id).scalar() or 0

    inv_rows = db.query(BoxInventory, Box).join(Box, BoxInventory.box_id == Box.id).filter(BoxInventory.item_id == item.id).all()
    boxes = []
    for inv, box in inv_rows:
        boxes.append({
            "box_id": box.id,
            "code": box.code,
            "description": box.description,
            "quantity": inv.quantity
        })

    aliases = [a.alias_normalized for a in item.aliases]

    return {
        "id": item.id,
        "name": item.name,
        "normalized": item.normalized,
        "description": item.description,
        "unit": item.unit,
        "active": item.active,
        "attributes": item.attributes,
        "category_id": item.category_id,
        "total_quantity": tot_qty,
        "boxes": boxes,
        "aliases": aliases
    }

def create_item(db: Session, data: ItemCreate) -> Item:
    norm = normalize_name(data.name)
    existing = db.query(Item).filter(Item.normalized == norm).first()
    if existing:
        raise ValueError(f"Item with normalized name '{norm}' already exists (ID: {existing.id})")

    item = Item(
        name=data.name,
        normalized=norm,
        description=data.description,
        category_id=data.category_id,
        unit=data.unit,
        attributes=data.attributes,
    )
    db.add(item)
    db.flush()

    for alias_str in data.aliases:
        alias_norm = normalize_name(alias_str)
        existing_alias = db.query(ItemAlias).filter(ItemAlias.alias_normalized == alias_norm).first()
        if existing_alias:
            raise ValueError(f"Alias '{alias_norm}' already exists.")
        alias_obj = ItemAlias(
            item_id=item.id,
            alias_normalized=alias_norm,
        )
        db.add(alias_obj)

    db.commit()
    db.refresh(item)
    return item

def update_item(db: Session, item: Item, data: ItemUpdate) -> Item:
    changes = data.model_dump(exclude_unset=True)
    if "name" in changes:
        new_name = changes["name"]
        norm = normalize_name(new_name)
        existing = db.query(Item).filter(Item.normalized == norm, Item.id != item.id).first()
        if existing:
            raise ValueError(f"Item with normalized name '{norm}' already exists (ID: {existing.id})")
        item.normalized = norm
        item.name = new_name

    for field, value in changes.items():
        if field != "name":
            setattr(item, field, value)

    db.commit()
    db.refresh(item)
    return item

def add_alias(db: Session, item_id: int, alias_str: str) -> ItemAlias:
    item = db.query(Item).filter(Item.id == item_id).first()
    if not item:
        raise LookupError("Item not found.")

    alias_norm = normalize_name(alias_str)
    existing_alias = db.query(ItemAlias).filter(ItemAlias.alias_normalized == alias_norm).first()
    if existing_alias:
        raise ValueError(f"Alias '{alias_norm}' already exists.")

    alias_obj = ItemAlias(
        item_id=item_id,
        alias_normalized=alias_norm,
    )
    db.add(alias_obj)
    db.commit()
    db.refresh(alias_obj)
    return alias_obj
