"""Shared utility functions."""

from typing import Iterable, Optional

from sqlalchemy import and_, case, func

from .models import Bundle, BundleStockMode, Exchange, Listing, PriceType
from .clock import utc_now


def clean_str(val: Optional[str]) -> Optional[str]:
    """Sanitize optional string fields - empty strings and 'None' become None."""
    if not val or val.strip() == "" or val.strip().lower() == "none":
        return None
    return val.strip()


def format_amount(value: float, signed: bool = False) -> str:
    """
    A price as people read it: thousands separators, and up to two decimals
    only when it has them (150, 1,234.5, 149.99). Two decimals is the most a
    contract in the game accepts, so nothing a contract would carry is hidden.
    """
    text = f"{value:{'+' if signed else ''},.2f}"
    return text.rstrip("0").rstrip(".")


def listing_unit_price(listing: Listing, cx_prices: Optional[dict] = None) -> Optional[float]:
    """
    The per-unit price a buyer pays, to two decimals, or None when there is
    no such number: contact me, a CX-relative price with no exchange or no
    cached CX ask, or a result that is not above zero.

    The one source of this figure for the pages, the contract dialog and the
    public API, so they can never disagree.

    Args:
        cx_prices: dict mapping (ticker, exchange_code) to the CX ask price.
    """
    price = None
    if listing.price_type == PriceType.ABSOLUTE:
        price = listing.price_value
    elif listing.price_type == PriceType.CX_RELATIVE and listing.price_value is not None:
        cx_ask = (cx_prices or {}).get((listing.material_ticker, listing.price_exchange))
        if cx_ask:
            price = calculate_cx_actual_price(cx_ask, listing.price_value, listing.price_cx_is_absolute)
    if price is None:
        return None
    price = round(price, 2)
    return price if price > 0 else None


def format_price(listing: Listing) -> str:
    """
    A listing's price as the seller set it. The price calculated from a
    CX-relative one is listing_unit_price, which the templates show beside it.
    """
    if listing.price_type == PriceType.ABSOLUTE:
        return f"{format_amount(listing.price_value)}/u" if listing.price_value else "Contact me"
    if listing.price_type == PriceType.CX_RELATIVE:
        if listing.price_value is None:
            return "CX price"
        exchange = f".{listing.price_exchange}" if listing.price_exchange else ""
        percent = "" if listing.price_cx_is_absolute else "%"
        return f"CX{exchange}{format_amount(listing.price_value, signed=True)}{percent}"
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


# SQL mirror of the per-unit price a buyer sees, for sorting listings by price.
# An absolute price is itself; a CX-relative one is calculate_cx_actual_price
# above applied to the cached CX ask, and unknown (NULL) when there is no ask,
# because its stored offset is not a price. The query must outer-join
# Exchange on the listing's ticker and price_exchange.
LISTING_PRICE_SQL = case(
    (
        Listing.price_type == PriceType.CX_RELATIVE,
        case(
            (Listing.price_cx_is_absolute.is_(True), Exchange.price_ask + Listing.price_value),
            else_=Exchange.price_ask * (1 + Listing.price_value / 100.0),
        ),
    ),
    else_=Listing.price_value,
)

LISTING_PRICE_EXCHANGE_JOIN = and_(
    Exchange.material_ticker == Listing.material_ticker,
    Exchange.exchange_code == Listing.price_exchange,
)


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


def merge_bundle_item_quantities(items: Iterable[tuple[str, int]]) -> dict[str, int]:
    """
    Total required quantity per ticker, in first-seen order (domain rule R6).

    A bundle needs every row of a ticker from the same stock, so rows RAT x10
    and RAT x5 mean 15 RAT per set, not two independent checks against the
    same 10 RAT in storage.
    """
    merged: dict[str, int] = {}
    for ticker, quantity in items:
        merged[ticker] = merged.get(ticker, 0) + quantity
    return merged


def complete_bundle_sets(inventory: dict[str, int], required: dict[str, int]) -> int:
    """How many complete bundles the inventory makes: the fewest sets any one item allows."""
    if not required:
        return 0
    return min(
        inventory.get(ticker, 0) // quantity if quantity > 0 else 0
        for ticker, quantity in required.items()
    )


def clear_fio_quantity_if_relinked(
    item: Listing | Bundle,
    new_storage_id: Optional[str],
    new_material_ticker: Optional[str] = None,
) -> None:
    """
    Forget an item's FIO figure when it stops describing the item (domain rule R2).

    Call before saving a new storage link (and, for a listing, a new material).
    If the storage changes or is cleared, or the listing's material changes,
    available_quantity was counted for something the item no longer tracks,
    so it and its stock_synced_at are cleared in the same save. A frozen FIO
    figure can then never be shown for something no longer synced; the next
    sync fills in the real one.
    """
    storage_changed = item.storage_id != new_storage_id
    material_changed = new_material_ticker is not None and item.material_ticker != new_material_ticker
    if storage_changed or material_changed:
        item.available_quantity = None
        item.stock_synced_at = None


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
    age = utc_now() - item.stock_synced_at
    return age.total_seconds() > (hours * 3600)
