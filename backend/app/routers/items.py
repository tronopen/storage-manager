from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session
from app.database import get_db
from app.schemas.item import (
    ItemCreate,
    ItemUpdate,
    ItemAliasCreate,
    ItemDetailResponse,
    ItemListResponse,
    ItemMergeRequest,
    SimilarItem,
)
from app.services import item_service

router = APIRouter(prefix="/api/items", tags=["Items"])

@router.get("", response_model=list[ItemListResponse])
def list_items(
    q: str | None = None,
    category_id: int | None = None,
    include_inactive: bool = False,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    response: Response = None,
    db: Session = Depends(get_db),
):
    items, total = item_service.get_items(
        db,
        q=q,
        category_id=category_id,
        include_inactive=include_inactive,
        limit=limit,
        offset=offset,
    )
    if response is not None:
        response.headers["X-Total-Count"] = str(total)
    return items

@router.post("", response_model=ItemDetailResponse, status_code=status.HTTP_201_CREATED)
def create_item(data: ItemCreate, db: Session = Depends(get_db)):
    try:
        item = item_service.create_item(db, data)
        detail = item_service.get_item_detail(db, item.id)
        assert detail is not None
        detail["similar_items"] = item_service.find_similar(
            db, data.name, exclude_id=item.id
        )
        return detail
    except ValueError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

@router.get("/similar", response_model=list[SimilarItem])
def similar_items(
    name: str = Query(..., min_length=1, max_length=200),
    threshold: float = Query(0.45, ge=0, le=1),
    limit: int = Query(5, ge=1, le=50),
    db: Session = Depends(get_db),
):
    return item_service.find_similar(db, name, threshold=threshold, limit=limit)

@router.post("/{item_id}/merge")
def merge_item(item_id: int, data: ItemMergeRequest, db: Session = Depends(get_db)):
    try:
        summary = item_service.merge_items(db, item_id, data.into_item_id)
        return summary
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

@router.get("/{item_id}", response_model=ItemDetailResponse)
def get_item(item_id: int, db: Session = Depends(get_db)):
    detail = item_service.get_item_detail(db, item_id)
    if not detail:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Item not found.",
        )
    return detail

@router.patch("/{item_id}", response_model=ItemDetailResponse)
def update_item(item_id: int, data: ItemUpdate, db: Session = Depends(get_db)):
    item = db.query(item_service.Item).filter(item_service.Item.id == item_id).first()
    if not item:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Item not found.",
        )
    try:
        item_service.update_item(db, item, data)
        return item_service.get_item_detail(db, item.id)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

@router.post("/{item_id}/aliases", status_code=status.HTTP_201_CREATED)
def add_item_alias(item_id: int, data: ItemAliasCreate, db: Session = Depends(get_db)):
    try:
        alias = item_service.add_alias(db, item_id, data.alias)
        return {"id": alias.id, "item_id": alias.item_id, "alias_normalized": alias.alias_normalized}
    except LookupError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except ValueError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
