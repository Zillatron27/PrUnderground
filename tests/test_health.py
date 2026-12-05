"""/health reports whether the database answers, and the app version."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app.main import __version__


def test_healthy_when_the_database_answers(client: TestClient) -> None:
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok", "version": __version__}


def test_503_when_the_database_does_not_answer(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # SQLite cannot open a file in a directory that does not exist.
    unreachable = create_engine(f"sqlite:///{tmp_path}/missing-dir/db.sqlite")
    monkeypatch.setattr("app.main.engine", unreachable)

    response = client.get("/health")

    assert response.status_code == 503
    assert response.json()["database"] == "unreachable"
    assert response.json()["version"] == __version__
