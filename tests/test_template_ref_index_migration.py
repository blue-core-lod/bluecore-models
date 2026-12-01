"""The 61063b015817 migration, run for real: upgrading adds the template_ref
indexes on resource_base and versions, and downgrading removes them."""

import os

from alembic import command
from alembic.config import Config
from pytest_mock_resources import create_postgres_fixture
from sqlalchemy import text

BEFORE = "20261104"
AFTER = "61063b015817"
INDEXES = {"index_resource_base_on_template_ref", "index_versions_on_template_ref"}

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
