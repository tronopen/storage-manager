import os

from fastapi import Depends, FastAPI, Header, HTTPException, Request, status
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.database import get_db
from app.routers import boxes as boxes_router
from app.routers import categories as categories_router
from app.routers import items as items_router
from app.routers import movements as movements_router

# Rutas que no exigen API key: healthcheck del contenedor y documentación.
PUBLIC_PATHS = {
    "/",
    "/health",
    "/openapi.json",
    "/docs",
    "/docs/oauth2-redirect",
    "/redoc",
}


def verify_api_key(
    request: Request,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> None:
    """Exige la cabecera X-API-Key cuando la variable API_TOKEN está definida.

    Sin API_TOKEN la API se comporta como antes, para no romper el desarrollo
    local ni los healthchecks.
    """
    expected = os.environ.get("API_TOKEN")
    if not expected or request.url.path in PUBLIC_PATHS:
        return
    if x_api_key != expected:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing API key.",
        )


app = FastAPI(
    title="Storage Manager API",
    description="Gestión de cajas e inventario doméstico.",
    version="0.3.0",
    dependencies=[Depends(verify_api_key)],
)

app.include_router(boxes_router.router)
app.include_router(categories_router.router)
app.include_router(items_router.router)
app.include_router(movements_router.router)


@app.get("/")
def root():
    return {
        "application": "Storage Manager",
        "version": "0.3.0",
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
