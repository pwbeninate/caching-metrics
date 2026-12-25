"""Database fixtures. Tests that touch storage need a Postgres server they can wipe.

    docker run -d --rm --name cm-pg-test -e POSTGRES_PASSWORD=test -e POSTGRES_DB=caching_test \\
        -p 127.0.0.1:55432:5432 postgres:18
    uv run pytest

TEST_DATABASE_URL overrides the default below. Its tables are emptied before every test, so never
point it at a database you care about: the fixture refuses one whose name doesn't contain "test".
"""
import os

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.conninfo import conninfo_to_dict

DEFAULT_TEST_URL = "postgresql://postgres:test@127.0.0.1:55432/caching_test"
TABLES = ("metrics_peers", "metrics_parents", "metrics_reports", "uploads", "cache_tokens", "caches")


@pytest.fixture(scope="session")
def database_url():
    url = os.environ.get("TEST_DATABASE_URL", DEFAULT_TEST_URL)
    if "test" not in conninfo_to_dict(url).get("dbname", ""):
        pytest.exit(f"refusing to wipe {conninfo_to_dict(url).get('dbname')!r}: "
                    "the test database name must contain 'test'", returncode=2)
    try:
        psycopg.connect(url, connect_timeout=3).close()
    except psycopg.OperationalError as e:
        pytest.exit(f"Postgres for tests isn't reachable ({e}). See tests/conftest.py to start one.",
                    returncode=2)
    from app import migrate

    migrate.upgrade(url)
    return url


@pytest.fixture(autouse=True)
def plain_logs(monkeypatch):
    """Plain log lines, which caplog sees, even in tests that set VERCEL (tests/test_web.py turns JSON on)."""
    monkeypatch.setenv("LOG_FORMAT", "text")


@pytest.fixture()
def db(database_url, monkeypatch):
    """The app.db module, pointed at an empty test database."""
    monkeypatch.setenv("DATABASE_URL", database_url)
    with psycopg.connect(database_url, autocommit=True) as conn:
        conn.execute(f"TRUNCATE {', '.join(TABLES)} RESTART IDENTITY CASCADE")
    from app import db as db_module

    return db_module


@pytest.fixture()
def client(db, monkeypatch):
    """The app with sign-in off: these tests are about storage and the API, tests/test_auth.py covers sign-in."""
    monkeypatch.setenv("AUTH_DISABLED", "1")
    monkeypatch.delenv("VERCEL", raising=False)
    from app.main import app

    return TestClient(app)
