"""
FIO API Cache Layer

Caches FIO API responses per-user with a configurable TTL.
Provides manual refresh capability.
"""

from datetime import datetime, timedelta
from typing import Optional, Any
from dataclasses import dataclass
from .clock import utc_now

# Default cache TTL: 10 minutes
DEFAULT_TTL_SECONDS = 600


@dataclass
class CacheEntry:
    """A single cache entry with data and expiration."""
    data: Any
    expires_at: datetime
    # When the data was fetched, so a fallback to an expired entry can say how old it is
    stored_at: datetime

    def is_expired(self) -> bool:
        return utc_now() >= self.expires_at


@dataclass
class UserFIOCache:
    """Cached FIO data for a single user, derived from their FIO responses."""
    suggestions: Optional[CacheEntry] = None
    storage_locations: Optional[CacheEntry] = None


class FIOCache:
    """
    In-memory cache for FIO API data.

    Stores data per-user with TTL expiration.
    Thread-safe for single-process async usage.
    """

    def __init__(self, ttl_seconds: int = DEFAULT_TTL_SECONDS):
        self.ttl_seconds = ttl_seconds
        self._cache: dict[str, UserFIOCache] = {}

    def _get_user_cache(self, username: str) -> UserFIOCache:
        """Get or create cache for a user."""
        username = username.lower()
        if username not in self._cache:
            self._cache[username] = UserFIOCache()
        return self._cache[username]

    def _make_entry(self, data: Any) -> CacheEntry:
        """Create a cache entry with TTL."""
        now = utc_now()
        return CacheEntry(
            data=data,
            expires_at=now + timedelta(seconds=self.ttl_seconds),
            stored_at=now,
        )

    def get_suggestions(self, username: str) -> Optional[list]:
        """Get cached suggestions if valid."""
        cache = self._get_user_cache(username)
        if cache.suggestions and not cache.suggestions.is_expired():
            return cache.suggestions.data
        return None

    def set_suggestions(self, username: str, data: list) -> None:
        """Cache suggestions."""
        cache = self._get_user_cache(username)
        cache.suggestions = self._make_entry(data)

    def get_storage_locations(self, username: str) -> Optional[list]:
        """Get cached storage locations if valid."""
        cache = self._get_user_cache(username)
        if cache.storage_locations and not cache.storage_locations.is_expired():
            return cache.storage_locations.data
        return None

    def set_storage_locations(self, username: str, data: list) -> None:
        """Cache storage locations."""
        cache = self._get_user_cache(username)
        cache.storage_locations = self._make_entry(data)

    def get_last_known_storage_locations(self, username: str) -> Optional[CacheEntry]:
        """The last storage locations cached for a user, expired or not (stale fallback)."""
        return self._get_user_cache(username).storage_locations

    def get_last_known_suggestions(self, username: str) -> Optional[CacheEntry]:
        """The last suggestions cached for a user, expired or not (stale fallback)."""
        return self._get_user_cache(username).suggestions

    def expire_user(self, username: str) -> None:
        """
        Force a user's next lookups to fetch from FIO, keeping the data.

        The expired entries stay available as the last known copy for when
        that fetch fails (stale data over no data).
        """
        cache = self._get_user_cache(username)
        now = utc_now()
        for entry in (cache.suggestions, cache.storage_locations):
            if entry is not None:
                entry.expires_at = now


# Global cache instance
fio_cache = FIOCache()
