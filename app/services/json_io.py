"""
JSON Import/Export module for PrUnderground.

Supports multiple data types with versioned schemas:
- prunderground-listings: User's listings only
- prunderground-backup: Full backup (profile + listings)

Future types can be added (e.g., rprun-action-package for RPrUn integration).
"""

from datetime import datetime
from enum import Enum
from typing import Optional, TypeVar

from pydantic import BaseModel, ValidationError
from sqlalchemy.orm import Session

from ..models import User, Listing, Bundle, BundleItem
from ..schemas import BundleImport, ListingImport
from ..utils import clear_fio_quantity_if_relinked


# Current schema version - increment when making breaking changes
SCHEMA_VERSION = "1.0"

# Longest ticker/name echoed back in an import error report.
MAX_LABEL_LENGTH = 100

RecordT = TypeVar("RecordT", bound=BaseModel)


class ImportMode(Enum):
    REPLACE = "replace"  # Delete all existing, import new
    MERGE_ADD = "merge_add"  # Only add listings for materials not already listed
    MERGE_UPDATE = "merge_update"  # Update existing + add new


class ImportResult:
    """Result of an import operation.

    skipped counts every record that was not written, including invalid ones,
    so added + updated + skipped always accounts for the whole file. invalid
    is the subset of skipped that failed validation, and errors says which
    record each one was and why.
    """

    def __init__(self) -> None:
        self.success = True
        self.error: Optional[str] = None
        self.added = 0
        self.updated = 0
        self.skipped = 0
        self.deleted = 0
        self.invalid = 0
        self.errors: list[dict] = []

    def fail(self, error: str) -> "ImportResult":
        self.success = False
        self.error = error
        return self

    def reject(self, section: str, index: int, label: Optional[str], message: str) -> None:
        self.skipped += 1
        self.invalid += 1
        self.errors.append({"section": section, "index": index, "label": label, "message": message})

    def to_dict(self) -> dict:
        return {
            "success": self.success,
            "error": self.error,
            "added": self.added,
            "updated": self.updated,
            "skipped": self.skipped,
            "deleted": self.deleted,
            "invalid": self.invalid,
            "errors": self.errors,
        }


# --- Export Functions ---


def export_listings(user: User) -> dict:
    """Export user's listings to JSON format."""
    listings_data = []
    for listing in user.listings:
        listings_data.append(_listing_to_dict(listing))

    return {
        "type": "prunderground-listings",
        "version": SCHEMA_VERSION,
        "exported_at": datetime.utcnow().isoformat() + "Z",
        "user": {
            "fio_username": user.fio_username,
            "company_code": user.company_code,
        },
        "listings": listings_data,
    }


def export_bundles(user: User) -> dict:
    """Export user's bundles to JSON format."""
    bundles_data = []
    for bundle in user.bundles:
        bundles_data.append(_bundle_to_dict(bundle))

    return {
        "type": "prunderground-bundles",
        "version": SCHEMA_VERSION,
        "exported_at": datetime.utcnow().isoformat() + "Z",
        "user": {
            "fio_username": user.fio_username,
            "company_code": user.company_code,
        },
        "bundles": bundles_data,
    }


def export_backup(user: User) -> dict:
    """Export full user backup (profile + listings + bundles) to JSON format."""
    listings_data = []
    for listing in user.listings:
        listings_data.append(_listing_to_dict(listing))

    bundles_data = []
    for bundle in user.bundles:
        bundles_data.append(_bundle_to_dict(bundle))

    return {
        "type": "prunderground-backup",
        "version": SCHEMA_VERSION,
        "exported_at": datetime.utcnow().isoformat() + "Z",
        "user": {
            "fio_username": user.fio_username,
            "company_code": user.company_code,
            "company_name": user.company_name,
            "discord_id": user.discord_id,
        },
        "listings": listings_data,
        "bundles": bundles_data,
    }


def _listing_to_dict(listing: Listing) -> dict:
    """Convert a Listing model to a JSON-serializable dict."""
    return {
        "material_ticker": listing.material_ticker,
        "quantity": listing.quantity,
        "price_type": listing.price_type.value,
        "price_value": listing.price_value,
        "price_exchange": listing.price_exchange,
        "price_cx_is_absolute": listing.price_cx_is_absolute or False,
        "location": listing.location,
        "storage_id": listing.storage_id,
        "storage_name": listing.storage_name,
        "reserve_quantity": listing.reserve_quantity,
        "low_stock_threshold": listing.low_stock_threshold,
        "listing_type": listing.listing_type.value,
        "notes": listing.notes,
        "expires_at": listing.expires_at.isoformat() + "Z" if listing.expires_at else None,
    }


def _bundle_to_dict(bundle: Bundle) -> dict:
    """Convert a Bundle model to a JSON-serializable dict."""
    items = []
    for item in bundle.items:
        items.append({
            "material_ticker": item.material_ticker,
            "quantity": item.quantity,
        })

    return {
        "name": bundle.name,
        "description": bundle.description,
        "quantity": bundle.quantity,
        "price": bundle.price,
        "currency": bundle.currency,
        "location": bundle.location,
        "listing_type": bundle.listing_type.value,
        "notes": bundle.notes,
        "expires_at": bundle.expires_at.isoformat() + "Z" if bundle.expires_at else None,
        "items": items,
        "stock_mode": bundle.stock_mode.value if bundle.stock_mode else "manual",
        "storage_id": bundle.storage_id,
        "storage_name": bundle.storage_name,
        "ready_quantity": bundle.ready_quantity,
        "low_stock_threshold": bundle.low_stock_threshold,
    }


# --- Import Functions ---


# A section of the file that has been checked: the records that passed
# validation, keyed by their position in the file's array.
ValidListings = list[tuple[int, ListingImport]]
ValidBundles = list[tuple[int, BundleImport]]


def import_json(data: dict, user: User, db: Session, mode: ImportMode) -> ImportResult:
    """
    Import JSON data for the given user.

    Works in two phases: every record in the file is validated first, and only
    then is the database touched. Invalid records are skipped and reported in
    the result; they never abort the valid ones.
    """
    result = ImportResult()

    if not isinstance(data, dict):
        return result.fail("Invalid JSON: expected an object")

    data_type = data.get("type")
    if not data_type:
        return result.fail("Missing 'type' field in JSON")

    version = data.get("version", "1.0")
    if not _is_version_compatible(version):
        return result.fail(f"Incompatible schema version: {version}")

    # A section left as None is absent from the file and is not touched.
    # The single-type files must carry their section; a backup may omit one,
    # and an omitted section is left alone rather than wiped by REPLACE.
    match data_type:
        case "prunderground-listings":
            raw_listings, raw_bundles = data.get("listings"), None
            if raw_listings is None:
                return result.fail("Missing or invalid 'listings' array")
        case "prunderground-bundles":
            raw_listings, raw_bundles = None, data.get("bundles")
            if raw_bundles is None:
                return result.fail("Missing or invalid 'bundles' array")
        case "prunderground-backup":
            # The backup's "user" block (company_name, discord_id) is
            # deliberately not imported: company_name only ever comes from
            # FIO, and discord_id is a unique column another account may hold.
            raw_listings, raw_bundles = data.get("listings"), data.get("bundles")
        case _:
            return result.fail(f"Unknown import type: {data_type}")

    if raw_listings is not None and not isinstance(raw_listings, list):
        return result.fail("Missing or invalid 'listings' array")
    if raw_bundles is not None and not isinstance(raw_bundles, list):
        return result.fail("Missing or invalid 'bundles' array")

    # Phase 1: validate everything. Nothing below this block may run until
    # the whole file has been checked, because REPLACE deletes existing rows
    # and must know whether there is anything valid to replace them with.
    listings = _validate_section(raw_listings or [], ListingImport, "listings", "material_ticker", result)
    bundles = _validate_section(raw_bundles or [], BundleImport, "bundles", "name", result)

    record_count = len(raw_listings or []) + len(raw_bundles or [])
    if record_count > 0 and not listings and not bundles:
        return result.fail(
            f"No valid records in file ({result.invalid} invalid); nothing was changed. "
            f"First problem: {_describe_error(result.errors[0])}"
        )

    # REPLACE is all-or-nothing. It deletes the user's existing rows, so a file
    # with any invalid record is refused outright: replacing a full set of
    # listings with the valid part of a damaged file would silently lose the rest.
    if mode == ImportMode.REPLACE and result.invalid:
        return result.fail(
            f"{result.invalid} invalid record(s) in file; Replace was not applied and nothing was changed. "
            f"First problem: {_describe_error(result.errors[0])}"
        )

    # Phase 2: apply.
    if raw_listings is not None:
        _apply_listings(listings, user, db, mode, result)
    if raw_bundles is not None:
        _apply_bundles(bundles, user, db, mode, result)

    db.commit()
    return result


def _validate_section(
    raw_records: list,
    schema: type[RecordT],
    section: str,
    label_field: str,
    result: ImportResult,
) -> list[tuple[int, RecordT]]:
    """Validate each record of one array; invalid ones are recorded on the result and dropped."""
    valid: list[tuple[int, RecordT]] = []
    for index, raw in enumerate(raw_records):
        label = _record_label(raw, label_field)
        if not isinstance(raw, dict):
            result.reject(section, index, label, "record is not a JSON object")
            continue
        try:
            valid.append((index, schema.model_validate(raw)))
        except ValidationError as exc:
            result.reject(section, index, label, _format_validation_error(exc))
    return valid


def _apply_listings(
    records: ValidListings,
    user: User,
    db: Session,
    mode: ImportMode,
    result: ImportResult,
) -> None:
    """Write validated listings for the user according to the import mode."""
    existing_by_ticker: dict[str, Listing] = {}
    if mode == ImportMode.REPLACE:
        result.deleted += len(user.listings)
        for listing in list(user.listings):
            db.delete(listing)
        db.flush()
    else:
        existing_by_ticker = {l.material_ticker: l for l in user.listings}

    for _, record in records:
        existing = existing_by_ticker.get(record.material_ticker)
        if existing is not None and mode == ImportMode.MERGE_ADD:
            result.skipped += 1
        elif existing is not None and mode == ImportMode.MERGE_UPDATE:
            # Only fields present in the file are changed, so a partial
            # record does not reset the listing's other settings to defaults.
            updates = record.model_dump(include=record.model_fields_set, exclude={"material_ticker"})
            if "storage_id" in updates:
                clear_fio_quantity_if_relinked(existing, updates["storage_id"])
            for field, value in updates.items():
                setattr(existing, field, value)
            existing.updated_at = datetime.utcnow()
            result.updated += 1
        else:
            db.add(Listing(user_id=user.id, **record.model_dump()))
            result.added += 1


def _apply_bundles(
    records: ValidBundles,
    user: User,
    db: Session,
    mode: ImportMode,
    result: ImportResult,
) -> None:
    """Write validated bundles for the user according to the import mode."""
    existing_by_name: dict[str, Bundle] = {}
    if mode == ImportMode.REPLACE:
        result.deleted += len(user.bundles)
        for bundle in list(user.bundles):
            db.delete(bundle)
        db.flush()
    else:
        existing_by_name = {b.name: b for b in user.bundles}

    for _, record in records:
        existing = existing_by_name.get(record.name)
        items = [BundleItem(**item.model_dump()) for item in record.items]
        if existing is not None and mode == ImportMode.MERGE_ADD:
            result.skipped += 1
        elif existing is not None and mode == ImportMode.MERGE_UPDATE:
            updates = record.model_dump(include=record.model_fields_set, exclude={"name", "items"})
            if "storage_id" in updates:
                clear_fio_quantity_if_relinked(existing, updates["storage_id"])
            for field, value in updates.items():
                setattr(existing, field, value)
            # Assigning the collection lets delete-orphan remove the old items.
            existing.items = items
            existing.updated_at = datetime.utcnow()
            result.updated += 1
        else:
            bundle = Bundle(user_id=user.id, **record.model_dump(exclude={"items"}))
            bundle.items = items
            db.add(bundle)
            result.added += 1


def _record_label(raw: object, label_field: str) -> Optional[str]:
    """The record's ticker or name for error messages, if it is a readable string."""
    if isinstance(raw, dict):
        value = raw.get(label_field)
        if isinstance(value, str):
            # Bounded so a hostile file cannot echo a huge string back.
            return value[:MAX_LABEL_LENGTH]
    return None


def _format_validation_error(exc: ValidationError) -> str:
    """Summarise a pydantic error as 'field: reason; field: reason' without echoing input values."""
    parts = []
    for error in exc.errors(include_input=False, include_url=False):
        location = ".".join(str(part) for part in error["loc"])
        message = error["msg"].removeprefix("Value error, ")
        parts.append(f"{location}: {message}" if location else message)
    return "; ".join(parts)


def _describe_error(error: dict) -> str:
    label = f" ({error['label']})" if error["label"] else ""
    return f"{error['section']}[{error['index']}]{label}: {error['message']}"


def _is_version_compatible(version: object) -> bool:
    """Check if a schema version is compatible with current version."""
    # For now, we only support 1.x versions
    if not isinstance(version, str):
        return False
    try:
        major = int(version.split(".")[0])
        return major == 1
    except (ValueError, IndexError):
        return False


# --- Utility Functions ---


def get_export_filename(export_type: str, username: str) -> str:
    """Generate a filename for an export."""
    timestamp = datetime.utcnow().strftime("%Y%m%d-%H%M%S")
    return f"{export_type}-{username}-{timestamp}.json"
