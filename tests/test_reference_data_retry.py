"""
The materials and planets sync at boot, and its retry when FIO was unreachable.

The app's lifespan never runs in tests, so these call the sync and the retry
job directly, with the fake FIO client and a scheduler that is never started.
"""

import asyncio
from collections.abc import Iterator

import pytest
from sqlalchemy.orm import Session

from app import scheduler
from app.fio_client import FIOError
from app.models import Material, Planet

from .conftest import FakeFIOState

MATERIALS = [{"Ticker": "RAT", "Name": "Rations", "CategoryName": "consumables (basic)"}]
PLANETS = [{"PlanetNaturalId": "UV-351a", "PlanetName": "Katoa"}]


@pytest.fixture(autouse=True)
def fresh_scheduler(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """A scheduler of this test's own, never started, so no job really runs."""
    monkeypatch.setattr(scheduler, "_scheduler", None)
    yield
    scheduler.stop_scheduler()


def retry_job_scheduled() -> bool:
    return scheduler.get_scheduler().get_job(scheduler.REFERENCE_DATA_RETRY_JOB_ID) is not None


def test_a_failed_materials_sync_does_not_skip_the_planets_sync(
    db: Session, fake_fio: FakeFIOState
) -> None:
    fake_fio.materials_error = FIOError("FIO API error: 503")
    fake_fio.planets = PLANETS

    populated = asyncio.run(scheduler.sync_reference_data())

    assert populated is False
    assert db.query(Material).count() == 0
    assert db.query(Planet).filter(Planet.planet_id == "UV-351a").count() == 1


def test_retry_keeps_trying_while_fio_is_unreachable(fake_fio: FakeFIOState) -> None:
    fake_fio.materials_error = FIOError("FIO API error: 503")
    fake_fio.planets_error = FIOError("FIO API error: 503")
    scheduler.schedule_reference_data_retry()

    asyncio.run(scheduler.retry_reference_data_sync_job())

    assert retry_job_scheduled()


def test_retry_syncs_and_removes_itself_once_fio_answers(
    db: Session, fake_fio: FakeFIOState
) -> None:
    fake_fio.materials_error = FIOError("FIO API error: 503")
    fake_fio.planets_error = FIOError("FIO API error: 503")
    scheduler.schedule_reference_data_retry()
    asyncio.run(scheduler.retry_reference_data_sync_job())

    fake_fio.materials_error = None
    fake_fio.planets_error = None
    fake_fio.materials = MATERIALS
    fake_fio.planets = PLANETS
    asyncio.run(scheduler.retry_reference_data_sync_job())

    assert not retry_job_scheduled()
    assert db.query(Material).filter(Material.ticker == "RAT").count() == 1
    assert db.query(Planet).filter(Planet.planet_id == "UV-351a").count() == 1


def test_populated_tables_need_no_fio_call(db: Session, fake_fio: FakeFIOState) -> None:
    fake_fio.materials = MATERIALS
    fake_fio.planets = PLANETS
    asyncio.run(scheduler.sync_reference_data())
    fake_fio.calls.clear()

    assert asyncio.run(scheduler.sync_reference_data()) is True
    assert fake_fio.calls == []
