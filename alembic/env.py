import asyncio
import os
from logging.config import fileConfig

from sqlalchemy import pool
from sqlalchemy.ext.asyncio import async_engine_from_config

from alembic import context

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# Interpret the config file for Python logging.
# This line sets up loggers basically.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# add your model's MetaData object here
# for 'autogenerate' support
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from app.models.models import Base
import app.models.sport  # noqa: F401
import app.models.external_catalog  # noqa: F401
from app.core.config import settings

target_metadata = Base.metadata

# URL берём из настроек (.env), не из alembic.ini — секретов в ini нет.
# %% — экранирование для configparser: в URL пароль percent-encoded (%3D…),
# а set_main_option гонит значение через %-интерполяцию ini-файла.
config.set_main_option("sqlalchemy.url", settings.DATABASE_URL.replace("%", "%%"))

# other values from the config, defined by the needs of env.py,
# can be acquired:
# my_important_option = config.get_main_option("my_important_option")
# ... etc.


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    This configures the context with just a URL
    and not an Engine, though an Engine is acceptable
    here as well.  By skipping the Engine creation
    we don't even need a DBAPI to be available.

    Calls to context.execute() here emit the given string to the
    script output.

    """
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def _do_run_migrations(connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    """Run migrations in 'online' mode через async-движок (asyncpg)."""
    # TLS к БД для миграций (тот же флаг, что у приложения): на проде managed-БД
    # по публичному интернету — шифруем и накатку схемы.
    _connect_args = {"ssl": settings.POSTGRES_SSLMODE} if settings.POSTGRES_SSLMODE else {}
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
        connect_args=_connect_args,
    )

    async with connectable.connect() as connection:
        await connection.run_sync(_do_run_migrations)

    await connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    command = getattr(config.cmd_opts, "cmd", None)
    if (
        os.getenv("STAGING_DATABASE_GUARD") == "1"
        and command
        and command[0].__name__ == "upgrade"
        and os.getenv("STAGING_BACKUP_VERIFIED") != "1"
    ):
        raise SystemExit("Staging migrations require a verified backup. Run ./deploy.sh staging.")
    asyncio.run(run_migrations_online())
