"""Run the Alembic migrations from code (tests, scripts) as well as from the alembic CLI."""
import os
import pathlib
from typing import Optional

ROOT = pathlib.Path(__file__).resolve().parent.parent


def migration_url(url: Optional[str] = None) -> str:
    """The URL migrations use: an explicit one, else the direct (unpooled) connection, else DATABASE_URL."""
    url = url or os.environ.get("DATABASE_URL_UNPOOLED") or os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("Set DATABASE_URL (or DATABASE_URL_UNPOOLED) to run migrations.")
    return url


def sqlalchemy_url(url: Optional[str] = None) -> str:
    """Alembic connects through SQLAlchemy, which needs the psycopg 3 driver named in the scheme."""
    url = migration_url(url)
    for prefix in ("postgresql+psycopg://", "postgresql://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    raise ValueError("DATABASE_URL must start with postgresql:// or postgres://")


def upgrade(url: Optional[str] = None, revision: str = "head") -> None:
    from alembic import command
    from alembic.config import Config

    cfg = Config(str(ROOT / "alembic.ini"))
    # Passed as an attribute, not set_main_option: config values are %-interpolated, and
    # percent-encoded passwords would break.
    cfg.attributes["database_url"] = migration_url(url)
    cfg.attributes["skip_logging"] = True
    command.upgrade(cfg, revision)
