from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session
from app.database import get_db
from app.schemas.movement import MovementCreate, MovementResponse
from app.services import movement_service

router = APIRouter(prefix="/api/movements", tags=["Movements"])

@router.get("", response_model=list[MovementResponse])
def list_movements(
    item_id: int | None = None,
    box_id: int | None = None,
    since: str | None = None,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    response: Response = None,
    db: Session = Depends(get_db),
):
    movements, total = movement_service.get_movements(
        db,
        item_id=item_id,
        box_id=box_id,
        since=since,
        limit=limit,
        offset=offset,
    )
    if response is not None:
        response.headers["X-Total-Count"] = str(total)
    return movements

@router.post("", response_model=MovementResponse, status_code=status.HTTP_201_CREATED)
def create_movement(data: MovementCreate, db: Session = Depends(get_db)):
    return movement_service.create_movement(db, data)
