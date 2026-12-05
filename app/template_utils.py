"""Shared template rendering utilities."""

import os
from pathlib import Path

from fastapi import Request
from fastapi.templating import Jinja2Templates

from .csrf import get_csrf_token, set_csrf_cookie, CSRF_FORM_FIELD
from .display_flags import carried_display_flags, with_display_flags
from .utils import format_price, get_stock_status, get_bundle_stock_status, is_sync_stale, calculate_cx_actual_price
from .services.fio_sync import get_sync_staleness
from .services.cx_sync import get_sync_age_string as get_cx_sync_age
from .admin import is_admin


# Cache-busting: get static file modification times at startup
STATIC_DIR = Path(__file__).parent / "static"


def get_static_version(filename: str) -> str:
    """Get file modification time as version string for cache-busting."""
    filepath = STATIC_DIR / filename
    try:
        mtime = int(os.path.getmtime(filepath))
        return str(mtime)
    except OSError:
        return "1"


def condense_number(value: float | int | None) -> str:
    """
    Condense large numbers for narrow displays.
    1500000 → 1.5m, 250000 → 250k, 1500 → 1.5k, 150 → 150
    """
    if value is None:
        return "—"

    value = float(value)

    if value >= 1_000_000:
        condensed = value / 1_000_000
        # Show 1 decimal if needed, otherwise whole number
        if condensed == int(condensed):
            return f"{int(condensed)}m"
        return f"{condensed:.1f}m".rstrip('0').rstrip('.')  + "m" if condensed != int(condensed) else f"{int(condensed)}m"
    elif value >= 1_000:
        condensed = value / 1_000
        if condensed == int(condensed):
            return f"{int(condensed)}k"
        return f"{condensed:.1f}k".rstrip('0').rstrip('.') + "k" if condensed != int(condensed) else f"{int(condensed)}k"
    else:
        if value == int(value):
            return str(int(value))
        return f"{value:.1f}"


def _condense_number_clean(value: float | int | None) -> str:
    """
    Condense large numbers for narrow displays.
    1500000 → 1.5m, 250000 → 250k, 1500 → 1.5k, 150 → 150
    """
    if value is None:
        return "—"

    value = float(value)

    if value >= 1_000_000:
        condensed = value / 1_000_000
        if condensed == int(condensed):
            return f"{int(condensed)}m"
        return f"{condensed:.1f}m"
    elif value >= 1_000:
        condensed = value / 1_000
        if condensed == int(condensed):
            return f"{int(condensed)}k"
        return f"{condensed:.1f}k"
    else:
        if value == int(value):
            return str(int(value))
        return f"{value:.1f}"


# Replace the buggy version with the clean one
condense_number = _condense_number_clean


# CX station abbreviations (only 5 CX stations exist)
CX_ABBREVIATIONS = {
    "Antares Station": "ANT",
    "Moria Station": "MOR",
    "Benten Station": "BEN",
    "Hortus Station": "HRT",
    "Arclight Station": "ARC",
    "Hubur Station": "HUB"
}


def abbreviate_location(location: str | None) -> str:
    """Abbreviate CX station names for narrow displays."""
    if not location:
        return "—"
    return CX_ABBREVIATIONS.get(location, location)


def get_display_context(request: Request) -> dict:
    """
    Determine the display mode from the display flags this request carries.
    Returns dict with display_classes and chrome_visible for templates.

    The flags come from the page URL (see carried_display_flags, which also
    covers a page rendered in answer to a form POST):
    - ?embed=1 → force-narrow + no-chrome (full embed mode)
    - ?embed=0 → force-desktop + chrome visible
    - ?narrow=1 → force-narrow only
    - ?chrome=0 → no-chrome only
    """
    params = carried_display_flags(request)

    classes = []
    chrome_visible = True

    embed = params.get("embed")
    narrow = params.get("narrow")
    chrome = params.get("chrome")

    if embed == "1":
        classes.append("force-narrow")
        classes.append("no-chrome")
        chrome_visible = False
    elif embed == "0":
        classes.append("force-desktop")
    else:
        # Check individual overrides
        if narrow == "1":
            classes.append("force-narrow")
        if chrome == "0":
            classes.append("no-chrome")
            chrome_visible = False

    return {
        "display_classes": " ".join(classes),
        "chrome_visible": chrome_visible,
    }


# Shared templates instance
templates = Jinja2Templates(directory="app/templates")
templates.env.globals["format_price"] = format_price
templates.env.globals["get_stock_status"] = get_stock_status
templates.env.globals["get_bundle_stock_status"] = get_bundle_stock_status
templates.env.globals["get_sync_staleness"] = get_sync_staleness
templates.env.globals["get_cx_sync_age"] = get_cx_sync_age
templates.env.globals["calculate_cx_actual_price"] = calculate_cx_actual_price
templates.env.globals["is_sync_stale"] = is_sync_stale
templates.env.globals["is_admin"] = is_admin
templates.env.globals["csrf_field_name"] = CSRF_FORM_FIELD
templates.env.globals["condense_number"] = condense_number
templates.env.globals["abbreviate_location"] = abbreviate_location
templates.env.globals["static_version"] = get_static_version


def render_template(request: Request, template_name: str, context: dict, status_code: int = 200):
    """Render a template with CSRF token and display context automatically added."""
    csrf_token = get_csrf_token(request)
    context["csrf_token"] = csrf_token

    # Add display context for responsive/embed mode
    display_ctx = get_display_context(request)
    context["display_classes"] = display_ctx["display_classes"]
    context["chrome_visible"] = display_ctx["chrome_visible"]
    # A page rendered in answer to a POST sits at the form's fixed URL, so its
    # own forms must carry the flags in their action to keep them.
    context["display_query"] = with_display_flags(request, "")

    response = templates.TemplateResponse(template_name, context, status_code=status_code)
    set_csrf_cookie(response, csrf_token, request)
    return response
