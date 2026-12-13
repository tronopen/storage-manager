from fastapi import Depends, FastAPI, HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.database import get_db
from app.routers import boxes as boxes_router
from app.routers import categories as categories_router
from app.routers import items as items_router
from app.routers import movements as movements_router

app = FastAPI(
    title="Storage Manager API",
    description="Gestión de cajas e inventario doméstico.",
    version="0.2.0",
)

app.include_router(boxes_router.router)
app.include_router(categories_router.router)
app.include_router(items_router.router)
app.include_router(movements_router.router)


@app.get("/")
def root():
    return {
        "application": "Storage Manager",
        "version": "0.2.0",
    }


@app.get("/health")
def health(db: Session = Depends(get_db)):
    try:
        db.execute(text("SELECT 1"))
        return {
            "status": "ok",
            "database": "connected",
        }
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail="Database connection failed",
        ) from exc
