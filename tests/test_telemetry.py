"""Daily usage counters are kept per UTC day, like every other time in the app."""

from datetime import date, datetime

import pytest
from sqlalchemy.orm import Session

from app.models import UsageStats
from app.services.telemetry import Metrics, increment_stat


def test_a_count_late_in_the_utc_day_lands_on_that_utc_date(
    monkeypatch: pytest.MonkeyPatch, db: Session
) -> None:
    # Far from the real date, so the host's local date cannot match by chance.
    monkeypatch.setattr(
        "app.services.telemetry.utc_now", lambda: datetime(2031, 3, 9, 23, 30)
    )

    increment_stat(db, Metrics.LOGINS)

    assert db.query(UsageStats).one().date == date(2031, 3, 9)
