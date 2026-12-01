"""The 61063b015817 migration, run for real: upgrading adds the template_ref
indexes on resource_base and versions, and downgrading removes them."""

import os

from alembic import command
from alembic.config import Config
from pytest_mock_resources import create_postgres_fixture
from sqlalchemy import text

BEFORE = "20261104"
AFTER = "61063b015817"
TABLES = {
    "index_resource_base_on_template_ref": "resource_base",
    "index_versions_on_template_ref": "versions",
}
INDEXES = set(TABLES)

# A clean database, built by the migrations themselves like production
migration_engine = create_postgres_fixture()


# Points alembic at the throwaway test database
def alembic_config(engine) -> Config:
    os.environ["DATABASE_URL"] = engine.url.render_as_string(hide_password=False)
    return Config("alembic.ini")


def _indexes(engine) -> set[str]:
    with engine.begin() as connection:
        return set(
            connection.scalars(
                text("SELECT indexname FROM pg_indexes WHERE indexname = ANY(:names)"),
                {"names": list(INDEXES)},
            )
        )


def test_upgrade_adds_and_downgrade_removes_the_indexes(migration_engine):
    config = alembic_config(migration_engine)
    command.upgrade(config, BEFORE)
    assert _indexes(migration_engine) == set()

    command.upgrade(config, AFTER)
    assert _indexes(migration_engine) == INDEXES

    command.downgrade(config, BEFORE)
    assert _indexes(migration_engine) == set()


def test_rerun_replaces_an_index_a_failed_build_left_invalid(migration_engine):
    """A CREATE INDEX CONCURRENTLY that fails leaves an INVALID index under the
    name and the revision unrecorded, so the upgrade runs again. That rerun must
    rebuild the index, not skip it because the name is taken."""
    config = alembic_config(migration_engine)
    command.upgrade(config, BEFORE)
    with migration_engine.begin() as connection:
        for name, table in TABLES.items():
            # Stand-ins for what a failed build leaves: the right name, the wrong
            # definition, marked invalid as Postgres marks an unfinished build.
            connection.execute(text(f"CREATE INDEX {name} ON {table} (id)"))
            connection.execute(
                text(
                    "UPDATE pg_index SET indisvalid = false WHERE indexrelid = :name ::regclass"
                ),
                {"name": name},
            )

    command.upgrade(config, AFTER)

    with migration_engine.begin() as connection:
        rows = connection.execute(
            text(
                "SELECT indexrelid::regclass::text, indisvalid, pg_get_indexdef(indexrelid) "
                "FROM pg_index WHERE indexrelid::regclass::text = ANY(:names)"
            ),
            {"names": list(INDEXES)},
        ).all()
    assert {name for name, _, _ in rows} == INDEXES
    for name, valid, definition in rows:
        assert valid, name
        assert "text_pattern_ops" in definition, name
