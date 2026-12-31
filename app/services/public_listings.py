"""
What the public can see of the listings, shared by the browse page and the
public API so both always show the same set.
"""

from dataclasses import dataclass
from typing import Optional

from sqlalchemy import or_
from sqlalchemy.orm import Query, Session, contains_eager

from ..clock import utc_now
from ..models import Listing, Planet, User
from .planet_sync import CX_STATION_DATA


def public_listings(
    db: Session, material: Optional[str] = None, location: Optional[str] = None
) -> Query[Listing]:
    """
    Unexpired listings with their sellers, optionally filtered.

    Args:
        material: one ticker or several separated by commas, in any case
        location: part of a location name, in any case
    """
    query = (
        db.query(Listing)
        .join(User)
        .options(contains_eager(Listing.user))
        .filter(or_(Listing.expires_at.is_(None), Listing.expires_at > utc_now()))
    )
    tickers = [ticker.strip().upper() for ticker in (material or "").split(",") if ticker.strip()]
    if tickers:
        query = query.filter(Listing.material_ticker.in_(tickers))
    if location:
        query = query.filter(
            Listing.storage_name.ilike(f"%{location}%") | Listing.location.ilike(f"%{location}%")
        )
    return query


@dataclass(frozen=True)
class KnownLocation:
    """A planet or station of the game, as opposed to text a seller typed."""

    name: str
    natural_id: str


def known_locations(db: Session) -> dict[str, KnownLocation]:
    """
    Every planet and station, by lower-case name and by lower-case ID.

    Stations are also found by exchange code (NC1), because sellers type it.
    Players name planets, so if two ever share a name, that name is left out
    rather than resolved to the wrong one.
    """
    by_name: dict[str, KnownLocation] = {}
    by_id: dict[str, KnownLocation] = {}
    ambiguous: set[str] = set()
    for name, natural_id in db.query(Planet.name, Planet.natural_id).filter(Planet.is_station == 0):
        planet = KnownLocation(name, natural_id)
        by_id[natural_id.lower()] = planet
        if name.lower() in by_name:
            ambiguous.add(name.lower())
        by_name[name.lower()] = planet
    for name in ambiguous:
        del by_name[name]
    for data in CX_STATION_DATA:
        station = KnownLocation(data["name"], data["station_id"])
        by_name[data["name"].lower()] = station
        by_id[data["station_id"].lower()] = station
        by_id[data["natural_id"].lower()] = station
    return by_name | by_id


def listing_location(listing: Listing) -> Optional[str]:
    """The location a listing shows: its FIO storage's name, else what the seller typed."""
    return listing.storage_name or listing.location


def resolve_location(listing: Listing, known: dict[str, KnownLocation]) -> Optional[KnownLocation]:
    """The planet or station a listing is at, or None when its text matches none."""
    return known.get((listing_location(listing) or "").strip().lower())
