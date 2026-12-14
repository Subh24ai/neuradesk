import os
import sys
from logging.config import fileConfig

from dotenv import load_dotenv
from sqlalchemy import Connection, create_engine, pool

from alembic import context

load_dotenv()

config = context.config

if config.config_file_name is not None:
    # Keep loggers the app (or test session) already configured working.
    fileConfig(config.config_file_name, disable_existing_loggers=False)

# Wire in the app's ORM models for autogenerate support
from api.models import Base  # noqa: E402
from core.db_url import mask_db_url  # noqa: E402

target_metadata = Base.metadata

# Pull the DB URL from the environment — never hardcoded here
_db_url = os.getenv("DATABASE_URL", "sqlite:///./neuradesk.db")
# ConfigParser treats "%" as interpolation, so a URL-encoded password must be escaped.
config.set_main_option("sqlalchemy.url", _db_url.replace("%", "%%"))


def run_migrations_offline() -> None:
    """Run migrations without a live DB connection (emit SQL to stdout)."""
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def _run_on_connection(connection: Connection) -> None:
    """Configure the migration context on ``connection`` and run the migrations."""
    context.configure(connection=connection, target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations against a live DB connection.

    A caller (``scripts/migrate_db.py``, tests) may pass its own connection in
    ``config.attributes["connection"]``; otherwise one is opened from DATABASE_URL.
    """
    supplied = config.attributes.get("connection")
    if supplied is not None:
        _run_on_connection(supplied)
        return

    url = os.getenv("DATABASE_URL", "sqlite:///./neuradesk.db")
    # Never print the raw URL: it carries credentials.
    print(f"[alembic] using database: {mask_db_url(url)}", file=sys.stderr)
    connectable = create_engine(url, poolclass=pool.NullPool)
    with connectable.connect() as connection:
        _run_on_connection(connection)


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
