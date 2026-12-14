from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.schemas.box import BoxCreate, BoxResponse, BoxUpdate
from app.schemas.movement import BoxContentsResponse
from app.services import box_contents_service, box_service

router = APIRouter(prefix="/api/boxes", tags=["Boxes"])


@router.post(
    "",
    response_model=BoxResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_box(data: BoxCreate, db: Session = Depends(get_db)):
    try:
        return box_service.create_box(db, data)
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The NFC tag or box code already exists.",
        ) from exc


@router.get("", response_model=list[BoxResponse])
def list_boxes(
    include_inactive: bool = False,
    db: Session = Depends(get_db),
):
    return box_service.get_boxes(db, include_inactive)


@router.get("/{box_id}", response_model=BoxResponse)
def read_box(box_id: int, db: Session = Depends(get_db)):
    box = box_service.get_box(db, box_id)

    if box is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Box not found.",
        )

    return box


@router.patch("/{box_id}", response_model=BoxResponse)
def update_box(
    box_id: int,
    data: BoxUpdate,
    db: Session = Depends(get_db),
):
    box = box_service.get_box(db, box_id)

    if box is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Box not found.",
        )

    try:
        return box_service.update_box(db, box, data)
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The NFC tag is already assigned to another box.",
        ) from exc


@router.delete(
    "/{box_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Dar de baja una caja (borrado lógico)",
    description=(
        "No elimina la fila: marca `active=false` para conservar el histórico "
        "de movimientos. Devuelve 204 sin cuerpo; 404 si la caja no existe."
    ),
)
def deactivate_box(box_id: int, db: Session = Depends(get_db)):
    """Baja lógica de la caja: `active=False` y commit. No borra físicamente."""
    box = box_service.get_box(db, box_id)

    if box is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Box not found.",
        )

    box.active = False
    db.commit()

    return Response(status_code=status.HTTP_204_NO_CONTENT)

def _box_contents_or_404(
    db: Session, box, not_found_detail: str
) -> dict:
    if not box:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=not_found_detail,
        )
    return box_contents_service.get_box_contents(db, box)


@router.get("/by-token/{token}", response_model=BoxContentsResponse)
def get_box_by_token(token: str, db: Session = Depends(get_db)):
    box = box_contents_service.get_box_by_token(db, token)
    return _box_contents_or_404(db, box, "Box not found by token.")


@router.get("/by-nfc-tag/{nfc_tag}", response_model=BoxContentsResponse)
def get_box_by_nfc_tag(nfc_tag: str, db: Session = Depends(get_db)):
    box = box_contents_service.get_box_by_nfc_tag(db, nfc_tag)
    return _box_contents_or_404(db, box, "Box not found by NFC tag.")


@router.get("/{box_id}/contents", response_model=BoxContentsResponse)
def get_box_contents(box_id: int, db: Session = Depends(get_db)):
    box = box_service.get_box(db, box_id)
    return _box_contents_or_404(db, box, "Box not found.")
