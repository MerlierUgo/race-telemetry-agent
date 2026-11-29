"""Environnement Alembic : exécuté par `race_telemetry_agent.db.migrate`."""

from alembic import context
from sqlalchemy import Connection, create_engine, pool

from race_telemetry_agent.db.schema import SCHEMA, metadata

config = context.config


def _include_name(name: str | None, type_: str, parent_names: object) -> bool:
    """Autogénération limitée au schéma `telemetry` (agent_state appartient au checkpointer)."""
    if type_ == "schema":
        return name == SCHEMA
    return True


def _configure_and_run(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=metadata,
        version_table_schema=SCHEMA,
        include_schemas=True,
        include_name=_include_name,
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def _database_url() -> str:
    url = config.attributes.get("database_url")
    if url is None:
        # Import tardif : une révision sans --autogenerate n'a pas besoin de base.
        from race_telemetry_agent.db.migrate import MigrationSettings

        url = str(MigrationSettings().migrations_database_url)
    return str(url)


def run_migrations_online() -> None:
    # Une connexion fournie (tests) est réutilisée telle quelle.
    connection = config.attributes.get("connection")
    if connection is not None:
        _configure_and_run(connection)
        return
    engine = create_engine(_database_url(), poolclass=pool.NullPool)
    try:
        with engine.connect() as conn:
            _configure_and_run(conn)
    finally:
        engine.dispose()


if context.is_offline_mode():
    raise SystemExit("Mode hors ligne (--sql) non pris en charge.")
run_migrations_online()
