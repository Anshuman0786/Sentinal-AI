"""Alembic environment. The database URL comes from application settings."""

import re

from alembic import context
from sqlalchemy import engine_from_config, pool

import app.models  # noqa: F401  (registers tables)
from app.config import settings
from app.db import Base
from app.telemetry.schema import TELEMETRY_TABLES

TELEMETRY_RE = re.compile(rf"^({'|'.join(TELEMETRY_TABLES)})(_p\d{{8}}|_default)?$")

config = context.config
config.set_main_option("sqlalchemy.url", settings.database_url.replace("%", "%%"))
target_metadata = Base.metadata


def include_object(obj, name, type_, reflected, compare_to):
    # Partitioned telemetry tables are managed with raw SQL, not autogenerate.
    table = name if type_ == "table" else getattr(getattr(obj, "table", None), "name", "")
    return not TELEMETRY_RE.match(table or "")


def run_migrations_offline() -> None:
    context.configure(url=settings.database_url, target_metadata=target_metadata, literal_binds=True, include_object=include_object)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(config.get_section(config.config_ini_section, {}), prefix="sqlalchemy.", poolclass=pool.NullPool)
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata, include_object=include_object, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
