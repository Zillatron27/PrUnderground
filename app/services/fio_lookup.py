"""
A user's FIO data for the HTMX form fragments: storage dropdowns, material
suggestions and the bundle inventory preview.

These fragments are the only places that may call FIO while a request is
being served; full page renders read from the database only. All of them go
through this module, which implements domain rule R7 (no silent FIO
failures):

- the FIO client is always closed, also when a call fails;
- a failure is logged with the username and the exception type, never the
  API key (an unreadable stored key counts as "cannot reach FIO for this
  user");
- when a fresh fetch fails, the last data held in fio_cache is used and the
  result says how old it is, so the fragment can say so;
- the storage data is the same fio_cache entry sync_user_fio_data refreshes,
  so a dashboard sync also refreshes what the dropdowns show.
"""

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Awaitable, Callable, Optional

from sqlalchemy.orm import Session

from ..encryption import ApiKeyDecryptionError, decrypt_api_key
from ..fio_cache import CacheEntry, fio_cache
from ..fio_client import FIOClient, extract_active_production, extract_storage_locations
from ..models import User
from .planet_sync import get_cx_station_names

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class FioLookup[T]:
    """FIO data for a fragment, and how far it can be trusted."""

    # None when there is nothing to show: no fresh data and no cached copy.
    data: Optional[T]
    # Set when data is the last cached copy because a fresh fetch failed.
    stale_since: Optional[datetime] = None

    @property
    def unavailable(self) -> bool:
        return self.data is None


async def fetch_storage_locations(client: FIOClient, username: str, db: Session) -> list[dict]:
    """Fetch a user's storages from FIO, named and with their sellable stock."""
    raw_storages = await client.get_user_storage(username)
    sites = await client.get_user_sites(username)
    warehouses = await client.get_user_warehouses(username)
    return extract_storage_locations(raw_storages, sites, warehouses, get_cx_station_names(db))


async def load_storage_locations(user: User, db: Session) -> FioLookup[list[dict]]:
    """The user's storage locations: cached, fresh from FIO, or the last known copy."""
    cached = fio_cache.get_storage_locations(user.fio_username)
    if cached is not None:
        return FioLookup(cached)

    async def fetch(client: FIOClient) -> list[dict]:
        return await fetch_storage_locations(client, user.fio_username, db)

    fresh = await _fetch_from_fio(user, "storage", fetch)
    if fresh is not None:
        fio_cache.set_storage_locations(user.fio_username, fresh)
        return FioLookup(fresh)
    return _last_known(fio_cache.get_last_known_storage_locations(user.fio_username))


async def load_production_suggestions(user: User) -> FioLookup[list[str]]:
    """Materials the user is producing: cached, fresh from FIO, or the last known copy."""
    cached = fio_cache.get_suggestions(user.fio_username)
    if cached is not None:
        return FioLookup(cached)

    async def fetch(client: FIOClient) -> list[str]:
        production_lines = await client.get_user_production(user.fio_username)
        return sorted(extract_active_production(production_lines))

    fresh = await _fetch_from_fio(user, "production", fetch)
    if fresh is not None:
        fio_cache.set_suggestions(user.fio_username, fresh)
        return FioLookup(fresh)
    return _last_known(fio_cache.get_last_known_suggestions(user.fio_username))


async def _fetch_from_fio[T](
    user: User, what: str, fetch: Callable[[FIOClient], Awaitable[T]]
) -> Optional[T]:
    """
    Run `fetch` with a FIO client for `user`. None means FIO could not be
    reached for this user; every such case except "no key linked" is logged.
    """
    if not user.fio_api_key:
        return None
    try:
        api_key = decrypt_api_key(user.fio_api_key)
    except ApiKeyDecryptionError:
        logger.warning("Cannot fetch FIO %s for %s: stored API key is unreadable", what, user.fio_username)
        return None

    client = FIOClient(api_key=api_key)
    try:
        return await fetch(client)
    except Exception as error:
        # Only the exception type: messages from the HTTP layer can carry
        # request details, and nothing here may risk echoing the key.
        logger.warning("FIO %s fetch failed for %s: %s", what, user.fio_username, type(error).__name__)
        return None
    finally:
        await client.close()


def _last_known[T](entry: Optional[CacheEntry]) -> FioLookup[T]:
    if entry is None:
        return FioLookup(None)
    return FioLookup(entry.data, stale_since=entry.stored_at)
