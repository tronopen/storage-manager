"""Web user management: local passwords, roles and Home Assistant SSO links."""

import re
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.models.web_user import WebUser
from app.services.normalize import normalize_name
from app.web.passwords import verify_password
from app.web.passwords import hash_password, dummy_verify

USERNAME_RE = re.compile(r"^[a-z0-9._-]{3,50}$")
ROLES = ("admin", "viewer")
MIN_PASSWORD_LENGTH = 10


def _normalize_username(username: str) -> str:
    norm = normalize_name((username or "").strip())
    if not USERNAME_RE.fullmatch(norm):
        raise ValueError(
            "El usuario debe tener entre 3 y 50 caracteres y usar solo "
            "letras minúsculas, números, puntos, guiones o guiones bajos."
        )
    return norm


def _validate_password(password: str) -> str:
    if not password or len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(
            f"La contraseña debe tener al menos {MIN_PASSWORD_LENGTH} caracteres."
        )
    return password


def _validate_role(role: str) -> str:
    if role not in ROLES:
        raise ValueError("Rol no válido.")
    return role


def get_by_id(db: Session, user_id: int) -> WebUser | None:
    return db.query(WebUser).filter(WebUser.id == user_id).first()


def get_by_username(db: Session, username: str) -> WebUser | None:
    norm = normalize_name((username or "").strip())
    if not norm:
        return None
    return db.query(WebUser).filter(WebUser.username_norm == norm).first()


def get_by_ha_user_id(db: Session, ha_user_id: str) -> WebUser | None:
    if not ha_user_id:
        return None
    return (
        db.query(WebUser)
        .filter(WebUser.ha_user_id == str(ha_user_id))
        .first()
    )


def count_active_users(db: Session) -> int:
    return (
        db.query(WebUser)
        .filter(WebUser.active.is_(True))
        .count()
    )


def count_active_admins(db: Session) -> int:
    return (
        db.query(WebUser)
        .filter(WebUser.active.is_(True), WebUser.role == "admin")
        .count()
    )


def list_users(db: Session) -> list[WebUser]:
    return db.query(WebUser).order_by(WebUser.username_norm.asc()).all()


def create_user(
    db: Session, username: str, password: str, role: str = "viewer"
) -> WebUser:
    norm = _normalize_username(username)
    _validate_password(password)
    _validate_role(role)
    if db.query(WebUser).filter(WebUser.username_norm == norm).first():
        raise ValueError("Ya existe un usuario con ese nombre.")
    user = WebUser(
        username=norm,
        username_norm=norm,
        password_hash=hash_password(password),
        role=role,
        active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def authenticate(
    db: Session, username: str, password: str
) -> WebUser | None:
    norm = normalize_name((username or "").strip())
    user = None
    if norm:
        user = (
            db.query(WebUser)
            .filter(WebUser.username_norm == norm)
            .first()
        )
    if not user or not user.active or not user.password_hash:
        # Equalise timing for unknown, inactive or SSO-only accounts.
        dummy_verify(password)
        return None
    if not verify_password(password, user.password_hash):
        return None
    user.last_login_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(user)
    return user


def set_password(db: Session, user: WebUser, password: str) -> None:
    _validate_password(password)
    user.password_hash = hash_password(password)
    db.commit()


def set_role(db: Session, user: WebUser, role: str) -> None:
    _validate_role(role)
    if (
        user.role == "admin"
        and user.active
        and role != "admin"
        and count_active_admins(db) <= 1
    ):
        raise ValueError("No se puede quitar el rol al último administrador activo.")
    user.role = role
    db.commit()


def set_active(db: Session, user: WebUser, active: bool) -> None:
    if (
        not active
        and user.role == "admin"
        and user.active
        and count_active_admins(db) <= 1
    ):
        raise ValueError("No se puede desactivar al último administrador activo.")
    user.active = active
    db.commit()


def delete_user(db: Session, user: WebUser) -> None:
    if (
        user.role == "admin"
        and user.active
        and count_active_admins(db) <= 1
    ):
        raise ValueError("No se puede borrar al último administrador activo.")
    db.delete(user)
    db.commit()


def _slugify_username(db: Session, name: str) -> str:
    base = normalize_name(name or "")
    base = re.sub(r"[^a-z0-9._-]+", "-", base).strip("-._")
    if not base:
        base = "ha-user"
    base = base[:50]
    if len(base) < 3:
        base = f"ha-{base}".ljust(3, "0")
    candidate = base
    suffix = 2
    while (
        db.query(WebUser)
        .filter(WebUser.username_norm == candidate)
        .first()
        is not None
    ):
        tail = f"-{suffix}"
        candidate = f"{base[: 50 - len(tail)]}{tail}"
        suffix += 1
    return candidate


def upsert_sso_user(
    db: Session, ha_user_id: str, name: str, is_owner: bool
) -> WebUser:
    ha_id = str(ha_user_id)
    display_name = (name or "").strip() or None
    user = get_by_ha_user_id(db, ha_id)
    if user is not None:
        user.display_name = display_name or user.display_name
        user.last_login_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(user)
        return user
    username = _slugify_username(db, display_name or ha_id)
    user = WebUser(
        username=username,
        username_norm=normalize_name(username),
        password_hash=None,
        role="admin" if is_owner else "viewer",
        active=True,
        ha_user_id=ha_id,
        display_name=display_name,
        last_login_at=datetime.now(timezone.utc),
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def touch_login(db: Session, user: WebUser) -> None:
    """Marca el último acceso (usado por el alta inicial y el SSO)."""
    user.last_login_at = datetime.now(timezone.utc)
    db.commit()
