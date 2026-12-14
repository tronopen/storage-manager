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


def find_similar(
    db: Session,
    name: str,
    exclude_id: int | None = None,
    threshold: float = 0.45,
    limit: int = 5,
) -> list[dict]:
    """Artículos activos cuyo nombre normalizado se parece al indicado.

    Usa la similitud trigram de pg_trgm (0..1). No devuelve coincidencias
    exactas (esas las cubre el 409 de create_item).
    """
    norm = normalize_name(name)
    if not norm:
        return []
    score = func.similarity(Item.normalized, norm).label("similarity")
    query = (
        db.query(Item, score)
        .filter(Item.active.is_(True))
        .filter(Item.normalized != norm)
        .filter(score >= threshold)
    )
    if exclude_id is not None:
        query = query.filter(Item.id != exclude_id)
    rows = query.order_by(score.desc()).limit(limit).all()
    return [
        {"id": item.id, "name": item.name, "similarity": round(float(sim), 3)}
        for item, sim in rows
    ]


def merge_items(db: Session, source_id: int, into_item_id: int) -> dict:
    """Fusiona source dentro de into: stock, movimientos, alias y nombre.

    El artículo source queda inactivo. Devuelve un resumen del traspaso.
    """
    from app.models.movement import Movement

    if source_id == into_item_id:
        raise ValueError("An item cannot be merged into itself.")

    source = db.query(Item).filter(Item.id == source_id).first()
    target = db.query(Item).filter(Item.id == into_item_id).first()
    if not source or not target:
        raise LookupError("Item not found.")
    if not target.active:
        raise ValueError("The destination item is inactive.")
    if not source.active:
        raise ValueError("The source item is already inactive.")

    quantity_moved = 0
    boxes_merged = 0
    for row in db.query(BoxInventory).filter(BoxInventory.item_id == source.id).all():
        existing = db.query(BoxInventory).filter(
            BoxInventory.box_id == row.box_id,
            BoxInventory.item_id == target.id,
        ).first()
        quantity_moved += row.quantity
        boxes_merged += 1
        if existing:
            existing.quantity += row.quantity
            db.delete(row)
        else:
            row.item_id = target.id

    movements_moved = (
        db.query(Movement)
        .filter(Movement.item_id == source.id)
        .update({Movement.item_id: target.id}, synchronize_session=False)
    )

    aliases_moved = 0
    for alias in db.query(ItemAlias).filter(ItemAlias.item_id == source.id).all():
        clash = db.query(ItemAlias).filter(
            ItemAlias.alias_normalized == alias.alias_normalized,
            ItemAlias.item_id != source.id,
        ).first()
        if clash:
            db.delete(alias)
        else:
            alias.item_id = target.id
            aliases_moved += 1

    # El nombre del artículo fusionado pasa a ser alias del destino para que
    # las búsquedas anteriores lo sigan encontrando.
    source_name_norm = source.normalized
    if source_name_norm and source_name_norm != target.normalized:
        clash = db.query(ItemAlias).filter(
            ItemAlias.alias_normalized == source_name_norm
        ).first()
        if not clash:
            db.add(ItemAlias(item_id=target.id, alias_normalized=source_name_norm))
            aliases_moved += 1

    source.active = False
    db.commit()
    db.refresh(target)

    return {
        "into_item_id": target.id,
        "merged_item_id": source.id,
        "boxes_merged": boxes_merged,
        "quantity_moved": quantity_moved,
        "movements_moved": movements_moved,
        "aliases_moved": aliases_moved,
    }
