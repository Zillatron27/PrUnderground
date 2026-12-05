"""The CX price sync talks to the configured FIO base, like every other FIO call."""

import asyncio

import httpx
import pytest
from sqlalchemy.orm import Session

from app.models import Exchange
from app.services.cx_sync import sync_exchange_prices


def answer_fio_with(
    monkeypatch: pytest.MonkeyPatch, response: httpx.Response
) -> list[str]:
    """Answer every FIO request with `response` in place of the network; log the URLs."""
    requested: list[str] = []

    async def fake_request(
        client: httpx.AsyncClient, method: str, url: str, **kwargs: object
    ) -> httpx.Response:
        requested.append(url)
        response.request = httpx.Request(method, url)
        return response

    # AsyncClient.get goes through request(), which the conftest guard blocks.
    monkeypatch.setattr(httpx.AsyncClient, "request", fake_request)
    return requested


def test_cx_sync_fetches_from_the_configured_fio_base(
    monkeypatch: pytest.MonkeyPatch, db: Session
) -> None:
    exchange_rows = [{"MaterialTicker": "RAT", "ExchangeCode": "NC1", "Ask": 40.0}]
    requested = answer_fio_with(monkeypatch, httpx.Response(200, json=exchange_rows))

    inserted, updated = asyncio.run(sync_exchange_prices(db))

    # conftest sets FIO_API_BASE to http://fio.invalid for the whole run.
    assert requested == ["http://fio.invalid/exchange/all"]
    assert (inserted, updated) == (1, 0)
    assert db.query(Exchange).one().price_ask == 40.0


def test_cx_sync_with_fio_failing_changes_nothing(
    monkeypatch: pytest.MonkeyPatch, db: Session
) -> None:
    answer_fio_with(monkeypatch, httpx.Response(503))

    assert asyncio.run(sync_exchange_prices(db)) == (0, 0)
    assert db.query(Exchange).count() == 0
