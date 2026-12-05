"""Shared utility functions."""

from datetime import datetime
from typing import Optional

from sqlalchemy import case, func

from .models import Bundle, BundleStockMode, Listing, PriceType


def clean_str(val: Optional[str]) -> Optional[str]:
    """Sanitize optional string fields - empty strings and 'None' become None."""
    if not val or val.strip() == "" or val.strip().lower() == "none":
        return None
    return val.strip()


def format_price(listing, cx_prices: dict = None) -> str:
    """
    Format a listing's price for display.

    Args:
        listing: The listing object
        cx_prices: Optional dict mapping (ticker, exchange_code) to CX ask price.
                   If provided and listing is CX-relative, shows calculated price.

    Returns:
        Formatted price string
    """
    if listing.price_type == PriceType.ABSOLUTE:
        return f"{listing.price_value:,.0f}/u" if listing.price_value else "Contact me"
    elif listing.price_type == PriceType.CX_RELATIVE:
        if listing.price_value is None:
            return "CX price"
        sign = "+" if listing.price_value >= 0 else ""
        exchange = f".{listing.price_exchange}" if listing.price_exchange else ""
        if getattr(listing, 'price_cx_is_absolute', False):
            base_str = f"CX{exchange}{sign}{listing.price_value:,.0f}"
        else:
            base_str = f"CX{exchange}{sign}{listing.price_value:.0f}%"

        # If we have CX prices, calculate and append the actual price
        if cx_prices and listing.price_exchange and listing.material_ticker:
            cx_key = (listing.material_ticker, listing.price_exchange)
            cx_ask = cx_prices.get(cx_key)
            if cx_ask:
                calculated = calculate_cx_actual_price(
                    cx_ask, listing.price_value, listing.price_cx_is_absolute
                )
                return f"{base_str} ({calculated:,.0f}/u)"

        return base_str
    else:
        return "Contact me"


def calculate_cx_actual_price(cx_ask: float, offset: float, is_absolute: bool) -> float:
    """
    Calculate the actual price from CX ask + offset.

    Args:
        cx_ask: The CX ask price
        offset: The offset value (percentage or absolute)
        is_absolute: True for absolute offset, False for percentage

    Returns:
        The calculated price
    """
    if is_absolute:
        return cx_ask + offset
    else:
        return cx_ask * (1 + offset / 100)


# Stock status values shared by listings and bundles. None (no status) is not
# one of them: it means the quantity is unknown and nothing is shown.
STOCK_OUT = "out"
STOCK_LOW = "low"
STOCK_IN = "in_stock"

# A listing with no threshold of its own uses this one.
DEFAULT_LISTING_LOW_STOCK_THRESHOLD = 10


def get_stock_status(listing: Listing) -> Optional[str]:
    """
    Stock status of a listing (domain rule R1).

    Judged on the listing's effective quantity (FIO-derived when linked to a
    storage, typed-in otherwise; see Listing.effective_quantity):
    - OUT when it is 0
    - LOW when it is above 0 and at or below the listing's low-stock threshold
      (default 10)
    - IN STOCK when it is above the threshold
    - no status (None) when it is unknown: no badge, no dot, neutral quantity.

    LISTING_STATUS_ORDER below is the SQL mirror of this function, used for
    sorting. Change both together.
    """
    quantity = listing.effective_quantity
    if quantity is None:
        return None
    if quantity == 0:
        return STOCK_OUT
    threshold = (
        listing.low_stock_threshold
        if listing.low_stock_threshold is not None
        else DEFAULT_LISTING_LOW_STOCK_THRESHOLD
    )
    if quantity <= threshold:
        return STOCK_LOW
    return STOCK_IN


# SQL mirror of get_stock_status, as a sort key. Ascending order puts the
# listings a buyer can act on first: in stock, then low, then those with no
# status (quantity unknown, so possibly available), then out of stock last.
LISTING_STATUS_ORDER = case(
    (Listing.effective_quantity.is_(None), 2),
    (Listing.effective_quantity == 0, 3),
    (
        Listing.effective_quantity
        <= func.coalesce(Listing.low_stock_threshold, DEFAULT_LISTING_LOW_STOCK_THRESHOLD),
        1,
    ),
    else_=0,
)


def get_bundle_stock_status(bundle: Bundle) -> Optional[str]:
    """
    Stock status of a bundle.

    Only MANUAL (typed-in quantity) and FIO_SYNC (available_quantity, complete
    sets in the linked storage) bundles have a stock status. UNLIMITED and
    MADE_TO_ORDER bundles have none; templates show their own badges.

    Where bundles overlap with listings (rule R1) they agree: 0 is OUT and an
    unknown quantity (None) has no status. Unlike listings, a bundle with no
    low-stock threshold set gets no LOW check, so any quantity above 0 is
    IN STOCK.
    """
    if bundle.stock_mode == BundleStockMode.MANUAL:
        quantity = bundle.quantity
    elif bundle.stock_mode == BundleStockMode.FIO_SYNC:
        quantity = bundle.available_quantity
    else:
        return None

    if quantity is None:
        return None
    if quantity == 0:
        return STOCK_OUT
    if bundle.low_stock_threshold is not None and quantity <= bundle.low_stock_threshold:
        return STOCK_LOW
    return STOCK_IN


def is_sync_stale(item: Listing | Bundle, hours: int = 24) -> bool:
    """
    True if a FIO-linked listing or bundle shows a FIO figure older than `hours`.

    Judged on the item's own stock_synced_at (rule R4), not on the owner's
    fio_last_synced: a sync can succeed while this item's storage was missing
    from FIO's answer, leaving its figure as old as it was. An item that is
    not linked to a FIO storage shows no FIO figure and is never stale; a
    linked one that was never refreshed is.
    """
    if item.storage_id is None:
        return False
    if item.stock_synced_at is None:
        return True
    age = datetime.utcnow() - item.stock_synced_at
    return age.total_seconds() > (hours * 3600)
