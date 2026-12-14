"""Web de administración de Storage Manager montada en /web.

Reutiliza los servicios de dominio (`box_service`, `item_service`,
`movement_service`, `category_service`, `box_contents_service`) para no
duplicar lógica: los contratos /api no cambian.
"""

import re
from types import SimpleNamespace
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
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
from app.web.i18n import (
    LANG_COOKIE,
    SUPPORTED,
    get_locale,
    t as translate,
)
from app.web.templating import render, templates  # noqa: F401 (templates re-exported)

# Rutas sin sesión: login, setup, selector de idioma y logout.
public_router = APIRouter()
# Rutas que exigen sesión cuando API_TOKEN está definido.
protected_router = APIRouter(dependencies=[Depends(require_web_auth)])

LANG_COOKIE_MAX_AGE = 365 * 24 * 3600

_USER_ERROR_KEYS = {
    "invalid_username": "errors.invalid_username",
    "weak_password": "errors.weak_password",
    "invalid_role": "errors.invalid_role",
    "username_taken": "errors.username_taken",
    "last_admin_role": "errors.last_admin_role",
    "last_admin_active": "errors.last_admin_active",
    "last_admin_delete": "errors.last_admin_delete",
}

_HTTP_ERROR_KEYS = {
    "Item not found.": "errors.item_not_found",
    "Item is inactive.": "errors.item_inactive",
    "source_box_id is required for REMOVE and TRANSFER.": "errors.source_box_required",
    "Source box not found.": "errors.source_box_not_found",
    "Source box is inactive.": "errors.source_box_inactive",
    "destination_box_id is required for ADD, TRANSFER and ADJUST.": "errors.dest_box_required",
    "Destination box not found.": "errors.dest_box_not_found",
    "Destination box is inactive.": "errors.dest_box_inactive",
    "Insufficient stock in source box.": "errors.insufficient_stock",
    "Source and destination boxes cannot be the same for TRANSFER.": "errors.same_box_transfer",
    "Movement rejected by a database constraint.": "errors.movement_db_constraint",
}


def _locale(request: Request) -> str:
    return getattr(request.state, "locale", None) or get_locale(request)


def _t(request: Request, key: str, **kwargs) -> str:
    return translate(_locale(request), key, **kwargs)


def _safe_next(next_path: str | None) -> str:
    if (
        not next_path
        or not next_path.startswith("/web")
        or next_path.startswith("//")
        or "//" in next_path
        or "\\" in next_path
    ):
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
    return render(request, template, context, status_code=status_code)


def _http_error_detail(exc) -> str:
    detail = getattr(exc, "detail", None)
    if isinstance(detail, dict):
        return str(detail.get("message") or detail)
    if detail is not None:
        return str(detail)
    return str(exc)


def _service_error_text(request: Request, exc) -> str:
    """Translate known service HTTP errors; leave unknown texts untouched."""
    if isinstance(exc, HTTPException):
        detail = exc.detail
        message = detail.get("message") if isinstance(detail, dict) else str(detail)
        key = _HTTP_ERROR_KEYS.get(str(message))
        if key:
            return _t(request, key)
    return _http_error_detail(exc)


def _item_error_text(request: Request, exc) -> str:
    """Translate known item/category service errors; fall back to raw text."""
    message = str(exc)
    if message in ("Item not found.", "Item not found"):
        return _t(request, "errors.item_not_found")
    match = re.match(
        r"^Item with normalized name '.*' already exists \(ID: (\d+)\)$", message
    )
    if match:
        return _t(request, "errors.item_exists", id=match.group(1))
    match = re.match(r"^Alias '(.*)' already exists\.$", message)
    if match:
        return _t(request, "errors.alias_exists", alias=match.group(1))
    if message.startswith("Category with normalized name") and message.endswith(
        "already exists."
    ):
        return _t(request, "errors.category_exists")
    known = {
        "Parent category not found.": "errors.parent_category_not_found",
        "An item cannot be merged into itself.": "errors.merge_self",
        "The destination item is inactive.": "errors.merge_dest_inactive",
        "The source item is already inactive.": "errors.merge_source_inactive",
    }
    key = known.get(message)
    if key:
        return _t(request, key)
    return message


def _user_error_text(request: Request, exc) -> str:
    code = str(exc)
    key = _USER_ERROR_KEYS.get(code)
    if not key:
        return code
    if code == "weak_password":
        return _t(request, key, min=user_service.MIN_PASSWORD_LENGTH)
    return _t(request, key)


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
# Idioma
# ---------------------------------------------------------------------------


def _is_https(request: Request) -> bool:
    if request.url.scheme == "https":
        return True
    forwarded = request.headers.get("x-forwarded-proto", "")
    return forwarded.split(",")[0].strip().lower() == "https"


@public_router.get("/lang/{code}")
def set_language(request: Request, code: str, next: str = "/web"):
    if code not in SUPPORTED:
        raise HTTPException(status_code=404)
    target = _safe_next(next)
    response = RedirectResponse(target, status_code=303)
    response.set_cookie(
        LANG_COOKIE,
        code,
        max_age=LANG_COOKIE_MAX_AGE,
        httponly=True,
        samesite="lax",
        secure=_is_https(request),
        path="/",
    )
    return response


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
            error=_t(request, "errors.too_many_attempts"),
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
            error=_t(request, "errors.token_invalid"),
            status_code=401,
            tab="token",
        )
    user = user_service.authenticate(db, username, password)
    if user is None:
        record_login_failure(ip)
        return _login_render(
            request,
            next_path,
            error=_t(request, "errors.bad_credentials"),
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
            error=_t(request, "errors.token_invalid"),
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
            error=_user_error_text(request, exc),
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


def _ha_error(request: Request, key: str) -> RedirectResponse:
    return RedirectResponse(
        f"/web/login?err={quote(_t(request, key))}", status_code=302
    )


@public_router.get("/auth/ha")
def ha_auth_start(request: Request):
    if not ha_sso.is_enabled():
        return _ha_error(request, "errors.ha_not_configured")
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
        return _ha_error(request, "errors.ha_not_configured")
    if error or not code:
        return _ha_error(request, "errors.ha_login_failed")
    verifier = ha_sso.validate_state(
        state, request.cookies.get(ha_sso.STATE_COOKIE)
    )
    if not verifier:
        return _ha_error(request, "errors.ha_state_expired")
    try:
        access_token = await ha_sso.exchange_code(code, verifier)
        info = await ha_sso.fetch_current_user(access_token)
        ha_user_id = str(info.get("id"))
        name = info.get("name") or info.get("username") or f"ha-{ha_user_id}"
        is_owner = bool(info.get("is_owner"))
        user = user_service.upsert_sso_user(db, ha_user_id, name, is_owner)
    except Exception:
        db.rollback()
        return _ha_error(request, "errors.ha_login_failed")
    if not user.active:
        return _ha_error(request, "errors.user_disabled")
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
    request: Request,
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
        return _redirect("/web/boxes/new", err=_t(request, "errors.box_duplicate"))
    return _redirect(
        f"/web/boxes/{box.id}", ok=_t(request, "boxes.created", code=box.code)
    )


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
            message=_t(request, "errors.box_not_found"),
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
    request: Request,
    item_id: str = Form(""),
    item_name: str = Form(""),
    quantity: int = Form(1),
    db: Session = Depends(get_db),
):
    box = box_service.get_box(db, box_id)
    if not box:
        return _redirect("/web/boxes", err=_t(request, "errors.box_not_found"))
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
            err=_t(request, "errors.item_not_found_create"),
        )
    if quantity < 1:
        return _redirect(
            f"/web/boxes/{box_id}", err=_t(request, "errors.quantity_positive")
        )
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
        return _redirect(
            f"/web/boxes/{box_id}", err=_service_error_text(request, exc)
        )
    return _redirect(
        f"/web/boxes/{box_id}",
        ok=_t(
            request,
            "boxes.item_added",
            quantity=quantity,
            name=item.name,
            code=box.code,
        ),
    )


@protected_router.post("/boxes/{box_id}/create-item")
def box_create_item(
    box_id: int,
    request: Request,
    name: str = Form(""),
    category_id: int = Form(...),
    unit: str = Form("ud"),
    quantity: int = Form(1),
    db: Session = Depends(get_db),
):
    box = box_service.get_box(db, box_id)
    if not box:
        return _redirect("/web/boxes", err=_t(request, "errors.box_not_found"))
    if not name.strip():
        return _redirect(
            f"/web/boxes/{box_id}", err=_t(request, "errors.name_empty")
        )
    if quantity < 1:
        return _redirect(
            f"/web/boxes/{box_id}", err=_t(request, "errors.quantity_positive")
        )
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
        return _redirect(
            f"/web/boxes/{box_id}", err=_item_error_text(request, exc)
        )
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
        return _redirect(
            f"/web/boxes/{box_id}", err=_service_error_text(request, exc)
        )
    return _redirect(
        f"/web/boxes/{box_id}",
        ok=_t(
            request,
            "boxes.item_created",
            name=item.name,
            code=box.code,
        ),
    )


@protected_router.post("/boxes/{box_id}/remove")
def box_remove_item(
    box_id: int,
    request: Request,
    item_id: int = Form(...),
    quantity: int = Form(1),
    db: Session = Depends(get_db),
):
    box = box_service.get_box(db, box_id)
    if not box:
        return _redirect("/web/boxes", err=_t(request, "errors.box_not_found"))
    if quantity < 1:
        return _redirect(
            f"/web/boxes/{box_id}", err=_t(request, "errors.quantity_positive")
        )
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
        return _redirect(
            f"/web/boxes/{box_id}", err=_service_error_text(request, exc)
        )
    return _redirect(
        f"/web/boxes/{box_id}",
        ok=_t(request, "boxes.item_removed", quantity=quantity, code=box.code),
    )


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
    return render(request, "_box_contents.html", context, status_code=status_code)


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
                message=_t(request, "errors.box_not_found"),
            )
        return _redirect("/web/boxes", err=_t(request, "errors.box_not_found"))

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
                request, db, fresh, err=_service_error_text(request, exc), status_code=400
            )
        return _redirect(
            f"/web/boxes/{box_id}", err=_service_error_text(request, exc)
        )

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
                message=_t(request, "errors.box_not_found"),
            )
        return _redirect("/web/boxes", err=_t(request, "errors.box_not_found"))

    if quantity < 0:
        message = _t(request, "errors.quantity_non_negative")
        if htmx:
            return _render_contents(
                request, db, box, err=message, status_code=400
            )
        return _redirect(f"/web/boxes/{box_id}", err=message)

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
                request, db, fresh, err=_service_error_text(request, exc), status_code=400
            )
        return _redirect(
            f"/web/boxes/{box_id}", err=_service_error_text(request, exc)
        )

    if htmx:
        fresh = box_service.get_box(db, box_id)
        return _render_contents(request, db, fresh)
    return _redirect(f"/web/boxes/{box_id}")


@protected_router.post("/boxes/{box_id}/transfer")
def box_transfer_item(
    box_id: int,
    request: Request,
    item_id: int = Form(...),
    quantity: int = Form(1),
    destination_box_id: int = Form(...),
    db: Session = Depends(get_db),
):
    box = box_service.get_box(db, box_id)
    if not box:
        return _redirect("/web/boxes", err=_t(request, "errors.box_not_found"))
    if quantity < 1:
        return _redirect(
            f"/web/boxes/{box_id}", err=_t(request, "errors.quantity_positive")
        )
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
        return _redirect(
            f"/web/boxes/{box_id}", err=_service_error_text(request, exc)
        )
    return _redirect(
        f"/web/boxes/{box_id}",
        ok=_t(request, "boxes.item_moved", quantity=quantity),
    )


@protected_router.post("/boxes/{box_id}/edit")
def box_edit(
    box_id: int,
    request: Request,
    description: str = Form(""),
    location: str = Form(""),
    nfc_tag: str = Form(""),
    capacity_note: str = Form(""),
    db: Session = Depends(get_db),
):
    box = box_service.get_box(db, box_id)
    if not box:
        return _redirect("/web/boxes", err=_t(request, "errors.box_not_found"))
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
        return _redirect(
            f"/web/boxes/{box_id}", err=_t(request, "errors.nfc_taken")
        )
    return _redirect(
        f"/web/boxes/{box_id}", ok=_t(request, "boxes.updated")
    )


@protected_router.post("/boxes/{box_id}/delete")
def box_deactivate(box_id: int, request: Request, db: Session = Depends(get_db)):
    box = box_service.get_box(db, box_id)
    if not box:
        return _redirect("/web/boxes", err=_t(request, "errors.box_not_found"))
    box.active = False
    db.commit()
    return _redirect(
        "/web/boxes", ok=_t(request, "boxes.deactivated", code=box.code)
    )


# ---------------------------------------------------------------------------
# Artículos
# ---------------------------------------------------------------------------


@protected_router.post("/categories")
def category_create(request: Request, name: str = Form(""), db: Session = Depends(get_db)):
    if not name.strip():
        return _redirect(
            "/web/items", err=_t(request, "errors.category_name_empty")
        )
    try:
        category = category_service.create_category(db, CategoryCreate(name=name.strip()))
    except ValueError as exc:
        db.rollback()
        return _redirect("/web/items", err=_item_error_text(request, exc))
    return _redirect(
        "/web/items", ok=_t(request, "items.created", name=category.name)
    )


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
            err_msg=_t(request, "errors.name_empty"),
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
            err_msg=_item_error_text(request, exc),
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
            message=_t(request, "errors.item_not_found"),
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
    request: Request,
    alias: str = Form(""),
    db: Session = Depends(get_db),
):
    if not alias.strip():
        return _redirect(
            f"/web/items/{item_id}", err=_t(request, "errors.alias_empty")
        )
    try:
        item_service.add_alias(db, item_id, alias.strip())
    except LookupError as exc:
        return _redirect("/web/items", err=_item_error_text(request, exc))
    except ValueError as exc:
        db.rollback()
        return _redirect(
            f"/web/items/{item_id}", err=_item_error_text(request, exc)
        )
    return _redirect(
        f"/web/items/{item_id}",
        ok=_t(request, "items.alias_added", alias=alias.strip()),
    )


@protected_router.post("/items/{item_id}/merge")
def item_merge(
    item_id: int,
    request: Request,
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
        return _redirect(
            f"/web/items/{item_id}", err=_t(request, "errors.merge_target")
        )
    try:
        summary = item_service.merge_items(db, item_id, target_id)
    except LookupError as exc:
        return _redirect(
            f"/web/items/{item_id}", err=_item_error_text(request, exc)
        )
    except ValueError as exc:
        db.rollback()
        return _redirect(
            f"/web/items/{item_id}", err=_item_error_text(request, exc)
        )
    return _redirect(
        f"/web/items/{summary['into_item_id']}",
        ok=_t(
            request,
            "items.merged",
            quantity=summary["quantity_moved"],
            movements=summary["movements_moved"],
            aliases=summary["aliases_moved"],
        ),
    )


@protected_router.post("/items/{item_id}/delete")
def item_deactivate(item_id: int, request: Request, db: Session = Depends(get_db)):
    detail = item_service.get_item_detail(db, item_id)
    if not detail:
        return _redirect("/web/items", err=_t(request, "errors.item_not_found"))
    item = db.query(Item).filter(Item.id == item_id).first()
    if item:
        item.active = False
        db.commit()
    return _redirect(
        "/web/items", ok=_t(request, "items.deactivated", name=detail["name"])
    )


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
    request: Request,
    username: str = Form(""),
    password: str = Form(""),
    role: str = Form("viewer"),
    db: Session = Depends(get_db),
):
    try:
        user = user_service.create_user(db, username, password, role)
    except ValueError as exc:
        db.rollback()
        return _redirect("/web/users", err=_user_error_text(request, exc))
    return _redirect(
        "/web/users", ok=_t(request, "users.created", username=user.username)
    )


def _user_or_error(db: Session, user_id: int):
    user = user_service.get_by_id(db, user_id)
    if user is None:
        return None
    return user


@protected_router.post("/users/{user_id}/role")
def users_set_role(
    user_id: int,
    request: Request,
    role: str = Form("viewer"),
    db: Session = Depends(get_db),
):
    user = _user_or_error(db, user_id)
    if user is None:
        return _redirect("/web/users", err=_t(request, "errors.user_not_found"))
    try:
        user_service.set_role(db, user, role)
    except ValueError as exc:
        db.rollback()
        return _redirect("/web/users", err=_user_error_text(request, exc))
    return _redirect(
        "/web/users", ok=_t(request, "users.role_updated", username=user.username)
    )


@protected_router.post("/users/{user_id}/password")
def users_set_password(
    user_id: int,
    request: Request,
    password: str = Form(""),
    db: Session = Depends(get_db),
):
    user = _user_or_error(db, user_id)
    if user is None:
        return _redirect("/web/users", err=_t(request, "errors.user_not_found"))
    try:
        user_service.set_password(db, user, password)
    except ValueError as exc:
        db.rollback()
        return _redirect("/web/users", err=_user_error_text(request, exc))
    response = _redirect(
        "/web/users",
        ok=_t(request, "users.password_updated", username=user.username),
    )
    session = getattr(request.state, "web_session", None)
    if session and not session.is_token and session.uid == user.id:
        _set_session_cookie(response, make_session_cookie(user))
    return response


@protected_router.post("/users/{user_id}/active")
def users_set_active(
    user_id: int,
    request: Request,
    active: str = Form("false"),
    db: Session = Depends(get_db),
):
    user = _user_or_error(db, user_id)
    if user is None:
        return _redirect("/web/users", err=_t(request, "errors.user_not_found"))
    desired = active.strip().lower() in ("true", "1", "yes", "on")
    try:
        user_service.set_active(db, user, desired)
    except ValueError as exc:
        db.rollback()
        return _redirect("/web/users", err=_user_error_text(request, exc))
    key = "users.activated" if desired else "users.deactivated"
    return _redirect(
        "/web/users", ok=_t(request, key, username=user.username)
    )


@protected_router.post("/users/{user_id}/delete")
def users_delete(
    user_id: int, request: Request, db: Session = Depends(get_db)
):
    user = _user_or_error(db, user_id)
    if user is None:
        return _redirect("/web/users", err=_t(request, "errors.user_not_found"))
    name = user.username
    try:
        user_service.delete_user(db, user)
    except ValueError as exc:
        db.rollback()
        return _redirect("/web/users", err=_user_error_text(request, exc))
    return _redirect(
        "/web/users", ok=_t(request, "users.deleted", username=name)
    )
