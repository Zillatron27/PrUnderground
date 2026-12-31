"""
The public listings API, version 1. Documented in docs/api.md.

Stability: other people's tools depend on this. Within v1 a field may be
added, but none may be removed, renamed or change meaning; that needs a v2.
tests/test_api_v1.py fails when the shape changes.

It is an app of its own, mounted at /api/v1, so that its openapi.json lists
only public endpoints, and so that cross-origin access applies here and
nowhere else. Any website may read it. That is safe because nothing here
reads the session cookie: every caller gets what a logged-out visitor sees.
"""

from datetime import datetime, timezone
from typing import Annotated, Literal, Optional

from fastapi import Depends, FastAPI, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from slowapi.errors import RateLimitExceeded
from sqlalchemy.orm import Session

from ..clock import utc_now
from ..database import get_db
from ..models import Listing, PriceType
from ..rate_limit import limiter
from ..services.cx_sync import get_cx_prices_bulk, get_last_sync_time
from ..services.planet_sync import EXCHANGE_CURRENCIES
from ..services.public_listings import (
    KnownLocation,
    known_locations,
    listing_location,
    public_listings,
    resolve_location,
)
from ..services.telemetry import Metrics, increment_stat
from ..utils import LISTING_STATUS_ORDER, get_stock_status, listing_unit_price

# How long a caller may reuse an answer. Stock and CX prices are refreshed far
# less often than this, so polling faster would show nothing new.
CACHE_SECONDS = 60


class Quantity(BaseModel):
    amount: Optional[int] = Field(description="Units available; null when the seller has not said.")
    source: Literal["fio", "manual"] = Field(
        description="fio: read from the seller's in-game storage. manual: typed in by the seller."
    )
    synced_at: Optional[datetime] = Field(description="When a fio amount was last read (UTC).")


class Price(BaseModel):
    type: Literal["fixed", "cx_relative", "contact"]
    amount: Optional[float] = Field(
        description="Price per unit. For cx_relative, calculated from the exchange's ask price. "
        "Null when there is no price to give."
    )
    currency: Optional[Literal["AIC", "CIS", "ICA", "NCC"]] = Field(
        description="Known only for a cx_relative price with an exchange."
    )
    exchange: Optional[str] = Field(description="Exchange code a cx_relative price is based on, such as NC1.")
    offset: Optional[float] = Field(description="What a cx_relative price adds to the ask price.")
    offset_type: Optional[Literal["percent", "absolute"]]


class Location(BaseModel):
    name: str = Field(description="As shown on the site. May be free text.")
    natural_id: Optional[str] = Field(
        description="Planet or station ID, such as UV-351a or MOR; null when the name matches neither."
    )


class Seller(BaseModel):
    username: str
    company_code: Optional[str]
    company_name: Optional[str]
    managing_director: Optional[str]


class PublicListing(BaseModel):
    id: str = Field(description="Stays with the listing and is never reused.")
    material: str = Field(description="Material ticker, such as RAT.")
    quantity: Quantity
    stock_status: Literal["in_stock", "low", "out", "unknown"]
    price: Price
    location: Optional[Location]
    seller: Seller
    notes: Optional[str]
    created_at: datetime
    updated_at: datetime
    expires_at: Optional[datetime]


class ListingsResponse(BaseModel):
    count: int
    generated_at: datetime
    cx_prices_synced_at: Optional[datetime]
    listings: list[PublicListing]


api = FastAPI(
    title="PrUnderground API",
    version="1",
    description="Read-only access to the public listings on prunderground.app.",
    # The generated docs pages load their scripts from a CDN, which this site
    # avoids. openapi.json is published; docs/api.md is the readable version.
    docs_url=None,
    redoc_url=None,
)
api.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["GET"], allow_headers=["*"])
api.state.limiter = limiter


@api.exception_handler(RateLimitExceeded)
async def rate_limited(request: Request, exc: RateLimitExceeded) -> JSONResponse:
    return JSONResponse({"detail": f"Rate limit exceeded: {exc.detail}"}, status_code=429)


def _utc(value: Optional[datetime]) -> Optional[datetime]:
    """The database holds naive UTC; the API states the zone, to the second."""
    return value.replace(microsecond=0, tzinfo=timezone.utc) if value else None


def _price(listing: Listing, cx_prices: dict[tuple[str, str], float]) -> Price:
    amount = listing_unit_price(listing, cx_prices)
    if listing.price_type == PriceType.CX_RELATIVE:
        return Price(
            type="cx_relative",
            amount=amount,
            currency=EXCHANGE_CURRENCIES.get(listing.price_exchange),
            exchange=listing.price_exchange,
            offset=listing.price_value,
            offset_type="absolute" if listing.price_cx_is_absolute else "percent",
        )
    # The site shows a fixed price that is blank or zero as "Contact me".
    return Price(
        type="fixed" if amount is not None else "contact",
        amount=amount,
        currency=None,
        exchange=None,
        offset=None,
        offset_type=None,
    )


def _public_listing(
    listing: Listing, cx_prices: dict[tuple[str, str], float], known: dict[str, KnownLocation]
) -> PublicListing:
    is_linked = listing.storage_id is not None
    location = listing_location(listing)
    resolved = resolve_location(listing, known)
    seller = listing.user
    return PublicListing(
        id=listing.public_id,
        material=listing.material_ticker,
        quantity=Quantity(
            amount=listing.effective_quantity,
            source="fio" if is_linked else "manual",
            synced_at=_utc(listing.stock_synced_at) if is_linked else None,
        ),
        stock_status=get_stock_status(listing) or "unknown",
        price=_price(listing, cx_prices),
        location=Location(name=location, natural_id=resolved.natural_id if resolved else None) if location else None,
        seller=Seller(
            username=seller.fio_username,
            company_code=seller.company_code,
            company_name=seller.company_name,
            managing_director=seller.managing_director,
        ),
        notes=listing.notes,
        created_at=_utc(listing.created_at),
        updated_at=_utc(listing.updated_at),
        expires_at=_utc(listing.expires_at),
    )


@api.get("/listings")
@limiter.limit("60/minute")
def get_listings(
    request: Request,
    response: Response,
    material: Annotated[Optional[str], Query(description="Ticker, or several separated by commas.")] = None,
    location: Annotated[Optional[str], Query(description="Part of a location name.")] = None,
    db: Session = Depends(get_db),
) -> ListingsResponse:
    """Every active listing, in stock first, then most recently updated."""
    listings = (
        public_listings(db, material, location)
        .order_by(LISTING_STATUS_ORDER.asc(), Listing.updated_at.desc())
        .all()
    )
    cx_prices = get_cx_prices_bulk(db)
    known = known_locations(db)
    result = ListingsResponse(
        count=len(listings),
        generated_at=_utc(utc_now()),
        cx_prices_synced_at=_utc(get_last_sync_time(db)),
        listings=[_public_listing(listing, cx_prices, known) for listing in listings],
    )
    increment_stat(db, Metrics.API_REQUESTS)
    response.headers["Cache-Control"] = f"public, max-age={CACHE_SECONDS}"
    return result
