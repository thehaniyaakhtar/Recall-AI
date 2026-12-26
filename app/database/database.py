from __future__ import annotations

import logging
import os
import time

from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError, OperationalError
from sqlalchemy.orm import sessionmaker

load_dotenv()

logger = logging.getLogger(__name__)

# Named explicitly because SQLAlchemy 2.0 and 2.1 pick different default drivers
# for a plain postgresql:// URL.
POSTGRES_DRIVER = "postgresql+psycopg"

REFERENCE_HELP = (
    "On Railway, open the app service (not the Postgres one), go to "
    "Variables, and add DATABASE_URL=${{Postgres.DATABASE_URL}}, where "
    "'Postgres' is the exact name of your database service in the same project."
)


def resolve_database_url(env=os.environ) -> URL:
    """Work out which database to use, failing with a fixable message."""
    raw = (env.get("DATABASE_URL") or "").strip().strip("'\"")

    if not raw and env.get("PGHOST"):
        return URL.create(
            POSTGRES_DRIVER,
            username=env.get("PGUSER"),
            password=env.get("PGPASSWORD"),
            host=env["PGHOST"],
            port=int(env.get("PGPORT") or 5432),
            database=env.get("PGDATABASE"),
        )

    if not raw:
        # SQLite on Railway would be wiped by every deploy, so refuse it there.
        if env.get("RAILWAY_ENVIRONMENT") or env.get("RAILWAY_PROJECT_ID"):
            raise RuntimeError(f"DATABASE_URL is missing or empty. {REFERENCE_HELP}")
        return make_url("sqlite:///./long_term_memory.db")

    if "${" in raw:
        raise RuntimeError(
            f"DATABASE_URL contains an unresolved variable reference. {REFERENCE_HELP}"
        )

    # Railway may use postgres://, SQLAlchemy expects postgresql://.
    if raw.startswith("postgres://"):
        raw = raw.replace("postgres://", "postgresql://", 1)

    try:
        url = make_url(raw)
    except (ArgumentError, ValueError):
        # `from None` keeps the password in the URL out of the logs.
        raise RuntimeError(
            f"DATABASE_URL is not a valid database URL. {REFERENCE_HELP}"
        ) from None

    if url.get_backend_name() == "postgresql" and not url.host:
        raise RuntimeError(f"DATABASE_URL has no host name. {REFERENCE_HELP}")
    if url.drivername == "postgresql":
        url = url.set(drivername=POSTGRES_DRIVER)
    return url


def connect_args_for(url: URL) -> dict:
    if url.get_backend_name() == "sqlite":
        return {"check_same_thread": False}

    args = {"connect_timeout": 10}
    # Railway's private network is already encrypted. Anywhere else, leave the
    # driver default (use TLS when offered) or whatever ?sslmode= the URL says.
    if (url.host or "").endswith(".railway.internal") and "sslmode" not in url.query:
        args["sslmode"] = "disable"
    return args


DATABASE_URL = resolve_database_url()

engine = create_engine(
    DATABASE_URL,
    connect_args=connect_args_for(DATABASE_URL),
    pool_pre_ping=True,
)

SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine,
)


def init_database(attempts=8, delay=1.0):
    """Create tables, waiting for a database that is still starting up."""
    from app.database import models  # noqa: F401  (registers the tables)
    from app.database.base import Base

    for attempt in range(1, attempts + 1):
        try:
            Base.metadata.create_all(bind=engine)
            return
        except OperationalError as error:
            if attempt == attempts:
                logger.error(
                    "Could not connect to %s. If the host is not found, the app "
                    "and database are in different Railway projects or "
                    "environments. If the password is rejected, DATABASE_URL was "
                    "pasted by hand and is out of date. %s",
                    engine.url.render_as_string(hide_password=True),
                    REFERENCE_HELP,
                )
                raise
            logger.warning(
                "Database not ready (attempt %s of %s): %s",
                attempt, attempts, str(error.orig).strip(),
            )
            time.sleep(min(delay * 2 ** (attempt - 1), 8))
