import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import inspect
from app.models.models import IntegrationApiKey


def test_integration_api_key_columns_match_contract():
    columns = {column.name: column for column in inspect(IntegrationApiKey).columns}
    assert set(columns) == {
        "id", "user_id", "name", "key_prefix", "key_hash", "scopes",
        "expires_at", "revoked_at", "last_used_at", "last_used_ip",
        "created_by", "created_at",
    }
    assert columns["user_id"].nullable is False
    assert columns["key_hash"].unique is True
    assert columns["key_prefix"].type.length == 16
    assert columns["last_used_ip"].type.length == 64


def test_integration_api_key_migration_upgrade_downgrade_roundtrip():
    migration_path = (
        Path(__file__).parents[1]
        / "alembic"
        / "versions"
        / "f4a1c2e8b901_add_integration_api_keys.py"
    )
    spec = importlib.util.spec_from_file_location("phase1a_api_key_migration", migration_path)
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    engine = sa.create_engine("sqlite://")
    metadata = sa.MetaData()
    sa.Table("users", metadata, sa.Column("id", sa.UUID(), primary_key=True))
    metadata.create_all(engine)
    try:
        with engine.begin() as connection:
            with Operations.context(MigrationContext.configure(connection)):
                migration.upgrade()
            inspector = inspect(connection)
            assert len(inspector.get_columns("integration_api_keys")) == 12
            indexes = {
                index["name"]: index
                for index in inspector.get_indexes("integration_api_keys")
            }
            assert not indexes["ix_integration_api_keys_user_id"]["unique"]
            assert not indexes["ix_integration_api_keys_key_prefix"]["unique"]
            assert any(
                constraint["column_names"] == ["key_hash"]
                for constraint in inspector.get_unique_constraints("integration_api_keys")
            )

        with engine.begin() as connection:
            with Operations.context(MigrationContext.configure(connection)):
                migration.downgrade()
            inspector = inspect(connection)
            assert not inspector.has_table("integration_api_keys")
            assert inspector.has_table("users")

        with engine.begin() as connection:
            with Operations.context(MigrationContext.configure(connection)):
                migration.upgrade()
            assert inspect(connection).has_table("integration_api_keys")
    finally:
        engine.dispose()
