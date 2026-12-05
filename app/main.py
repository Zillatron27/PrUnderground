import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dotenv import load_dotenv

load_dotenv()

from fastapi import FastAPI, Request, Depends, Form
from fastapi.staticfiles import StaticFiles
from starlette.middleware.base import RequestResponseEndpoint
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from slowapi.errors import RateLimitExceeded

from .database import engine, Base, get_db
from .models import Listing, Bundle
from .routers import auth, listings, profile, data, bundles, admin
from .routers.auth import get_current_user, require_user
from .fio_cache import fio_cache
from .csrf import verify_csrf
from .rate_limit import limiter
from .utils import format_price
# Importing app.audit also registers its AuditLog model on Base, which the
# create_all below needs in order to create the audit_log table.
from .audit import log_audit, AuditAction
from .template_utils import templates, render_template
from .services.fio_sync import sync_user_fio_data, get_sync_staleness
from .services.fio_lookup import load_production_suggestions
from .services.material_sync import sync_materials, is_material_sync_needed, get_material_category_map
from .services.planet_sync import sync_planets, is_planet_sync_needed
from .services.cx_sync import get_cx_prices_bulk, get_sync_age_string as get_cx_sync_age
from .services.telemetry import increment_stat, Metrics
from .scheduler import start_scheduler, stop_scheduler
from .clock import utc_now

# App version - single source of truth
__version__ = "1.1.3"

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)

# Create database tables
Base.metadata.create_all(bind=engine)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # Startup: sync materials and planets if needed
    from .database import SessionLocal
    db = SessionLocal()
    try:
        if is_material_sync_needed(db):
            logger.info("Materials table empty or stale, syncing from FIO...")
            inserted, updated = await sync_materials(db, force=True)
            logger.info(f"Material sync complete: {inserted} new, {updated} updated")

        if is_planet_sync_needed(db):
            logger.info("Planets table empty or stale, syncing from FIO...")
            inserted, updated = await sync_planets(db, force=True)
            logger.info(f"Planet sync complete: {inserted} new, {updated} updated")
    except Exception as e:
        logger.error(f"Startup sync failed: {e}")
    finally:
        db.close()

    # Start background scheduler for CX price sync
    start_scheduler()

    yield

    # Shutdown: stop scheduler
    stop_scheduler()


app = FastAPI(
    title="PrUnderground",
    description="Community trade coordination for Prosperous Universe",
    version=__version__,
    lifespan=lifespan,
    # The generated docs list every internal route, including admin ones.
    # Nothing here is a public API yet, so they are not published.
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)

# Trust proxy headers from Cloudflare tunnel for correct HTTPS redirects
app.add_middleware(ProxyHeadersMiddleware, trusted_hosts=["*"])

# Make the version available to all templates (the helpers are registered in template_utils)
templates.env.globals["app_version"] = __version__

# Attach rate limiter to app
app.state.limiter = limiter




# Custom rate limit exceeded handler
@app.exception_handler(RateLimitExceeded)
async def rate_limit_handler(request: Request, exc: RateLimitExceeded) -> PlainTextResponse:
    return PlainTextResponse(
        content=f"Rate limit exceeded. Please try again later. Limit: {exc.detail}",
        status_code=429,
    )


# Middleware to allow embedding in APEX (Refined PrUn's XIT WEB command)
@app.middleware("http")
async def frame_headers(request: Request, call_next: RequestResponseEndpoint) -> Response:
    response: Response = await call_next(request)
    response.headers["Content-Security-Policy"] = (
        "frame-ancestors 'self' https://apex.prosperousuniverse.com "
        "https://www.prosperousuniverse.com"
    )
    return response

# Mount static files
app.mount("/static", StaticFiles(directory="app/static"), name="static")

# Include routers
app.include_router(auth.router, prefix="/auth", tags=["auth"])
app.include_router(listings.router, prefix="/listings", tags=["listings"])
app.include_router(bundles.router, prefix="/bundles", tags=["bundles"])
app.include_router(profile.router, prefix="/u", tags=["profile"])
app.include_router(admin.router, prefix="/admin", tags=["admin"])
app.include_router(data.router)


@app.get("/")
async def home(request: Request, db: Session = Depends(get_db)) -> HTMLResponse:
    """Home page."""
    current_user = get_current_user(request, db)
    return render_template(
        request,
        "home.html",
        {"request": request, "title": "PrUnderground", "current_user": current_user},
    )


@app.get("/about")
async def about(request: Request, db: Session = Depends(get_db)) -> HTMLResponse:
    """About page."""
    current_user = get_current_user(request, db)
    return render_template(
        request,
        "about.html",
        {"request": request, "title": "About", "current_user": current_user},
    )


@app.get("/dashboard")
async def dashboard(request: Request, db: Session = Depends(get_db)) -> HTMLResponse:
    """User dashboard - reads from DB, FIO sync triggered via HTMX."""
    user = require_user(request, db)

    # Get user's listings from DB (fast)
    user_listings = (
        db.query(Listing)
        .filter(Listing.user_id == user.id)
        .order_by(Listing.updated_at.desc())
        .all()
    )

    # Get user's bundles from DB
    user_bundles = (
        db.query(Bundle)
        .filter(Bundle.user_id == user.id)
        .order_by(Bundle.updated_at.desc())
        .all()
    )

    # Get CX prices for calculated price display
    cx_prices = get_cx_prices_bulk(db)
    cx_sync_age = get_cx_sync_age(db)

    # Get material category mapping for colored tickers
    material_categories = get_material_category_map(db)

    return render_template(
        request,
        "dashboard.html",
        {
            "request": request,
            "title": "Dashboard",
            "current_user": user,
            "listings": user_listings,
            "bundles": user_bundles,
            "format_price": format_price,
            "now": utc_now(),
            "cx_prices": cx_prices,
            "cx_sync_age": cx_sync_age,
            "material_categories": material_categories,
        },
    )


@app.get("/api/dashboard/suggestions", response_class=HTMLResponse)
async def dashboard_suggestions(request: Request, db: Session = Depends(get_db)) -> HTMLResponse:
    """HTMX endpoint: Fetch production suggestions (cached)."""
    user = require_user(request, db)
    lookup = await load_production_suggestions(user)
    material_categories = get_material_category_map(db)

    return templates.TemplateResponse(
        request,
        "partials/dashboard_suggestions.html",
        {
            "request": request,
            "suggestions": lookup.data or [],
            "stale_since": lookup.stale_since,
            "material_categories": material_categories,
        },
    )


@app.get("/api/dashboard/inventory", response_class=HTMLResponse)
async def dashboard_inventory(request: Request, db: Session = Depends(get_db)) -> HTMLResponse:
    """HTMX endpoint: Sync FIO data and return inventory table."""
    user = require_user(request, db)

    # Sync FIO data (updates available_quantity in DB)
    await sync_user_fio_data(user, db)

    # Re-fetch listings with updated data
    user_listings = (
        db.query(Listing)
        .filter(Listing.user_id == user.id)
        .order_by(Listing.updated_at.desc())
        .all()
    )

    # Build listing_inventory dict for template (actual/reserve/available breakdown).
    # Only FIO-linked listings have one; the rest show their typed-in quantity.
    listing_inventory = {}
    for listing in user_listings:
        if listing.storage_id is not None and listing.available_quantity is not None:
            reserve = listing.reserve_quantity or 0
            # Only available (FIO stock minus reserve, floored at 0) is stored.
            # Above 0 that gives back the FIO stock exactly; at 0 the stock was
            # somewhere between 0 and the reserve, so no number is shown.
            if listing.available_quantity > 0 or reserve == 0:
                actual = listing.available_quantity + reserve
            else:
                actual = None
            listing_inventory[listing.id] = {
                "actual": actual,
                "reserve": reserve,
                "available": listing.available_quantity,
            }

    cx_prices = get_cx_prices_bulk(db)
    material_categories = get_material_category_map(db)

    return render_template(
        request,
        "partials/dashboard_inventory.html",
        {
            "request": request,
            "listings": user_listings,
            "listing_inventory": listing_inventory,
            "format_price": format_price,
            "now": utc_now(),
            "cx_prices": cx_prices,
            "material_categories": material_categories,
        },
    )


@app.get("/api/dashboard/status", response_class=HTMLResponse)
async def dashboard_status(request: Request, db: Session = Depends(get_db)) -> str:
    """HTMX endpoint: Get current FIO sync status."""
    user = require_user(request, db)
    staleness = get_sync_staleness(user)
    cx_sync_age = get_cx_sync_age(db)

    parts = []
    if user.fio_last_synced:
        parts.append(f'<span class="fio-refresh-status">FIO data: {staleness}</span>')
    else:
        parts.append('<span class="fio-refresh-status">FIO data not synced</span>')

    if cx_sync_age:
        parts.append(f'<span class="fio-refresh-status">CX prices: {cx_sync_age}</span>')

    return " · ".join(parts)


@app.post("/api/fio/refresh", response_class=HTMLResponse)
@limiter.limit("5/minute")
async def refresh_fio_data(
    request: Request,
    csrf_token: str = Form(None),
    db: Session = Depends(get_db),
) -> str:
    """Force refresh FIO data from API."""
    await verify_csrf(request, csrf_token)
    user = require_user(request, db)

    # Expire the cached FIO data so suggestions and dropdowns refetch, but
    # keep it as the fallback for when FIO cannot be reached. Done before
    # the sync, which stores fresh storage data in the same cache.
    fio_cache.expire_user(user.fio_username)

    # Sync FIO data (forced refresh)
    success = await sync_user_fio_data(user, db, force=True)

    # Audit log and telemetry
    log_audit(db, AuditAction.FIO_REFRESH, user_id=user.id)
    increment_stat(db, Metrics.FIO_SYNCS)

    if success:
        return '<span class="fio-refresh-status">FIO data updated: just now</span>'
    else:
        return '<span class="fio-refresh-status">Sync failed - check API key</span>'


@app.get("/health")
async def health() -> JSONResponse:
    """
    Health check for the Docker healthcheck, which reads only the status code.

    Healthy (200) means the database answers a trivial query; 503 means it
    does not. FIO is deliberately not checked: the site keeps working, with
    stale data, while FIO is down, so that is no reason to restart it.
    """
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except SQLAlchemyError as e:
        logger.error(f"Health check: the database did not answer: {e}")
        return JSONResponse(
            {"status": "unhealthy", "database": "unreachable", "version": __version__},
            status_code=503,
        )
    return JSONResponse({"status": "ok", "database": "ok", "version": __version__})
