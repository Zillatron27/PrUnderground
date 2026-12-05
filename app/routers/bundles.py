"""Bundles router - CRUD operations for multi-item bundles."""

import json
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException, Request, Form, Query
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session
from typing import Any, Optional

from ..database import get_db
from ..models import User, Bundle, BundleItem, BundleStockMode
from ..schemas import VALID_CURRENCIES, BundleImport, validate_form
from ..utils import clear_fio_quantity_if_relinked, merge_bundle_item_quantities
from ..audit import log_audit, AuditAction
from ..csrf import verify_csrf
from ..display_flags import redirect_to
from ..services.telemetry import increment_stat, Metrics
from ..template_utils import templates, render_template
from ..services.planet_sync import get_all_locations_from_db
from ..services.fio_lookup import load_storage_locations
from .auth import get_current_user, login_required, require_user
from .listings import render_storages_select
from ..clock import utc_now

router = APIRouter()


@router.get("/", response_class=HTMLResponse)
async def browse_bundles(
    request: Request,
    location: Optional[str] = Query(None),
    db: Session = Depends(get_db),
) -> HTMLResponse:
    """Browse all bundles, optionally filtered by location."""
    now = utc_now()
    query = db.query(Bundle).join(User)

    # Filter out expired bundles
    query = query.filter(
        (Bundle.expires_at.is_(None)) | (Bundle.expires_at > now)
    )

    # Filter by location
    if location:
        query = query.filter(Bundle.location.ilike(f"%{location}%"))

    bundles = query.order_by(Bundle.updated_at.desc()).all()
    current_user = get_current_user(request, db)

    # Get unique locations from active bundles
    location_query = db.query(Bundle).filter(
        (Bundle.expires_at.is_(None)) | (Bundle.expires_at > now)
    )
    all_bundles = location_query.all()
    available_locations = sorted(set(
        b.location for b in all_bundles if b.location
    ))

    return render_template(
        request,
        "bundles/browse.html",
        {
            "request": request,
            "title": "Browse Bundles",
            "bundles": bundles,
            "current_user": current_user,
            "filter_location": location or "",
            "available_locations": available_locations,
        },
    )


@router.get("/{bundle_id}/detail", response_class=HTMLResponse)
async def get_bundle_detail(
    request: Request,
    bundle_id: int,
    db: Session = Depends(get_db),
) -> HTMLResponse:
    """HTMX endpoint: Get bundle detail modal content."""
    bundle = db.query(Bundle).filter(Bundle.id == bundle_id).first()

    if not bundle:
        raise HTTPException(status_code=404, detail="Bundle not found")

    return templates.TemplateResponse(
        request,
        "partials/bundle_modal.html",
        {"request": request, "bundle": bundle},
    )


@router.get("/new", response_class=HTMLResponse)
async def new_bundle_form(
    request: Request,
    db: Session = Depends(get_db),
) -> HTMLResponse:
    """Show the new bundle form."""
    user = require_user(request, db)

    return render_template(
        request,
        "bundles/form.html",
        {
            "request": request,
            "title": "Create Bundle",
            "user": user,
            "current_user": user,
            "bundle": None,
            "currencies": VALID_CURRENCIES,
            "has_fio_key": bool(user.fio_api_key),
            "stock_modes": BundleStockMode,
        },
    )


@router.get("/api/item-row", response_class=HTMLResponse)
async def get_item_row(
    request: Request,
    index: int = Query(...),
    db: Session = Depends(get_db),
) -> HTMLResponse:
    """HTMX endpoint: Get a new item row for dynamic form."""
    require_user(request, db)

    return templates.TemplateResponse(
        request,
        "partials/bundle_item_row.html",
        {
            "request": request,
            "index": index,
            "item": None,
        },
    )


@router.get("/api/locations", response_class=HTMLResponse)
async def get_locations_datalist(
    request: Request,
    db: Session = Depends(get_db),
) -> HTMLResponse:
    """HTMX endpoint: Get all locations for datalist from database."""
    locations = get_all_locations_from_db(db)

    return templates.TemplateResponse(
        request,
        "partials/locations_datalist.html",
        {"request": request, "locations": locations},
    )


@router.get("/api/storages", response_class=HTMLResponse)
async def get_storages_select(
    request: Request,
    db: Session = Depends(get_db),
    selected: Optional[str] = Query(None),
) -> HTMLResponse:
    """HTMX endpoint: Get storage locations for dropdown (cached)."""
    user = require_user(request, db)
    return await render_storages_select(request, user, db, selected)


async def submitted_items(request: Request) -> list[dict[str, Any]]:
    """
    The bundle form's item rows (item_ticker_0, item_qty_0, ...) as import-style items.

    Rows with no ticker are blank rows and skipped. A blank quantity means 1,
    the form's default; one that is not a whole number is a 400.
    """
    form_data = await request.form()
    items: list[dict[str, Any]] = []
    index = 0
    while f"item_ticker_{index}" in form_data:
        ticker = str(form_data.get(f"item_ticker_{index}", "")).strip()
        quantity_text = str(form_data.get(f"item_qty_{index}", "")).strip()
        if ticker:
            item: dict[str, Any] = {"material_ticker": ticker}
            if quantity_text:
                try:
                    item["quantity"] = int(quantity_text)
                except ValueError:
                    raise HTTPException(
                        status_code=400, detail=f"items.{index}.quantity: must be a whole number"
                    )
            items.append(item)
        index += 1

    if not items:
        raise HTTPException(status_code=400, detail="Bundle must have at least one item")
    return items


def validated_bundle_form(
    *,
    form_items: list[dict[str, Any]],
    name: str,
    description: Optional[str],
    quantity: Optional[int],
    price: Optional[float],
    currency: Optional[str],
    location: Optional[str],
    listing_type: str,
    expires_at: Optional[str],
    notes: Optional[str],
    contact_me: Optional[str],
    stock_mode: str,
    storage_id: Optional[str],
    storage_name: Optional[str],
    ready_quantity: Optional[int],
    low_stock_threshold: Optional[int],
) -> BundleImport:
    """
    The bundle form's fields as a record checked by the import schema's rules.

    Raises a 400 for bad input (domain rule R8): an unknown stock mode or
    listing type, an unknown currency, a negative price, quantity or
    threshold, or an item quantity below 1. Zero or blank quantities are valid.
    Only the fields of the chosen stock mode are kept; the others are cleared.
    """
    # "Contact me" pricing stores no price.
    if contact_me:
        price = None
        currency = None

    # Expiry is a date; the bundle expires at the end of that day.
    expires_at_dt = None
    if expires_at and listing_type == "special":
        try:
            expires_at_dt = datetime.strptime(expires_at, "%Y-%m-%d").replace(hour=23, minute=59, second=59)
        except ValueError:
            pass

    return validate_form(BundleImport, {
        "name": name,
        "description": description,
        "quantity": quantity if stock_mode == BundleStockMode.MANUAL.value else None,
        "price": price,
        "currency": currency,
        "location": location,
        "listing_type": listing_type,
        "expires_at": expires_at_dt.isoformat() if expires_at_dt else None,
        "notes": notes,
        "stock_mode": stock_mode,
        "storage_id": storage_id if stock_mode == BundleStockMode.FIO_SYNC.value else None,
        "storage_name": storage_name if stock_mode == BundleStockMode.FIO_SYNC.value else None,
        "ready_quantity": ready_quantity if stock_mode == BundleStockMode.MADE_TO_ORDER.value else None,
        "low_stock_threshold": low_stock_threshold,
        "items": form_items,
    })


@router.post("/new")
async def create_bundle(
    request: Request,
    name: str = Form(...),
    description: Optional[str] = Form(None),
    quantity: Optional[int] = Form(None),
    price: Optional[float] = Form(None),
    currency: Optional[str] = Form(None),
    location: Optional[str] = Form(None),
    listing_type: str = Form("standing"),
    expires_at: Optional[str] = Form(None),
    notes: Optional[str] = Form(None),
    contact_me: Optional[str] = Form(None),
    stock_mode: str = Form("manual"),
    storage_id: Optional[str] = Form(None),
    storage_name: Optional[str] = Form(None),
    ready_quantity: Optional[int] = Form(None),
    low_stock_threshold: Optional[int] = Form(None),
    csrf_token: Optional[str] = Form(None),
    db: Session = Depends(get_db),
) -> RedirectResponse:
    """Create a new bundle with items."""
    await verify_csrf(request, csrf_token)
    user = get_current_user(request, db)
    if not user:
        raise login_required(request)

    record = validated_bundle_form(
        form_items=await submitted_items(request),
        name=name,
        description=description,
        quantity=quantity,
        price=price,
        currency=currency,
        location=location,
        listing_type=listing_type,
        expires_at=expires_at,
        notes=notes,
        contact_me=contact_me,
        stock_mode=stock_mode,
        storage_id=storage_id,
        storage_name=storage_name,
        ready_quantity=ready_quantity,
        low_stock_threshold=low_stock_threshold,
    )

    bundle = Bundle(user_id=user.id, **record.model_dump(exclude={"items"}))
    bundle.items = [BundleItem(**item.model_dump()) for item in record.items]
    db.add(bundle)
    db.commit()
    db.refresh(bundle)

    log_audit(
        db,
        AuditAction.BUNDLE_CREATED,
        user_id=user.id,
        entity_type="bundle",
        entity_id=bundle.id,
        details={"name": bundle.name, "item_count": len(record.items)},
    )
    increment_stat(db, Metrics.BUNDLES_CREATED)

    return redirect_to(request, "/dashboard")


@router.get("/{bundle_id}/edit", response_class=HTMLResponse)
async def edit_bundle_form(
    request: Request,
    bundle_id: int,
    db: Session = Depends(get_db),
) -> HTMLResponse:
    """Show the edit form for a bundle."""
    user = require_user(request, db)
    bundle = db.query(Bundle).filter(Bundle.id == bundle_id).first()

    if not bundle:
        raise HTTPException(status_code=404, detail="Bundle not found")
    if bundle.user_id != user.id:
        raise HTTPException(status_code=403, detail="Not your bundle")

    return render_template(
        request,
        "bundles/form.html",
        {
            "request": request,
            "title": "Edit Bundle",
            "user": user,
            "current_user": user,
            "bundle": bundle,
            "currencies": VALID_CURRENCIES,
            "has_fio_key": bool(user.fio_api_key),
            "stock_modes": BundleStockMode,
        },
    )


@router.post("/{bundle_id}/edit")
async def update_bundle(
    request: Request,
    bundle_id: int,
    name: str = Form(...),
    description: Optional[str] = Form(None),
    quantity: Optional[int] = Form(None),
    price: Optional[float] = Form(None),
    currency: Optional[str] = Form(None),
    location: Optional[str] = Form(None),
    listing_type: str = Form("standing"),
    expires_at: Optional[str] = Form(None),
    notes: Optional[str] = Form(None),
    contact_me: Optional[str] = Form(None),
    stock_mode: str = Form("manual"),
    storage_id: Optional[str] = Form(None),
    storage_name: Optional[str] = Form(None),
    ready_quantity: Optional[int] = Form(None),
    low_stock_threshold: Optional[int] = Form(None),
    csrf_token: Optional[str] = Form(None),
    db: Session = Depends(get_db),
) -> RedirectResponse:
    """Update an existing bundle."""
    await verify_csrf(request, csrf_token)
    user = get_current_user(request, db)
    if not user:
        raise login_required(request)

    bundle = db.query(Bundle).filter(Bundle.id == bundle_id).first()
    if not bundle:
        raise HTTPException(status_code=404, detail="Bundle not found")
    if bundle.user_id != user.id:
        raise HTTPException(status_code=403, detail="Not your bundle")

    record = validated_bundle_form(
        form_items=await submitted_items(request),
        name=name,
        description=description,
        quantity=quantity,
        price=price,
        currency=currency,
        location=location,
        listing_type=listing_type,
        expires_at=expires_at,
        notes=notes,
        contact_me=contact_me,
        stock_mode=stock_mode,
        storage_id=storage_id,
        storage_name=storage_name,
        ready_quantity=ready_quantity,
        low_stock_threshold=low_stock_threshold,
    )

    # Leaving FIO_SYNC clears the storage too, so this also drops the figure then.
    clear_fio_quantity_if_relinked(bundle, record.storage_id)
    for field, value in record.model_dump(exclude={"items"}).items():
        setattr(bundle, field, value)
    # Assigning the collection lets delete-orphan remove the old items.
    bundle.items = [BundleItem(**item.model_dump()) for item in record.items]

    db.commit()

    log_audit(
        db,
        AuditAction.BUNDLE_UPDATED,
        user_id=user.id,
        entity_type="bundle",
        entity_id=bundle.id,
        details={"name": bundle.name, "item_count": len(record.items)},
    )

    return redirect_to(request, "/dashboard")


def preview_item_rows(items_json: str) -> Optional[list[tuple[str, int]]]:
    """
    The (ticker, quantity) rows the bundle form sent for a preview.

    The form sends a JSON list of {"ticker": ..., "qty": ...} objects; a
    missing qty means 1, as on the form. Returns None when the list cannot be
    read: not JSON, not a list, an entry that is not an object, a ticker that
    is not text or a quantity that is not a whole number. The query string is
    client-controlled, so none of that may reach the stock arithmetic.
    """
    try:
        entries = json.loads(items_json)
    except json.JSONDecodeError:
        return None
    if not isinstance(entries, list):
        return None

    rows = []
    for entry in entries:
        if not isinstance(entry, dict):
            return None
        ticker = entry.get("ticker", "")
        quantity = entry.get("qty", 1)
        # bool is a subclass of int, but true is not a quantity.
        if not isinstance(ticker, str) or isinstance(quantity, bool) or not isinstance(quantity, int):
            return None
        rows.append((ticker.upper(), quantity))
    return rows


@router.get("/api/inventory-preview", response_class=HTMLResponse)
async def get_inventory_preview(
    request: Request,
    storage_id: str = Query(...),
    items: str = Query(...),
    db: Session = Depends(get_db),
) -> HTMLResponse:
    """HTMX endpoint: Get inventory preview for bundle items."""
    user = require_user(request, db)

    item_rows = preview_item_rows(items)
    if item_rows is None:
        return templates.TemplateResponse(
            request,
            "partials/bundle_inventory_preview.html",
            {"request": request, "items_unreadable": True},
        )
    if not item_rows:
        return HTMLResponse("")

    # The same storage data the dropdown and the dashboard sync use, so the
    # preview counts stock exactly as the sync will.
    lookup = await load_storage_locations(user, db)
    if lookup.data is None:
        return templates.TemplateResponse(
            request,
            "partials/bundle_inventory_preview.html",
            {"request": request, "fio_unavailable": True},
        )
    inventory: dict[str, int] = {}
    for location in lookup.data:
        if location["addressable_id"] == storage_id:
            inventory = location["items"]
            break

    # Rows of the same ticker are merged, as saving the bundle will merge them.
    required_per_ticker = merge_bundle_item_quantities(item_rows)

    # Calculate availability for each item
    preview_data = []
    min_can_make = None

    for ticker, required in required_per_ticker.items():
        in_stock = inventory.get(ticker, 0)
        can_make = in_stock // required if required > 0 else 0

        preview_data.append({
            "ticker": ticker,
            "required": required,
            "in_stock": in_stock,
            "can_make": can_make,
        })

        if min_can_make is None or can_make < min_can_make:
            min_can_make = can_make

    # Mark limiting items (only meaningful with multiple items)
    for item in preview_data:
        item["is_limiting"] = len(preview_data) > 1 and item["can_make"] == min_can_make

    return templates.TemplateResponse(
        request,
        "partials/bundle_inventory_preview.html",
        {
            "request": request,
            "items": preview_data,
            "can_make": min_can_make or 0,
            "stale_since": lookup.stale_since,
        },
    )


@router.post("/{bundle_id}/delete")
async def delete_bundle(
    request: Request,
    bundle_id: int,
    csrf_token: Optional[str] = Form(None),
    db: Session = Depends(get_db),
) -> RedirectResponse:
    """Delete a bundle."""
    await verify_csrf(request, csrf_token)
    user = require_user(request, db)
    bundle = db.query(Bundle).filter(Bundle.id == bundle_id).first()

    if not bundle:
        raise HTTPException(status_code=404, detail="Bundle not found")
    if bundle.user_id != user.id:
        raise HTTPException(status_code=403, detail="Not your bundle")

    # Capture details before deletion
    bundle_name = bundle.name
    deleted_id = bundle.id

    db.delete(bundle)  # Cascade deletes bundle items
    db.commit()

    log_audit(
        db,
        AuditAction.BUNDLE_DELETED,
        user_id=user.id,
        entity_type="bundle",
        entity_id=deleted_id,
        details={"name": bundle_name},
    )

    return redirect_to(request, "/dashboard")
