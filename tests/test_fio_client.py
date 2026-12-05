"""FIOClient checks the shape of FIO's JSON before handing it on."""

import asyncio

import httpx
import pytest

from app.fio_client import FIOClient, FIOError

from .test_cx_sync import answer_fio_with


def call(method_name: str, *args: str) -> object:
    async def run() -> object:
        client = FIOClient()
        try:
            return await getattr(client, method_name)(*args)
        finally:
            await client.close()

    return asyncio.run(run())


def test_list_endpoint_answering_with_an_object_is_a_fio_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    answer_fio_with(monkeypatch, httpx.Response(200, json={"Message": "unexpected"}))

    with pytest.raises(FIOError):
        call("get_user_storage", "alice")


def test_object_endpoint_answering_with_a_list_is_a_fio_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    answer_fio_with(monkeypatch, httpx.Response(200, json=[1, 2]))

    with pytest.raises(FIOError):
        call("get_user_info", "alice")


def test_no_content_is_an_empty_list_or_none(monkeypatch: pytest.MonkeyPatch) -> None:
    answer_fio_with(monkeypatch, httpx.Response(204))

    assert call("get_user_storage", "alice") == []
    assert call("get_user_info", "alice") is None
