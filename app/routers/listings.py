from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException, Request, Form, Query
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session
from typing import Optional

from sqlalchemy import case

from ..database import get_db
from ..models import Bundle, Exchange, User, Listing, PriceType
from ..services.fio_lookup import load_production_suggestions, load_storage_locations
from ..services.material_sync import get_all_materials_from_db, get_material_category_map
from ..services.planet_sync import EXCHANGE_CURRENCIES, get_all_locations_from_db
from ..services.public_listings import (
    known_locations,
    listing_location,
    public_listings,
    resolve_location,
)
from ..schemas import ListingImport, validate_form
from ..utils import (
    LISTING_PRICE_EXCHANGE_JOIN,
    LISTING_PRICE_SQL,
    LISTING_STATUS_ORDER,
    clear_fio_quantity_if_relinked,
    listing_unit_price,
)
from ..services.cx_sync import get_cx_prices_bulk, get_sync_age_string as get_cx_sync_age
from ..audit import log_audit, AuditAction
from ..csrf import verify_csrf
from ..display_flags import redirect_to
from ..services.telemetry import increment_stat, Metrics
from ..template_utils import templates, render_template
from .auth import get_current_user, login_required, require_user

router = APIRouter()

# Default sort: available items first, then most recently updated
DEFAULT_SORT = [("status", "asc"), ("updated", "desc")]

# Valid sortable columns and their SQLAlchemy column references
SORTABLE_COLUMNS = {
    "material": Listing.material_ticker,
    "quantity": Listing.effective_quantity,
    "price": LISTING_PRICE_SQL,
    "location": Listing.storage_name,
    "updated": Listing.updated_at,
    "status": LISTING_STATUS_ORDER,
}


def parse_sort_param(sort_param: Optional[str]) -> list[tuple[str, str]]:
    """Parse sort parameter like 'material:asc,location:desc' into list of tuples."""
    if not sort_param:
        return list(DEFAULT_SORT)

    result = []
    for part in sort_param.split(","):
        part = part.strip()
        if ":" in part:
            col, direction = part.split(":", 1)
            col = col.strip().lower()
            direction = direction.strip().lower()
            if col in SORTABLE_COLUMNS and direction in ("asc", "desc"):
                result.append((col, direction))
        else:
            col = part.strip().lower()
            if col in SORTABLE_COLUMNS:
                result.append((col, "asc"))

    return result if result else list(DEFAULT_SORT)


@router.get("/", response_class=HTMLResponse)
async def browse_listings(
    request: Request,
    material: Optional[str] = Query(None),
    location: Optional[str] = Query(None),
    sort: Optional[str] = Query(None),
    db: Session = Depends(get_db),
) -> HTMLResponse:
    """Browse all listings, optionally filtered. Materials datalist loaded via HTMX."""
    query = public_listings(db, material, location)

    # Parse and apply multi-column sorting
    sort_spec = parse_sort_param(sort)
    # The price sort needs the cached CX ask to calculate CX-relative prices.
    if any(col_name == "price" for col_name, _ in sort_spec):
        query = query.outerjoin(Exchange, LISTING_PRICE_EXCHANGE_JOIN)
    for col_name, direction in sort_spec:
        column = SORTABLE_COLUMNS[col_name]
        if col_name == "price":
            # Listings with a known price first, in either direction; then
            # CX-relative listings with no CX price to calculate from; contact
            # me last.
            price_group = case(
                (Listing.price_type == PriceType.CONTACT_ME, 2),
                (column.is_(None), 1),
                else_=0,
            )
            if direction == "asc":
                query = query.order_by(price_group, column.asc())
            else:
                query = query.order_by(price_group, column.desc())
        elif col_name == "status":
            # Computed expression — use asc/desc directly
            if direction == "asc":
                query = query.order_by(column.asc())
            else:
                query = query.order_by(column.desc())
        else:
            if direction == "asc":
                query = query.order_by(column.asc())
            else:
                query = query.order_by(column.desc())

    listings = query.all()
    current_user = get_current_user(request, db)

    # Get unique locations from active listings (from DB, no FIO call)
    available_locations = sorted({
        name for name in map(listing_location, public_listings(db)) if name
    })

    # Get CX prices for calculated price display
    cx_prices = get_cx_prices_bulk(db)
    cx_sync_age = get_cx_sync_age(db)

    # Get material category mapping for colored tickers
    material_categories = get_material_category_map(db)

    # Track page view
    increment_stat(db, Metrics.LISTINGS_VIEWED)

    return render_template(
        request,
        "listings/browse.html",
        {
            "request": request,
            "title": "Browse Listings",
            "listings": listings,
            "current_user": current_user,
            "filter_material": material or "",
            "filter_location": location or "",
            "available_locations": available_locations,
            "sort_spec": sort_spec,
            "sort_param": sort or "",
            "cx_prices": cx_prices,
            "cx_sync_age": cx_sync_age,
            "material_categories": material_categories,
        },
    )


@router.get("/api/materials", response_class=HTMLResponse)
async def get_materials_datalist(
    request: Request,
    category: Optional[str] = Query(None),
    db: Session = Depends(get_db),
) -> HTMLResponse:
    """HTMX endpoint: Get all materials for datalist from database."""
    all_materials = get_all_materials_from_db(db, category=category)

    return templates.TemplateResponse(
        request,
        "partials/materials_datalist.html",
        {"request": request, "all_materials": all_materials},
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


@router.get("/new", response_class=HTMLResponse)
async def new_listing_form(
    request: Request,
    db: Session = Depends(get_db),
) -> HTMLResponse:
    """Show the new listing form. FIO data loaded via HTMX."""
    user = require_user(request, db)

    return render_template(
        request,
        "listings/form.html",
        {
            "request": request,
            "title": "Create Listing",
            "user": user,
            "current_user": user,
            "listing": None,  # New listing, not editing
        },
    )


@router.get("/api/suggestions", response_class=HTMLResponse)
async def get_suggestions_datalist(request: Request, db: Session = Depends(get_db)) -> HTMLResponse:
    """HTMX endpoint: Get production suggestions for material picker (cached)."""
    user = require_user(request, db)
    # A datalist has nowhere to show a note, so a stale copy is simply used.
    lookup = await load_production_suggestions(user)

    return templates.TemplateResponse(
        request,
        "partials/suggestions_datalist.html",
        {"request": request, "suggestions": lookup.data or []},
    )


async def render_storages_select(
    request: Request, user: User, db: Session, selected: Optional[str]
) -> HTMLResponse:
    """
    The storage dropdown options, shared by the listing and bundle forms.

    A failed FIO lookup must not unlink anything (domain rule R3). Saving the
    form stores whatever option is selected, so when the currently linked
    storage (`selected`) is not among the options FIO gave us, because FIO
    could not be reached or no longer lists it, it is still offered as the
    selected option, built from the id and name already stored on the
    user's listing or bundle.
    """
    lookup = await load_storage_locations(user, db)
    storages = [s for s in (lookup.data or []) if s["type"] in ("WAREHOUSE_STORE", "STORE")]

    saved_storage = None
    if selected and selected not in {s["addressable_id"] for s in storages}:
        saved_storage = {"id": selected, "name": stored_storage_name(db, user, selected)}

    return templates.TemplateResponse(
        request,
        "partials/storages_select.html",
        {
            "request": request,
            "storages": storages,
            "selected": selected,
            "saved_storage": saved_storage,
            "has_fio_key": bool(user.fio_api_key),
            "fio_unavailable": lookup.unavailable,
            "stale_since": lookup.stale_since,
        },
    )


def stored_storage_name(db: Session, user: User, storage_id: str) -> Optional[str]:
    """The name stored with this storage on one of the user's own listings or bundles."""
    for model in (Listing, Bundle):
        name = (
            db.query(model.storage_name)
            .filter(model.user_id == user.id, model.storage_id == storage_id, model.storage_name.is_not(None))
            .limit(1)
            .scalar()
        )
        if name:
            return name
    return None


@router.get("/api/storages", response_class=HTMLResponse)
async def get_storages_select(
    request: Request,
    db: Session = Depends(get_db),
    selected: Optional[str] = Query(None),
) -> HTMLResponse:
    """HTMX endpoint: Get storage locations for dropdown (cached)."""
    user = require_user(request, db)
    return await render_storages_select(request, user, db, selected)


def validated_listing_form(
    *,
    material_ticker: str,
    quantity: Optional[int],
    price_type: str,
    price_value_absolute: Optional[float],
    price_value_cx: Optional[float],
    price_exchange: Optional[str],
    cx_offset_type: Optional[str],
    location: Optional[str],
    listing_type: str,
    notes: Optional[str],
    storage_id: Optional[str],
    storage_name: Optional[str],
    reserve_quantity: Optional[int],
    low_stock_threshold: Optional[int],
    expires_at: Optional[str],
) -> ListingImport:
    """
    The listing form's fields as a record checked by the import schema's rules.

    Raises a 400 for bad input (domain rule R8): an unknown price or listing
    type, a negative quantity, reserve, threshold or absolute price, or an
    exchange that is not offered. A CX-relative offset may be negative, and
    zero or blank quantities are valid.
    """
    # The form has one price input per price type; only the chosen one counts.
    if price_type == "absolute":
        price_value = price_value_absolute
    elif price_type == "cx_relative":
        price_value = price_value_cx
    else:
        price_value = None

    # Expiry is a date; the listing expires at the end of that day.
    expires_at_dt = None
    if expires_at and listing_type == "special":
        try:
            expires_at_dt = datetime.strptime(expires_at, "%Y-%m-%d").replace(hour=23, minute=59, second=59)
        except ValueError:
            pass

    return validate_form(ListingImport, {
        "material_ticker": material_ticker,
        "quantity": quantity,
        "price_type": price_type,
        "price_value": price_value,
        "price_exchange": price_exchange,
        "price_cx_is_absolute": cx_offset_type == "absolute",
        "location": location,
        "storage_id": storage_id,
        "storage_name": storage_name,
        "reserve_quantity": reserve_quantity,
        # A blank threshold means the default, as the form's placeholder says.
        "low_stock_threshold": low_stock_threshold if low_stock_threshold is not None else 10,
        "listing_type": listing_type,
        "notes": notes,
        "expires_at": expires_at_dt.isoformat() if expires_at_dt else None,
    })


@router.post("/new")
async def create_listing(
    request: Request,
    material_ticker: str = Form(...),
    quantity: Optional[int] = Form(None),
    price_type: str = Form(...),
    price_value_absolute: Optional[float] = Form(None),
    price_value_cx: Optional[float] = Form(None),
    price_exchange: Optional[str] = Form(None),
    cx_offset_type: Optional[str] = Form("percent"),
    location: Optional[str] = Form(None),
    listing_type: str = Form("standing"),
    notes: Optional[str] = Form(None),
    storage_id: Optional[str] = Form(None),
    storage_name: Optional[str] = Form(None),
    reserve_quantity: Optional[int] = Form(None),
    low_stock_threshold: Optional[int] = Form(10),
    expires_at: Optional[str] = Form(None),
    csrf_token: Optional[str] = Form(None),
    db: Session = Depends(get_db),
) -> RedirectResponse:
    """Create a new listing."""
    await verify_csrf(request, csrf_token)
    user = get_current_user(request, db)
    if not user:
        raise login_required(request)

    record = validated_listing_form(
        material_ticker=material_ticker,
        quantity=quantity,
        price_type=price_type,
        price_value_absolute=price_value_absolute,
        price_value_cx=price_value_cx,
        price_exchange=price_exchange,
        cx_offset_type=cx_offset_type,
        location=location,
        listing_type=listing_type,
        notes=notes,
        storage_id=storage_id,
        storage_name=storage_name,
        reserve_quantity=reserve_quantity,
        low_stock_threshold=low_stock_threshold,
        expires_at=expires_at,
    )

    listing = Listing(user_id=user.id, **record.model_dump())
    db.add(listing)
    db.commit()
    db.refresh(listing)

    log_audit(
        db,
        AuditAction.LISTING_CREATED,
        user_id=user.id,
        entity_type="listing",
        entity_id=listing.id,
        details={"material": record.material_ticker},
    )
    increment_stat(db, Metrics.LISTINGS_CREATED)

    return redirect_to(request, "/dashboard")


@router.get("/{public_id}/contract", response_class=HTMLResponse)
async def contract_dialog(
    request: Request,
    public_id: str,
    db: Session = Depends(get_db),
) -> HTMLResponse:
    """
    HTMX endpoint: the dialog that turns a listing into a contract draft.

    Looked up by public_id, not by id: a page left open could otherwise open
    a different seller's listing that has since been given the same id.
    """
    listing = public_listings(db).filter(Listing.public_id == public_id).first()
    if not listing:
        raise HTTPException(status_code=404, detail="Listing not found")

    # The game's address search knows names, not whatever code a seller typed.
    known = resolve_location(listing, known_locations(db))
    # Only an exchange says which currency a price is in. A fixed price goes
    # out without one and the contract keeps the game's default currency
    # (owner's decision: the currencies trade at about 1:1).
    is_cx_relative = listing.price_type == PriceType.CX_RELATIVE
    increment_stat(db, Metrics.CONTRACTS_OPENED)

    return templates.TemplateResponse(
        request,
        "partials/contract_modal.html",
        {
            "request": request,
            "listing": listing,
            "unit_price": listing_unit_price(listing, get_cx_prices_bulk(db)),
            "is_cx_relative": is_cx_relative,
            "currency": EXCHANGE_CURRENCIES.get(listing.price_exchange) if is_cx_relative else None,
            "contract_location": known.name if known else None,
            "location_text": listing_location(listing),
            "cx_sync_age": get_cx_sync_age(db),
        },
    )


@router.get("/{listing_id}/edit", response_class=HTMLResponse)
async def edit_listing_form(
    request: Request,
    listing_id: int,
    db: Session = Depends(get_db),
) -> HTMLResponse:
    """Show the edit form for a listing. FIO data loaded via HTMX."""
    user = require_user(request, db)
    listing = db.query(Listing).filter(Listing.id == listing_id).first()

    if not listing:
        raise HTTPException(status_code=404, detail="Listing not found")
    if listing.user_id != user.id:
        raise HTTPException(status_code=403, detail="Not your listing")

    return render_template(
        request,
        "listings/form.html",
        {
            "request": request,
            "title": "Edit Listing",
            "user": user,
            "current_user": user,
            "listing": listing,
        },
    )


@router.post("/{listing_id}/edit")
async def update_listing(
    request: Request,
    listing_id: int,
    material_ticker: str = Form(...),
    quantity: Optional[int] = Form(None),
    price_type: str = Form(...),
    price_value_absolute: Optional[float] = Form(None),
    price_value_cx: Optional[float] = Form(None),
    price_exchange: Optional[str] = Form(None),
    cx_offset_type: Optional[str] = Form("percent"),
    location: Optional[str] = Form(None),
    listing_type: str = Form("standing"),
    notes: Optional[str] = Form(None),
    storage_id: Optional[str] = Form(None),
    storage_name: Optional[str] = Form(None),
    reserve_quantity: Optional[int] = Form(None),
    low_stock_threshold: Optional[int] = Form(10),
    expires_at: Optional[str] = Form(None),
    csrf_token: Optional[str] = Form(None),
    db: Session = Depends(get_db),
) -> RedirectResponse:
    """Update an existing listing."""
    await verify_csrf(request, csrf_token)

    user = get_current_user(request, db)
    if not user:
        raise login_required(request)
    listing = db.query(Listing).filter(Listing.id == listing_id).first()

    if not listing:
        raise HTTPException(status_code=404, detail="Listing not found")
    if listing.user_id != user.id:
        raise HTTPException(status_code=403, detail="Not your listing")

    record = validated_listing_form(
        material_ticker=material_ticker,
        quantity=quantity,
        price_type=price_type,
        price_value_absolute=price_value_absolute,
        price_value_cx=price_value_cx,
        price_exchange=price_exchange,
        cx_offset_type=cx_offset_type,
        location=location,
        listing_type=listing_type,
        notes=notes,
        storage_id=storage_id,
        storage_name=storage_name,
        reserve_quantity=reserve_quantity,
        low_stock_threshold=low_stock_threshold,
        expires_at=expires_at,
    )

    clear_fio_quantity_if_relinked(listing, record.storage_id, record.material_ticker)
    for field, value in record.model_dump().items():
        setattr(listing, field, value)

    db.commit()

    log_audit(
        db,
        AuditAction.LISTING_UPDATED,
        user_id=user.id,
        entity_type="listing",
        entity_id=listing.id,
        details={"material": record.material_ticker},
    )

    return redirect_to(request, "/dashboard")


@router.post("/{listing_id}/delete")
async def delete_listing(
    request: Request,
    listing_id: int,
    csrf_token: Optional[str] = Form(None),
    db: Session = Depends(get_db),
) -> RedirectResponse:
    """Delete a listing."""
    await verify_csrf(request, csrf_token)
    user = require_user(request, db)
    listing = db.query(Listing).filter(Listing.id == listing_id).first()

    if not listing:
        raise HTTPException(status_code=404, detail="Listing not found")
    if listing.user_id != user.id:
        raise HTTPException(status_code=403, detail="Not your listing")

    # Capture details before deletion
    material = listing.material_ticker
    deleted_id = listing.id

    db.delete(listing)
    db.commit()

    log_audit(
        db,
        AuditAction.LISTING_DELETED,
        user_id=user.id,
        entity_type="listing",
        entity_id=deleted_id,
        details={"material": material},
    )

    return redirect_to(request, "/dashboard")
