"""The app's one source of the current time."""

from datetime import datetime, timezone


def utc_now() -> datetime:
    """
    The current time in UTC, as a naive datetime (no tzinfo).

    Naive on purpose: the database stores naive UTC datetimes, and every
    comparison in the app subtracts or compares against those. An aware
    value there would raise TypeError ("can't compare offset-naive and
    offset-aware datetimes"). This replaces datetime.utcnow(), which is
    deprecated, and returns exactly what it returned.

    It lives in its own module rather than utils because models uses it for
    column defaults and utils imports models.
    """
    return datetime.now(timezone.utc).replace(tzinfo=None)
