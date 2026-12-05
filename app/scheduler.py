"""Background scheduler for periodic tasks."""

import logging
import asyncio
from typing import Optional

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger

from .database import SessionLocal
from .models import Material, Planet
from .services.material_sync import is_material_sync_needed, sync_materials
from .services.planet_sync import is_planet_sync_needed, sync_planets

logger = logging.getLogger(__name__)

# Global scheduler instance
_scheduler: Optional[AsyncIOScheduler] = None

# A boot with FIO unreachable leaves the materials and planets tables empty;
# this job retries their sync at a fixed, modest interval until they fill.
REFERENCE_DATA_RETRY_JOB_ID = "reference_data_retry"
REFERENCE_DATA_RETRY_MINUTES = 10


async def sync_exchange_prices_job() -> None:
    """Job to sync CX prices from FIO."""
    from .services.cx_sync import sync_exchange_prices

    logger.info("Starting scheduled CX price sync...")
    db = SessionLocal()
    try:
        inserted, updated = await sync_exchange_prices(db)
        logger.info(f"Scheduled CX sync complete: {inserted} new, {updated} updated")
    except Exception as e:
        logger.error(f"Scheduled CX sync failed: {e}")
    finally:
        db.close()


async def sync_reference_data() -> bool:
    """
    Sync the materials and planets tables from FIO where they are empty or stale.

    The two syncs are independent: a failure in one is logged and the other
    still runs. Returns True when both tables hold data afterwards, even if
    a refresh of stale data failed (stale data over no data).
    """
    db = SessionLocal()
    try:
        syncs = [
            ("Material", is_material_sync_needed, sync_materials),
            ("Planet", is_planet_sync_needed, sync_planets),
        ]
        for name, is_needed, sync in syncs:
            if not is_needed(db):
                continue
            logger.info(f"{name}s table empty or stale, syncing from FIO...")
            try:
                inserted, updated = await sync(db, force=True)
                logger.info(f"{name} sync complete: {inserted} new, {updated} updated")
            except Exception as e:
                db.rollback()
                logger.error(f"{name} sync failed: {e}")

        return db.query(Material.id).first() is not None and db.query(Planet.id).first() is not None
    finally:
        db.close()


async def retry_reference_data_sync_job() -> None:
    """Retry the materials/planets sync; the job removes itself once both tables hold data."""
    if await sync_reference_data():
        get_scheduler().remove_job(REFERENCE_DATA_RETRY_JOB_ID)
        logger.info("Materials and planets are populated; stopped retrying their sync")


def schedule_reference_data_retry() -> None:
    """Retry the materials/planets sync every few minutes until both tables hold data."""
    logger.warning(
        f"Materials or planets table is empty; retrying the FIO sync every "
        f"{REFERENCE_DATA_RETRY_MINUTES} minutes"
    )
    get_scheduler().add_job(
        retry_reference_data_sync_job,
        trigger=IntervalTrigger(minutes=REFERENCE_DATA_RETRY_MINUTES),
        id=REFERENCE_DATA_RETRY_JOB_ID,
        name="Materials and planets sync retry",
        replace_existing=True,
    )


def get_scheduler() -> AsyncIOScheduler:
    """Get the global scheduler instance, creating it if needed."""
    global _scheduler
    if _scheduler is None:
        _scheduler = AsyncIOScheduler()
    return _scheduler


def start_scheduler() -> None:
    """Start the background scheduler with all configured jobs."""
    scheduler = get_scheduler()

    # Don't start if already running
    if scheduler.running:
        logger.info("Scheduler already running")
        return

    # Add CX price sync job - runs every 30 minutes
    scheduler.add_job(
        sync_exchange_prices_job,
        trigger=IntervalTrigger(minutes=30),
        id="cx_price_sync",
        name="CX Price Sync",
        replace_existing=True,
    )

    scheduler.start()
    logger.info("Background scheduler started")

    # Run initial sync immediately in background
    asyncio.create_task(sync_exchange_prices_job())


def stop_scheduler() -> None:
    """Stop the background scheduler gracefully."""
    global _scheduler
    if _scheduler is not None and _scheduler.running:
        _scheduler.shutdown(wait=False)
        logger.info("Background scheduler stopped")
    _scheduler = None
