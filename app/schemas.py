"""Pydantic schemas that validate every listing and bundle before it is saved.

Records from an uploaded JSON import file and the values submitted by the
listing and bundle forms (routers/listings.py, routers/bundles.py) pass
through these same models, so both paths obey one set of rules. SQLite will
happily store a string in an INTEGER column, and the public browse pages then
crash formatting it, so the rules here are deliberately strict: no type
coercion, ranges and lengths matching what the forms can produce, and enum
values checked against the model enums.

Zero stock and blank quantities are valid: the app allows saves and shows
honest state rather than blocking on them.

These models only normalise and validate. Deciding what to do with a valid
record (add, update, skip) is the job of services/json_io.py and the routers.
"""

from datetime import datetime, timezone
from typing import Annotated, Any, Optional, TypeVar

from fastapi import HTTPException
from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    model_validator,
)

from .models import BundleStockMode, ListingType, PriceType
from .services.planet_sync import CX_STATION_DATA
from .utils import clean_str, merge_bundle_item_quantities


# SQLite INTEGER is a signed 64-bit value; a larger Python int raises
# OverflowError on insert instead of failing validation.
MAX_DB_INTEGER = 2**63 - 1

# Valid currencies for bundles (no CX-relative pricing)
VALID_CURRENCIES = ["AIC", "CIS", "NCC", "ICA"]

# Every commodity exchange a CX-relative price can reference. Taken from the
# station table so a new exchange is added in one place, not two.
VALID_EXCHANGES = tuple(sorted(station["natural_id"] for station in CX_STATION_DATA))


def _to_naive_utc(value: object) -> datetime:
    """Parse an ISO 8601 timestamp and return it as naive UTC, as the database stores it.

    A timestamp with an offset is converted to UTC before the offset is dropped,
    so "2026-12-31T10:00:00+10:00" becomes 00:00 UTC rather than 10:00.
    A timestamp without an offset is taken to already be UTC, which is what
    the database holds and what older exports wrote.
    """
    if not isinstance(value, str):
        raise ValueError("must be an ISO 8601 date-time string")
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


def _none_as_zero(value: Optional[int]) -> int:
    return value if value is not None else 0


def _check_exchange(value: Optional[str]) -> Optional[str]:
    if value is not None and value not in VALID_EXCHANGES:
        raise ValueError(f"must be one of {', '.join(VALID_EXCHANGES)}")
    return value


def _check_currency(value: Optional[str]) -> Optional[str]:
    if value is not None and value not in VALID_CURRENCIES:
        raise ValueError(f"must be one of {', '.join(VALID_CURRENCIES)}")
    return value


# Material tickers are stripped and upper-cased like the forms do, and bounded
# by String(10) on listings.material_ticker and bundle_items.material_ticker.
Ticker = Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, min_length=1, max_length=10)]

# Optional text goes through clean_str, the sanitiser the forms use, so "" and
# "None" become NULL exactly as a form save would store them. Lengths come from
# the String(n) column; notes and description are Text columns with no limit.
Location = Optional[Annotated[str, StringConstraints(max_length=50), AfterValidator(clean_str)]]
StorageText = Optional[Annotated[str, StringConstraints(max_length=100), AfterValidator(clean_str)]]
FreeText = Optional[Annotated[str, AfterValidator(clean_str)]]

# Exchange and currency are String(10) codes that the forms upper-case.
Code = Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, max_length=10), AfterValidator(clean_str)]
Exchange = Annotated[Optional[Code], AfterValidator(_check_exchange)]
Currency = Annotated[Optional[Code], AfterValidator(_check_currency)]

# Every quantity-like number input on the forms has min="0".
Count = Annotated[int, Field(ge=0, le=MAX_DB_INTEGER)]
FiniteFloat = Annotated[float, Field(allow_inf_nan=False)]
Timestamp = Annotated[datetime, BeforeValidator(_to_naive_utc)]


class _ImportRecord(BaseModel):
    # strict: "5" is not 5 and true is not 1 (an int is still accepted where a
    # float is expected). Unknown keys are ignored so files from older or newer
    # exports still import the fields this version knows.
    model_config = ConfigDict(strict=True, extra="ignore")


class ListingImport(_ImportRecord):
    material_ticker: Ticker
    quantity: Optional[Count] = None
    # Enums arrive as plain strings from JSON and strict mode would demand an
    # enum instance, so these fields alone accept the enum's value.
    price_type: PriceType = Field(default=PriceType.CONTACT_ME, strict=False)
    # A CX-relative price is an offset and may be negative ("-10" = 10% under
    # CX), so the sign rule depends on price_type and lives in check_price below.
    price_value: Optional[FiniteFloat] = None
    price_exchange: Exchange = None
    price_cx_is_absolute: bool = False
    location: Location = None
    storage_id: StorageText = None
    storage_name: StorageText = None
    # The forms store "no reserve" as 0, never NULL.
    reserve_quantity: Annotated[Optional[Count], AfterValidator(_none_as_zero)] = 0
    low_stock_threshold: Optional[Count] = 10
    listing_type: ListingType = Field(default=ListingType.STANDING, strict=False)
    notes: FreeText = None
    expires_at: Optional[Timestamp] = None

    @model_validator(mode="after")
    def check_price(self) -> "ListingImport":
        if self.price_type == PriceType.ABSOLUTE and self.price_value is not None and self.price_value < 0:
            raise ValueError("price_value: an absolute price must not be negative")
        return self


class BundleItemImport(_ImportRecord):
    material_ticker: Ticker
    # The bundle form's item quantity input has min="1".
    quantity: Annotated[int, Field(ge=1, le=MAX_DB_INTEGER)] = 1


class BundleImport(_ImportRecord):
    # Required and non-empty after stripping, bounded by String(100) on bundles.name.
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    description: FreeText = None
    quantity: Optional[Count] = None
    price: Optional[Annotated[FiniteFloat, Field(ge=0)]] = None
    currency: Currency = None
    location: Location = None
    listing_type: ListingType = Field(default=ListingType.STANDING, strict=False)
    notes: FreeText = None
    expires_at: Optional[Timestamp] = None
    stock_mode: BundleStockMode = Field(default=BundleStockMode.MANUAL, strict=False)
    storage_id: StorageText = None
    storage_name: StorageText = None
    ready_quantity: Optional[Count] = None
    low_stock_threshold: Optional[Count] = None
    # The bundle forms reject a bundle with no items.
    items: Annotated[list[BundleItemImport], Field(min_length=1)]

    @model_validator(mode="after")
    def merge_duplicate_items(self) -> "BundleImport":
        """
        One row per ticker, with the summed quantity (domain rule R6).

        Done here so the bundle forms and the JSON import both store merged
        rows; see merge_bundle_item_quantities for why.
        """
        merged = merge_bundle_item_quantities((item.material_ticker, item.quantity) for item in self.items)
        if any(quantity > MAX_DB_INTEGER for quantity in merged.values()):
            raise ValueError("items: combined quantity of one material is too large")
        self.items = [BundleItemImport(material_ticker=ticker, quantity=quantity) for ticker, quantity in merged.items()]
        return self


RecordT = TypeVar("RecordT", bound=BaseModel)


def describe_validation_error(exc: ValidationError) -> str:
    """Summarise a pydantic error as 'field: reason; field: reason' without echoing input values."""
    parts = []
    for error in exc.errors(include_input=False, include_url=False):
        location = ".".join(str(part) for part in error["loc"])
        message = error["msg"].removeprefix("Value error, ")
        parts.append(f"{location}: {message}" if location else message)
    return "; ".join(parts)


def validate_form(schema: type[RecordT], values: dict[str, Any]) -> RecordT:
    """
    Validate submitted form values with the import schema's rules.

    Bad input is the client's mistake, so it is a 400 naming the offending
    fields, never a 500 from an enum or database error further on.
    """
    try:
        return schema.model_validate(values)
    except ValidationError as exc:
        raise HTTPException(status_code=400, detail=describe_validation_error(exc)) from exc
