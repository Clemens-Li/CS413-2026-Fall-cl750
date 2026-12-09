from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from dbservice import create_app


@pytest.fixture
def app(tmp_path):
    app = create_app(database=str(tmp_path / "test.sqlite3"))
    app.config.update(TESTING=True)
    return app


@pytest.fixture
def client(app):
    return app.test_client()


def origin_headers(token: str | None = None) -> dict[str, str]:
    headers = {"Origin": "http://127.0.0.1:5000"}
    if token:
        headers["X-CSRF-Token"] = token
    return headers
