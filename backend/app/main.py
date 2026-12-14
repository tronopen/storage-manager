from pathlib import Path
import os

from fastapi import Depends, FastAPI, Header, HTTPException, Request, status
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.orm import Session
from urllib.parse import quote

from app.database import get_db
from app.routers import boxes as boxes_router
from app.routers import categories as categories_router
from app.routers import items as items_router
from app.routers import movements as movements_router
from app.web import router as web_router
from app.web.auth import (
    SetupRequired,
    WebAuthRequired,
    WebForbidden,
    auth_enabled,
)
from app.web.i18n import get_locale, t as translate
from app.web.templating import render as render_template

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
    path = request.url.path
    if not expected or path in PUBLIC_PATHS:
        return
    # La web (/web) usa su propio login por cookie de sesión.
    if path == "/web" or path.startswith("/web/"):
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


@app.middleware("http")
async def _locale_middleware(request: Request, call_next):
    # Resolve the UI locale once per request for handlers and templates.
    request.state.locale = get_locale(request)
    return await call_next(request)

# Web de administración (Jinja2 + HTMX) en /web.
app.include_router(web_router.public_router, prefix="/web", tags=["Web"])
app.include_router(web_router.protected_router, prefix="/web", tags=["Web"])
_web_static = Path(__file__).resolve().parent / "web" / "static"
app.mount("/web/static", StaticFiles(directory=str(_web_static)), name="web-static")


@app.exception_handler(WebAuthRequired)
async def _web_auth_redirect(request: Request, exc: WebAuthRequired):
    target = "/web/login?next=" + quote(exc.next_path, safe="/?=&")
    return RedirectResponse(target, status_code=302)


@app.exception_handler(SetupRequired)
async def _web_setup_redirect(request: Request, exc: SetupRequired):
    return RedirectResponse("/web/setup", status_code=302)


@app.exception_handler(WebForbidden)
async def _web_forbidden(request: Request, exc: WebForbidden):
    session = getattr(request.state, "web_session", None)
    locale = getattr(request.state, "locale", None) or get_locale(request)
    message = exc.message if exc.message is not None else translate(locale, exc.code)
    return render_template(
        request,
        "403.html",
        {
            "message": message,
            "auth_enabled": auth_enabled(),
            "current_session": session,
            "current_user_name": session.label if session else "",
            "is_admin": bool(session and session.is_admin),
            "ok_msg": None,
            "err_msg": None,
        },
        status_code=403,
    )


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
