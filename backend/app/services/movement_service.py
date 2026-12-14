from fastapi import HTTPException, status
from datetime import datetime
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app.models.movement import Movement
from app.models.item import Item
from app.models.box import Box
from app.models.box_inventory import BoxInventory
from app.schemas.movement import MovementCreate

def create_movement(db: Session, data: MovementCreate) -> Movement:
    # 1. Validate item exists and active
    item = db.query(Item).filter(Item.id == data.item_id).first()
    if not item:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Item not found.",
        )
    if not item.active:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Item is inactive.",
        )

    # 2. Validate source box if required
    source_box = None
    if data.movement_type in ("REMOVE", "TRANSFER"):
        if not data.source_box_id:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="source_box_id is required for REMOVE and TRANSFER.",
            )
        source_box = db.query(Box).filter(Box.id == data.source_box_id).first()
        if not source_box:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Source box not found.",
            )
        if not source_box.active:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Source box is inactive.",
            )

    # 3. Validate destination box if required
    dest_box = None
    if data.movement_type in ("ADD", "TRANSFER", "ADJUST"):
        if not data.destination_box_id:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="destination_box_id is required for ADD, TRANSFER and ADJUST.",
            )
        dest_box = db.query(Box).filter(Box.id == data.destination_box_id).first()
        if not dest_box:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Destination box not found.",
            )
        if not dest_box.active:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Destination box is inactive.",
            )

    affected_box_ids = []
    if data.source_box_id:
        affected_box_ids.append(data.source_box_id)
    if data.destination_box_id:
        affected_box_ids.append(data.destination_box_id)
    # Deduplicate and sort for deadlock prevention if needed, or lock with SELECT ... FOR UPDATE
    affected_box_ids = sorted(list(set(affected_box_ids)))

    # Lock box_inventory rows with SELECT ... FOR UPDATE
    # To lock specific rows or query them:
    for b_id in affected_box_ids:
        db.query(BoxInventory).filter(
            BoxInventory.box_id == b_id,
            BoxInventory.item_id == data.item_id
        ).with_for_update().first()

    # Process inventory updates
    if data.movement_type == "ADD":
        inv = db.query(BoxInventory).filter(
            BoxInventory.box_id == data.destination_box_id,
            BoxInventory.item_id == data.item_id
        ).first()
        if inv:
            inv.quantity += data.quantity
        else:
            inv = BoxInventory(
                box_id=data.destination_box_id,
                item_id=data.item_id,
                quantity=data.quantity
            )
            db.add(inv)

    elif data.movement_type == "REMOVE":
        inv = db.query(BoxInventory).filter(
            BoxInventory.box_id == data.source_box_id,
            BoxInventory.item_id == data.item_id
        ).first()
        available = inv.quantity if inv else 0
        if not inv or available < data.quantity:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "message": "Insufficient stock in source box.",
                    "available_quantity": available
                }
            )
        if inv.quantity == data.quantity:
            db.delete(inv)
        else:
            inv.quantity -= data.quantity

    elif data.movement_type == "ADJUST":
        # Recuento: la caja queda con exactamente quantity unidades del artículo.
        inv = db.query(BoxInventory).filter(
            BoxInventory.box_id == data.destination_box_id,
            BoxInventory.item_id == data.item_id
        ).first()
        if data.quantity == 0:
            if inv:
                db.delete(inv)
        elif inv:
            inv.quantity = data.quantity
        else:
            db.add(BoxInventory(
                box_id=data.destination_box_id,
                item_id=data.item_id,
                quantity=data.quantity
            ))

    elif data.movement_type == "TRANSFER":
        if data.source_box_id == data.destination_box_id:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Source and destination boxes cannot be the same for TRANSFER.",
            )
        src_inv = db.query(BoxInventory).filter(
            BoxInventory.box_id == data.source_box_id,
            BoxInventory.item_id == data.item_id
        ).first()
        available = src_inv.quantity if src_inv else 0
        if not src_inv or available < data.quantity:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "message": "Insufficient stock in source box.",
                    "available_quantity": available
                }
            )
        if src_inv.quantity == data.quantity:
            db.delete(src_inv)
        else:
            src_inv.quantity -= data.quantity

        dst_inv = db.query(BoxInventory).filter(
            BoxInventory.box_id == data.destination_box_id,
            BoxInventory.item_id == data.item_id
        ).first()
        if dst_inv:
            dst_inv.quantity += data.quantity
        else:
            dst_inv = BoxInventory(
                box_id=data.destination_box_id,
                item_id=data.item_id,
                quantity=data.quantity
            )
            db.add(dst_inv)

    # Insert movement record
    movement = Movement(
        item_id=data.item_id,
        movement_type=data.movement_type,
        source_box_id=data.source_box_id,
        destination_box_id=data.destination_box_id,
        quantity=data.quantity,
        source=data.source,
        notes=data.notes,
    )
    db.add(movement)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Movement rejected by a database constraint.",
        ) from exc
    db.refresh(movement)

    # Get affected boxes final stock
    affected_boxes_result = []
    for b_id in affected_box_ids:
        b_obj = db.query(Box).filter(Box.id == b_id).first()
        inv_obj = db.query(BoxInventory).filter(
            BoxInventory.box_id == b_id,
            BoxInventory.item_id == data.item_id
        ).first()
        qty = inv_obj.quantity if inv_obj else 0
        affected_boxes_result.append({
            "box_id": b_obj.id,
            "code": b_obj.code,
            "quantity": qty
        })

    setattr(movement, "affected_boxes", affected_boxes_result)
    return movement

def get_movements(
    db: Session,
    item_id: int | None = None,
    box_id: int | None = None,
    since: str | None = None,
    limit: int = 50,
    offset: int = 0,
):
    query = db.query(Movement)
    if item_id is not None:
        query = query.filter(Movement.item_id == item_id)
    if box_id is not None:
        query = query.filter(
            or_(
                Movement.source_box_id == box_id,
                Movement.destination_box_id == box_id
            )
        )
    if since is not None:
        try:
            since_dt = datetime.fromisoformat(str(since).replace("Z", "+00:00"))
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="`since` must be an ISO 8601 datetime.",
            ) from exc
        query = query.filter(Movement.created_at >= since_dt)

    total_count = query.count()
    movements = query.order_by(Movement.created_at.desc()).offset(offset).limit(limit).all()

    # populate affected_boxes for each movement
    result = []
    for m in movements:
        box_ids = []
        if m.source_box_id:
            box_ids.append(m.source_box_id)
        if m.destination_box_id:
            box_ids.append(m.destination_box_id)
        box_ids = sorted(list(set(box_ids)))

        aff = []
        for b_id in box_ids:
            b_obj = db.query(Box).filter(Box.id == b_id).first()
            inv_obj = db.query(BoxInventory).filter(
                BoxInventory.box_id == b_id,
                BoxInventory.item_id == m.item_id
            ).first()
            qty = inv_obj.quantity if inv_obj else 0
            aff.append({
                "box_id": b_obj.id,
                "code": b_obj.code,
                "quantity": qty
            })
        setattr(m, "affected_boxes", aff)
        result.append(m)

    return result, total_count
