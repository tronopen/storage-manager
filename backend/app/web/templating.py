"""Jinja2 setup and the render() helper for the /web UI.

Every /web template is rendered through ``render()`` so the context always
carries the active locale, a locale-bound ``t()`` function, ``fmt_dt`` and the
request object.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import Request
from fastapi.templating import Jinja2Templates

from app.web.i18n import (
    SUPPORTED,
    format_datetime,
    get_locale,
    t as translate,
)

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))


def _fmt_dt_for(locale: str):
    def fmt_dt(value, _locale: str | None = None) -> str:
        return format_datetime(value, _locale or locale)

    return fmt_dt


# Default filter/global for templates rendered outside render() (e.g. tests).
templates.env.filters["fmt_dt"] = _fmt_dt_for("es")
templates.env.globals["fmt_dt"] = _fmt_dt_for("es")


def render(
    request: Request,
    name: str,
    context: dict | None = None,
    status_code: int = 200,
):
    """Render ``name`` with locale-aware helpers injected into the context."""
    locale = getattr(request.state, "locale", None) or get_locale(request)
    ctx = dict(context or {})
    ctx.setdefault("request", request)
    ctx["locale"] = locale
    ctx["t"] = lambda key, **kwargs: translate(locale, key, **kwargs)
    ctx["fmt_dt"] = _fmt_dt_for(locale)
    ctx["supported_locales"] = SUPPORTED
    return templates.TemplateResponse(
        request=request,
        name=name,
        context=ctx,
        status_code=status_code,
    )
