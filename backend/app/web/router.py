"""Web de administración de Storage Manager montada en /web.

Reutiliza los servicios de dominio (`box_service`, `item_service`,
`movement_service`, `category_service`, `box_contents_service`) para no
duplicar lógica: los contratos /api no cambian.
"""

from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.item import Item
from app.schemas.box import BoxCreate, BoxUpdate
from app.schemas.category import CategoryCreate
from app.schemas.item import ItemCreate
from app.schemas.movement import MovementCreate
from app.services import (
    box_contents_service,
    box_service,
    category_service,
    item_service,
    movement_service,
    user_service,
)
from app.services.normalize import normalize_name
from app.web import ha_sso
from app.web.auth import (
    SESSION_COOKIE,
    SESSION_MAX_AGE,
    auth_enabled,
    check_token,
    clear_login_failures,
    is_rate_limited,
    make_session_cookie,
    make_token_session_cookie,
    record_login_failure,
    require_web_auth,
    resolve_session,
)

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

# Rutas sin sesión: login y logout.
public_router = APIRouter()
# Rutas que exigen sesión cuando API_TOKEN está definido.
protected_router = APIRouter(dependencies=[Depends(require_web_auth)])


def _safe_next(next_path: str | None) -> str:
    if not next_path or not next_path.startswith("/web"):
        return "/web"
    return next_path


def _redirect(path: str, ok: str | None = None, err: str | None = None) -> RedirectResponse:
    params = {}
    if ok:
        params["ok"] = ok
    if err:
        params["err"] = err
    target = f"{path}?{urlencode(params)}" if params else path
    return RedirectResponse(target, status_code=303)


def _render(request: Request, template: str, status_code: int = 200, **context):
    context.setdefault("auth_enabled", auth_enabled())
    session = getattr(request.state, "web_session", None)
    context.setdefault("current_session", session)
    context.setdefault("current_user_name", session.label if session else "")
    context.setdefault("is_admin", bool(session and session.is_admin))
    context["ok_msg"] = request.query_params.get("ok")
    context["err_msg"] = request.query_params.get("err")
    return templates.TemplateResponse(
        request=request,
        name=template,
        context=context,
        status_code=status_code,
    )


def _http_error_detail(exc) -> str:
    detail = getattr(exc, "detail", None)
    if isinstance(detail, dict):
        return str(detail.get("message") or detail)
    if detail is not None:
        return str(detail)
    return str(exc)


def _find_item_by_name(db: Session, name: str):
    """Busca un artículo activo por nombre o alias normalizado exacto."""
    norm = normalize_name(name)
    if not norm:
        return None
    items, _ = item_service.get_items(db, q=name, limit=50)
    for item in items:
        if item.normalized == norm:
            return item
        aliases = [a.alias_normalized for a in item.aliases]
        if norm in aliases:
            return item
    return None


# ---------------------------------------------------------------------------
# Autenticación
# ---------------------------------------------------------------------------


def _login_render(
    request: Request,
    next_path: str,
    error: str | None = None,
    status_code: int = 200,
    tab: str = "",
    has_users: bool = True,
):
    return _render(
        request,
        "login.html",
        status_code=status_code,
        next_path=next_path,
        error=error,
        tab=tab,
        has_users=has_users,
        show_token=auth_enabled(),
        ha_enabled=ha_sso.is_enabled(),
    )


def _set_session_cookie(response: RedirectResponse, cookie_value: str) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        cookie_value,
        max_age=SESSION_MAX_AGE,
        httponly=True,
        samesite="lax",
        path="/",
    )


def _client_ip(request: Request) -> str:
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


@public_router.get("/login")
def login_page(
    request: Request,
    next: str = "/web",
    tab: str = "",
    db: Session = Depends(get_db),
):
    next_path = _safe_next(next)
    if resolve_session(request.cookies.get(SESSION_COOKIE), db) is not None:
        return RedirectResponse(next_path, status_code=302)
    if user_service.count_active_users(db) == 0:
        return RedirectResponse("/web/setup", status_code=302)
    return _login_render(request, next_path, tab=tab)


@public_router.post("/login")
def login_submit(
    request: Request,
    username: str = Form(""),
    password: str = Form(""),
    token: str = Form(""),
    next: str = Form("/web"),
    db: Session = Depends(get_db),
):
    next_path = _safe_next(next)
    ip = _client_ip(request)
    if is_rate_limited(ip):
        return _login_render(
            request,
            next_path,
            error="Demasiados intentos fallidos. Espera unos minutos.",
            status_code=429,
        )
    if token:
        if auth_enabled() and check_token(token):
            clear_login_failures(ip)
            response = RedirectResponse(next_path, status_code=303)
            _set_session_cookie(response, make_token_session_cookie())
            return response
        record_login_failure(ip)
        return _login_render(
            request,
            next_path,
            error="Token incorrecto.",
            status_code=401,
            tab="token",
        )
    user = user_service.authenticate(db, username, password)
    if user is None:
        record_login_failure(ip)
        return _login_render(
            request,
            next_path,
            error="Usuario o contraseña incorrectos.",
            status_code=401,
        )
    clear_login_failures(ip)
    response = RedirectResponse(next_path, status_code=303)
    _set_session_cookie(response, make_session_cookie(user))
    return response


@public_router.get("/setup")
def setup_page(request: Request, db: Session = Depends(get_db)):
    if user_service.count_active_users(db) > 0:
        return RedirectResponse("/web/login", status_code=302)
    return _render(
        request,
        "setup.html",
        requires_token=auth_enabled(),
        error=None,
    )


@public_router.post("/setup")
def setup_submit(
    request: Request,
    username: str = Form(""),
    password: str = Form(""),
    token: str = Form(""),
    db: Session = Depends(get_db),
):
    if user_service.count_active_users(db) > 0:
        return RedirectResponse("/web/login", status_code=302)
    if auth_enabled() and not check_token(token):
        return _render(
            request,
            "setup.html",
            status_code=401,
            requires_token=True,
            error="Token incorrecto.",
            username=username,
        )
    try:
        user = user_service.create_user(db, username, password, "admin")
    except ValueError as exc:
        return _render(
            request,
            "setup.html",
            status_code=400,
            requires_token=auth_enabled(),
            error=str(exc),
            username=username,
        )
    user_service.touch_login(db, user)
    response = RedirectResponse("/web", status_code=303)
    _set_session_cookie(response, make_session_cookie(user))
    return response


@public_router.post("/logout")
@public_router.get("/logout")
def logout(request: Request):
    response = RedirectResponse("/web/login" if auth_enabled() else "/web", status_code=303)
    response.delete_cookie(SESSION_COOKIE, path="/")
    return response


# ---------------------------------------------------------------------------
# Home Assistant SSO (OAuth2 + PKCE)
# ---------------------------------------------------------------------------


def _ha_error(message: str) -> RedirectResponse:
    return RedirectResponse(f"/web/login?err={quote(message)}", status_code=302)


@public_router.get("/auth/ha")
def ha_auth_start():
    if not ha_sso.is_enabled():
        return _ha_error("El acceso con Home Assistant no está configurado.")
    authorize_url, cookie_value = ha_sso.start_authorization()
    response = RedirectResponse(authorize_url, status_code=302)
    response.set_cookie(
        ha_sso.STATE_COOKIE,
        cookie_value,
        max_age=ha_sso.STATE_MAX_AGE,
        httponly=True,
        samesite="lax",
        path="/web/auth/ha",
    )
    return response


@public_router.get("/auth/ha/callback")
async def ha_auth_callback(
    request: Request,
    code: str = "",
    state: str = "",
    error: str = "",
    db: Session = Depends(get_db),
):
    if not ha_sso.is_enabled():
        return _ha_error("El acceso con Home Assistant no está configurado.")
    if error or not code:
        return _ha_error("No se pudo iniciar sesión con Home Assistant.")
    verifier = ha_sso.validate_state(
        state, request.cookies.get(ha_sso.STATE_COOKIE)
    )
    if not verifier:
        return _ha_error("La solicitud de acceso ha caducado. Inténtalo de nuevo.")
    try:
        access_token = await ha_sso.exchange_code(code, verifier)
        info = await ha_sso.fetch_current_user(access_token)
        ha_user_id = str(info.get("id"))
        name = info.get("name") or info.get("username") or f"ha-{ha_user_id}"
        is_owner = bool(info.get("is_owner"))
        user = user_service.upsert_sso_user(db, ha_user_id, name, is_owner)
    except Exception:
        db.rollback()
        return _ha_error("No se pudo iniciar sesión con Home Assistant.")
    if not user.active:
        return _ha_error("Tu usuario está desactivado.")
    response = RedirectResponse("/web", status_code=303)
    _set_session_cookie(response, make_session_cookie(user))
    response.delete_cookie(ha_sso.STATE_COOKIE, path="/web/auth/ha")
    return response


# ---------------------------------------------------------------------------
# Inicio / buscar
# ---------------------------------------------------------------------------


def _search_context(db: Session, q: str | None) -> dict:
    results = []
    if q and q.strip():
        items, _total = item_service.get_items(db, q=q.strip(), limit=50)
        for item in items:
            detail = item_service.get_item_detail(db, item.id) or {}
            results.append(
                {
                    "item": item,
                    "boxes": detail.get("boxes", []),
                    "total_quantity": detail.get("total_quantity", item.total_quantity),
                }
            )
    return {"q": q or "", "results": results}


@protected_router.get("")
def home(request: Request, q: str = "", db: Session = Depends(get_db)):
    return _render(request, "home.html", active="home", **_search_context(db, q))


@protected_router.get("/search")
def search_partial(request: Request, q: str = "", db: Session = Depends(get_db)):
    return _render(request, "_search_results.html", **_search_context(db, q))


# ---------------------------------------------------------------------------
# Cajas
# ---------------------------------------------------------------------------


@protected_router.get("/boxes")
def boxes_list(request: Request, db: Session = Depends(get_db)):
    boxes = []
    for box in box_service.get_boxes(db):
        contents = box_contents_service.get_box_contents(db, box)
        boxes.append(
            {
                "box": box,
                "n_items": len(contents["items"]),
                "total_units": contents["total_units"],
            }
        )
    return _render(request, "boxes.html", active="boxes", boxes=boxes)


@protected_router.get("/boxes/new")
def box_new_page(request: Request):
    return _render(request, "box_new.html", active="boxes")


@protected_router.post("/boxes/new")
def box_create(
    description: str = Form(""),
    location: str = Form(""),
    nfc_tag: str = Form(""),
    capacity_note: str = Form(""),
    db: Session = Depends(get_db),
):
    data = BoxCreate(
        description=description.strip() or None,
        location=location.strip() or None,
        nfc_tag=nfc_tag.strip() or None,
        capacity_note=capacity_note.strip() or None,
    )
    try:
        box = box_service.create_box(db, data)
    except IntegrityError:
        db.rollback()
        return _redirect("/web/boxes/new", err="Ya existe una caja con ese código o NFC tag.")
    return _redirect(f"/web/boxes/{box.id}", ok=f"Caja {box.code} creada.")


def _box_detail_context(db: Session, box) -> dict:
    contents = box_contents_service.get_box_contents(db, box)
    items, _ = item_service.get_items(db, limit=500)
    boxes = [b for b in box_service.get_boxes(db) if b.id != box.id]
    categories = category_service.get_categories(db)
    return {
        "box": box,
        "contents": contents,
        "items": items,
        "other_boxes": boxes,
        "categories": categories,
    }


@protected_router.get("/boxes/{box_id}")
def box_detail(box_id: int, request: Request, db: Session = Depends(get_db)):
    box = box_service.get_box(db, box_id)
    if not box:
        return _render(
            request,
            "not_found.html",
            status_code=404,
            active="boxes",
            message="Caja no encontrada.",
        )
    return _render(
        request,
        "box_detail.html",
        active="boxes",
        **_box_detail_context(db, box),
    )


@protected_router.post("/boxes/{box_id}/add")
def box_add_item(
    box_id: int,
    item_id: str = Form(""),
    item_name: str = Form(""),
    quantity: int = Form(1),
    db: Session = Depends(get_db),
):
    box = box_service.get_box(db, box_id)
    if not box:
        return _redirect("/web/boxes", err="Caja no encontrada.")
    item = None
    if item_id.strip().isdigit():
        detail = item_service.get_item_detail(db, int(item_id))
        if detail:
            item = SimpleNamespace(id=detail["id"], name=detail["name"])
    elif item_name.strip():
        item = _find_item_by_name(db, item_name)
    if not item:
        return _redirect(
            f"/web/boxes/{box_id}",
            err="Artículo no encontrado. Créalo más abajo si no existe.",
        )
    if quantity < 1:
        return _redirect(f"/web/boxes/{box_id}", err="La cantidad debe ser mayor que 0.")
    try:
        movement_service.create_movement(
            db,
            MovementCreate(
                item_id=item.id,
                movement_type="ADD",
                quantity=quantity,
                destination_box_id=box_id,
                source="WEB",
            ),
        )
    except Exception as exc:
        db.rollback()
        return _redirect(f"/web/boxes/{box_id}", err=_http_error_detail(exc))
    return _redirect(
        f"/web/boxes/{box_id}",
        ok=f"Añadidas {quantity} ud de {item.name} a {box.code}.",
    )


@protected_router.post("/boxes/{box_id}/create-item")
def box_create_item(
    box_id: int,
    name: str = Form(""),
    category_id: int = Form(...),
    unit: str = Form("ud"),
    quantity: int = Form(1),
    db: Session = Depends(get_db),
):
    box = box_service.get_box(db, box_id)
    if not box:
        return _redirect("/web/boxes", err="Caja no encontrada.")
    if not name.strip():
        return _redirect(f"/web/boxes/{box_id}", err="El nombre no puede estar vacío.")
    if quantity < 1:
        return _redirect(f"/web/boxes/{box_id}", err="La cantidad debe ser mayor que 0.")
    try:
        item = item_service.create_item(
            db,
            ItemCreate(
                name=name.strip(),
                category_id=category_id,
                unit=unit.strip() or "ud",
            ),
        )
    except ValueError as exc:
        db.rollback()
        return _redirect(f"/web/boxes/{box_id}", err=str(exc))
    try:
        movement_service.create_movement(
            db,
            MovementCreate(
                item_id=item.id,
                movement_type="ADD",
                quantity=quantity,
                destination_box_id=box_id,
                source="WEB",
            ),
        )
    except Exception as exc:
        db.rollback()
        return _redirect(f"/web/boxes/{box_id}", err=_http_error_detail(exc))
    return _redirect(
        f"/web/boxes/{box_id}",
        ok=f"Artículo {item.name} creado y añadido a {box.code}.",
    )


@protected_router.post("/boxes/{box_id}/remove")
def box_remove_item(
    box_id: int,
    item_id: int = Form(...),
    quantity: int = Form(1),
    db: Session = Depends(get_db),
):
    box = box_service.get_box(db, box_id)
    if not box:
        return _redirect("/web/boxes", err="Caja no encontrada.")
    if quantity < 1:
        return _redirect(f"/web/boxes/{box_id}", err="La cantidad debe ser mayor que 0.")
    try:
        movement_service.create_movement(
            db,
            MovementCreate(
                item_id=item_id,
                movement_type="REMOVE",
                quantity=quantity,
                source_box_id=box_id,
                source="WEB",
            ),
        )
    except Exception as exc:
        db.rollback()
        return _redirect(f"/web/boxes/{box_id}", err=_http_error_detail(exc))
    return _redirect(f"/web/boxes/{box_id}", ok=f"Quitadas {quantity} ud de {box.code}.")


def _is_htmx(request: Request) -> bool:
    return request.headers.get("HX-Request") == "true"


def _render_contents(
    request: Request,
    db: Session,
    box,
    ok: str | None = None,
    err: str | None = None,
    status_code: int = 200,
):
    """Fragmento HTML del contenido de la caja (respuesta a las peticiones HTMX)."""
    context = _box_detail_context(db, box)
    context.update(
        active="boxes",
        ok_msg=ok,
        err_msg=err,
        auth_enabled=auth_enabled(),
    )
    return templates.TemplateResponse(
        request=request,
        name="_box_contents.html",
        context=context,
        status_code=status_code,
    )


@protected_router.post("/boxes/{box_id}/items/{item_id}/delta")
def box_item_delta(
    box_id: int,
    item_id: int,
    request: Request,
    delta: int = Form(...),
    db: Session = Depends(get_db),
):
    """Suma (+1) o resta (-1) unidades de un artículo a la caja (botones + y −)."""
    htmx = _is_htmx(request)
    box = box_service.get_box(db, box_id)
    if not box:
        if htmx:
            return _render(
                request,
                "not_found.html",
                status_code=404,
                active="boxes",
                message="Caja no encontrada.",
            )
        return _redirect("/web/boxes", err="Caja no encontrada.")

    if delta == 0:
        if htmx:
            return _render_contents(request, db, box)
        return _redirect(f"/web/boxes/{box_id}")

    try:
        adding = delta > 0
        movement_service.create_movement(
            db,
            MovementCreate(
                item_id=item_id,
                movement_type="ADD" if adding else "REMOVE",
                quantity=abs(delta),
                source_box_id=None if adding else box_id,
                destination_box_id=box_id if adding else None,
                source="WEB",
            ),
        )
    except Exception as exc:
        db.rollback()
        if htmx:
            fresh = box_service.get_box(db, box_id)
            return _render_contents(
                request, db, fresh, err=_http_error_detail(exc), status_code=400
            )
        return _redirect(f"/web/boxes/{box_id}", err=_http_error_detail(exc))

    if htmx:
        fresh = box_service.get_box(db, box_id)
        return _render_contents(request, db, fresh)
    return _redirect(f"/web/boxes/{box_id}")


@protected_router.post("/boxes/{box_id}/items/{item_id}/set")
def box_item_set(
    box_id: int,
    item_id: int,
    request: Request,
    quantity: int = Form(...),
    db: Session = Depends(get_db),
):
    """Fija la cantidad exacta (edición manual del campo, movimiento ADJUST)."""
    htmx = _is_htmx(request)
    box = box_service.get_box(db, box_id)
    if not box:
        if htmx:
            return _render(
                request,
                "not_found.html",
                status_code=404,
                active="boxes",
                message="Caja no encontrada.",
            )
        return _redirect("/web/boxes", err="Caja no encontrada.")

    if quantity < 0:
        if htmx:
            return _render_contents(
                request, db, box, err="La cantidad no puede ser negativa.", status_code=400
            )
        return _redirect(f"/web/boxes/{box_id}", err="La cantidad no puede ser negativa.")

    try:
        movement_service.create_movement(
            db,
            MovementCreate(
                item_id=item_id,
                movement_type="ADJUST",
                quantity=quantity,
                destination_box_id=box_id,
                source="WEB",
            ),
        )
    except Exception as exc:
        db.rollback()
        if htmx:
            fresh = box_service.get_box(db, box_id)
            return _render_contents(
                request, db, fresh, err=_http_error_detail(exc), status_code=400
            )
        return _redirect(f"/web/boxes/{box_id}", err=_http_error_detail(exc))

    if htmx:
        fresh = box_service.get_box(db, box_id)
        return _render_contents(request, db, fresh)
    return _redirect(f"/web/boxes/{box_id}")


@protected_router.post("/boxes/{box_id}/transfer")
def box_transfer_item(
    box_id: int,
    item_id: int = Form(...),
    quantity: int = Form(1),
    destination_box_id: int = Form(...),
    db: Session = Depends(get_db),
):
    box = box_service.get_box(db, box_id)
    if not box:
        return _redirect("/web/boxes", err="Caja no encontrada.")
    if quantity < 1:
        return _redirect(f"/web/boxes/{box_id}", err="La cantidad debe ser mayor que 0.")
    try:
        movement_service.create_movement(
            db,
            MovementCreate(
                item_id=item_id,
                movement_type="TRANSFER",
                quantity=quantity,
                source_box_id=box_id,
                destination_box_id=destination_box_id,
                source="WEB",
            ),
        )
    except Exception as exc:
        db.rollback()
        return _redirect(f"/web/boxes/{box_id}", err=_http_error_detail(exc))
    return _redirect(f"/web/boxes/{box_id}", ok=f"Movidas {quantity} ud a otra caja.")


@protected_router.post("/boxes/{box_id}/edit")
def box_edit(
    box_id: int,
    description: str = Form(""),
    location: str = Form(""),
    nfc_tag: str = Form(""),
    capacity_note: str = Form(""),
    db: Session = Depends(get_db),
):
    box = box_service.get_box(db, box_id)
    if not box:
        return _redirect("/web/boxes", err="Caja no encontrada.")
    try:
        box_service.update_box(
            db,
            box,
            BoxUpdate(
                description=description.strip() or None,
                location=location.strip() or None,
                nfc_tag=nfc_tag.strip() or None,
                capacity_note=capacity_note.strip() or None,
            ),
        )
    except IntegrityError:
        db.rollback()
        return _redirect(f"/web/boxes/{box_id}", err="Ese NFC tag ya pertenece a otra caja.")
    return _redirect(f"/web/boxes/{box_id}", ok="Caja actualizada.")


@protected_router.post("/boxes/{box_id}/delete")
def box_deactivate(box_id: int, db: Session = Depends(get_db)):
    box = box_service.get_box(db, box_id)
    if not box:
        return _redirect("/web/boxes", err="Caja no encontrada.")
    box.active = False
    db.commit()
    return _redirect("/web/boxes", ok=f"Caja {box.code} dada de baja.")


# ---------------------------------------------------------------------------
# Artículos
# ---------------------------------------------------------------------------


@protected_router.post("/categories")
def category_create(name: str = Form(""), db: Session = Depends(get_db)):
    if not name.strip():
        return _redirect("/web/items", err="El nombre de la categoría no puede estar vacío.")
    try:
        category = category_service.create_category(db, CategoryCreate(name=name.strip()))
    except ValueError as exc:
        db.rollback()
        return _redirect("/web/items", err=str(exc))
    return _redirect("/web/items", ok=f"Categoría {category.name} creada.")


@protected_router.get("/items")
def items_list(
    request: Request,
    q: str = "",
    include_inactive: bool = False,
    db: Session = Depends(get_db),
):
    items, total = item_service.get_items(
        db, q=q.strip() or None, include_inactive=include_inactive, limit=200
    )
    categories = category_service.get_categories(db)
    return _render(
        request,
        "items.html",
        active="items",
        items=items,
        total=total,
        q=q,
        include_inactive=include_inactive,
        categories=categories,
    )


@protected_router.get("/items/new")
def item_new_page(request: Request, db: Session = Depends(get_db)):
    categories = category_service.get_categories(db)
    return _render(
        request, "item_new.html", active="items", categories=categories, values={}
    )


@protected_router.post("/items/new")
def item_create(
    request: Request,
    name: str = Form(""),
    description: str = Form(""),
    category_id: int = Form(...),
    unit: str = Form("ud"),
    aliases: str = Form(""),
    db: Session = Depends(get_db),
):
    if not name.strip():
        categories = category_service.get_categories(db)
        return _render(
            request,
            "item_new.html",
            active="items",
            categories=categories,
            values={"name": name, "description": description, "unit": unit},
            err_msg="El nombre no puede estar vacío.",
        )
    alias_list = [a.strip() for a in aliases.split(",") if a.strip()]
    try:
        item = item_service.create_item(
            db,
            ItemCreate(
                name=name.strip(),
                description=description.strip() or None,
                category_id=category_id,
                unit=unit.strip() or "ud",
                aliases=alias_list,
            ),
        )
    except ValueError as exc:
        db.rollback()
        categories = category_service.get_categories(db)
        return _render(
            request,
            "item_new.html",
            active="items",
            categories=categories,
            values={"name": name, "description": description, "unit": unit},
            err_msg=str(exc),
        )
    detail = item_service.get_item_detail(db, item.id)
    similar = item_service.find_similar(db, name.strip(), exclude_id=item.id)
    return _item_detail_response(
        request, db, detail, similar_items=similar, created=True
    )


def _item_detail_response(
    request: Request,
    db: Session,
    detail: dict | None,
    similar_items: list | None = None,
    created: bool = False,
    status_code: int = 200,
):
    if not detail:
        return _render(
            request,
            "not_found.html",
            status_code=404,
            active="items",
            message="Artículo no encontrado.",
        )
    items, _ = item_service.get_items(db, limit=500)
    categories = category_service.get_categories(db)
    category_map = {c.id: c.name for c in categories}
    other_items = [it for it in items if it.id != detail["id"]]
    return _render(
        request,
        "item_detail.html",
        status_code=status_code,
        active="items",
        item=detail,
        category_name=category_map.get(detail["category_id"], ""),
        other_items=other_items,
        similar_items=similar_items or [],
        created=created,
    )


@protected_router.get("/items/{item_id}")
def item_detail(item_id: int, request: Request, db: Session = Depends(get_db)):
    detail = item_service.get_item_detail(db, item_id)
    return _item_detail_response(request, db, detail)


@protected_router.post("/items/{item_id}/aliases")
def item_add_alias(
    item_id: int,
    alias: str = Form(""),
    db: Session = Depends(get_db),
):
    if not alias.strip():
        return _redirect(f"/web/items/{item_id}", err="El alias no puede estar vacío.")
    try:
        item_service.add_alias(db, item_id, alias.strip())
    except LookupError as exc:
        return _redirect("/web/items", err=str(exc))
    except ValueError as exc:
        db.rollback()
        return _redirect(f"/web/items/{item_id}", err=str(exc))
    return _redirect(f"/web/items/{item_id}", ok=f"Alias '{alias.strip()}' añadido.")


@protected_router.post("/items/{item_id}/merge")
def item_merge(
    item_id: int,
    into_item_id: str = Form(""),
    into_item_name: str = Form(""),
    db: Session = Depends(get_db),
):
    target_id = None
    if into_item_id.strip():
        target_id = int(into_item_id)
    elif into_item_name.strip():
        target = _find_item_by_name(db, into_item_name)
        if target:
            target_id = target.id
    if target_id is None:
        return _redirect(f"/web/items/{item_id}", err="Elige un artículo destino válido.")
    try:
        summary = item_service.merge_items(db, item_id, target_id)
    except LookupError as exc:
        return _redirect(f"/web/items/{item_id}", err=str(exc))
    except ValueError as exc:
        db.rollback()
        return _redirect(f"/web/items/{item_id}", err=str(exc))
    return _redirect(
        f"/web/items/{summary['into_item_id']}",
        ok=(
            "Artículo fusionado: "
            f"{summary['quantity_moved']} ud, {summary['movements_moved']} movimientos, "
            f"{summary['aliases_moved']} alias."
        ),
    )


@protected_router.post("/items/{item_id}/delete")
def item_deactivate(item_id: int, db: Session = Depends(get_db)):
    detail = item_service.get_item_detail(db, item_id)
    if not detail:
        return _redirect("/web/items", err="Artículo no encontrado.")
    item = db.query(Item).filter(Item.id == item_id).first()
    if item:
        item.active = False
        db.commit()
    return _redirect("/web/items", ok=f"Artículo {detail['name']} dado de baja.")


# ---------------------------------------------------------------------------
# Movimientos
# ---------------------------------------------------------------------------


@protected_router.get("/movements")
def movements_list(
    request: Request,
    box_id: str = "",
    item_id: str = "",
    db: Session = Depends(get_db),
):
    box_filter = int(box_id) if box_id.strip().isdigit() else None
    item_filter = int(item_id) if item_id.strip().isdigit() else None
    movements, total = movement_service.get_movements(
        db, item_id=item_filter, box_id=box_filter, limit=50
    )
    items, _ = item_service.get_items(db, include_inactive=True, limit=500)
    boxes = box_service.get_boxes(db, include_inactive=True)
    item_map = {it.id: it.name for it in items}
    box_map = {b.id: b.code for b in boxes}
    rows = []
    for m in movements:
        rows.append(
            {
                "movement": m,
                "item_name": item_map.get(m.item_id, f"#{m.item_id}"),
                "source_code": box_map.get(m.source_box_id) if m.source_box_id else None,
                "dest_code": box_map.get(m.destination_box_id)
                if m.destination_box_id
                else None,
            }
        )
    return _render(
        request,
        "movements.html",
        active="movements",
        rows=rows,
        total=total,
        items=items,
        boxes=boxes,
        box_filter=box_id,
        item_filter=item_id,
    )


# ---------------------------------------------------------------------------
# Usuarios (solo admin, comprobado en require_web_auth)
# ---------------------------------------------------------------------------


@protected_router.get("/users")
def users_list(request: Request, db: Session = Depends(get_db)):
    users = user_service.list_users(db)
    return _render(request, "users.html", active="users", users=users)


@protected_router.post("/users")
def users_create(
    username: str = Form(""),
    password: str = Form(""),
    role: str = Form("viewer"),
    db: Session = Depends(get_db),
):
    try:
        user = user_service.create_user(db, username, password, role)
    except ValueError as exc:
        db.rollback()
        return _redirect("/web/users", err=str(exc))
    return _redirect("/web/users", ok=f"Usuario {user.username} creado.")


def _user_or_error(db: Session, user_id: int):
    user = user_service.get_by_id(db, user_id)
    if user is None:
        return None
    return user


@protected_router.post("/users/{user_id}/role")
def users_set_role(
    user_id: int, role: str = Form("viewer"), db: Session = Depends(get_db)
):
    user = _user_or_error(db, user_id)
    if user is None:
        return _redirect("/web/users", err="Usuario no encontrado.")
    try:
        user_service.set_role(db, user, role)
    except ValueError as exc:
        db.rollback()
        return _redirect("/web/users", err=str(exc))
    return _redirect("/web/users", ok=f"Rol de {user.username} actualizado.")


@protected_router.post("/users/{user_id}/password")
def users_set_password(
    user_id: int,
    request: Request,
    password: str = Form(""),
    db: Session = Depends(get_db),
):
    user = _user_or_error(db, user_id)
    if user is None:
        return _redirect("/web/users", err="Usuario no encontrado.")
    try:
        user_service.set_password(db, user, password)
    except ValueError as exc:
        db.rollback()
        return _redirect("/web/users", err=str(exc))
    response = _redirect("/web/users", ok=f"Contraseña de {user.username} actualizada.")
    session = getattr(request.state, "web_session", None)
    if session and not session.is_token and session.uid == user.id:
        _set_session_cookie(response, make_session_cookie(user))
    return response


@protected_router.post("/users/{user_id}/active")
def users_set_active(
    user_id: int, active: str = Form("false"), db: Session = Depends(get_db)
):
    user = _user_or_error(db, user_id)
    if user is None:
        return _redirect("/web/users", err="Usuario no encontrado.")
    desired = active.strip().lower() in ("true", "1", "yes", "on")
    try:
        user_service.set_active(db, user, desired)
    except ValueError as exc:
        db.rollback()
        return _redirect("/web/users", err=str(exc))
    state = "activado" if desired else "desactivado"
    return _redirect("/web/users", ok=f"Usuario {user.username} {state}.")


@protected_router.post("/users/{user_id}/delete")
def users_delete(user_id: int, db: Session = Depends(get_db)):
    user = _user_or_error(db, user_id)
    if user is None:
        return _redirect("/web/users", err="Usuario no encontrado.")
    name = user.username
    try:
        user_service.delete_user(db, user)
    except ValueError as exc:
        db.rollback()
        return _redirect("/web/users", err=str(exc))
    return _redirect("/web/users", ok=f"Usuario {name} borrado.")
