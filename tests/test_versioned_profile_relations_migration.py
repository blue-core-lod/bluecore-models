"""The 682a37a80530 backfill, run for real against a clean database.

Seeds what saves before #246 left behind: profiles whose data nests others by
versioned URI, with no profile_relations rows for them.
"""

import json
import os
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from pytest_mock_resources import create_postgres_fixture
from sqlalchemy import text

from bluecore_models.namespaces import SINOPIA

BEFORE = "61063b015817"
AFTER = "682a37a80530"

BASE = "https://bcld.info/profiles"

migration_engine = create_postgres_fixture()


def profile_doc(at: str, nests: tuple[str, ...] = ()) -> list[dict]:
    doc: list[dict] = [{"@id": at, "@type": [f"{SINOPIA}ResourceTemplate"]}]
    for i, nested in enumerate(nests):
        doc.append(
            {
                "@id": f"_:attributes{i}",
                f"{SINOPIA}hasResourceTemplateId": [{"@id": nested}],
            }
        )
    return doc


def insert_profile(connection, nests: tuple[str, ...] = ()) -> tuple[int, str, int]:
    """A profile row and one version of it, without the ORM: (id, uri, version id)."""
    at = f"{BASE}/{uuid4()}"
    data = json.dumps(profile_doc(at, nests))
    row_id = connection.execute(
        text(
            "INSERT INTO resource_base (type, data, uri, uuid, created_at, updated_at)"
            " VALUES ('profiles', :data, :uri, gen_random_uuid(), now(), now())"
            " RETURNING id"
        ),
        {"data": data, "uri": at},
    ).scalar()
    connection.execute(text("INSERT INTO profiles (id) VALUES (:id)"), {"id": row_id})
    version_id = connection.execute(
        text(
            "INSERT INTO versions (resource_id, data, created_at)"
            " VALUES (:id, :data, now()) RETURNING id"
        ),
        {"id": row_id, "data": data},
    ).scalar()
    return row_id, at, version_id


def edges(engine) -> set[tuple[int, int]]:
    with engine.begin() as connection:
        return {
            (parent, child)
            for parent, child in connection.execute(
                text(
                    "SELECT parent_profile_id, child_profile_id FROM profile_relations"
                )
            )
        }


@pytest.fixture()
def migrated(migration_engine):
    os.environ["DATABASE_URL"] = migration_engine.url.render_as_string(
        hide_password=False
    )
    config = Config("alembic.ini")
    command.upgrade(config, BEFORE)

    with migration_engine.begin() as connection:
        child, child_uri, child_version = insert_profile(connection)
        other, _, other_version = insert_profile(connection)
        ids = {"child": child, "other": other}
        # Versioned reference to a stored version of the child.
        ids["parent"], _, _ = insert_profile(
            connection, (f"{child_uri}/version/{child_version}",)
        )
        # The child's URI with a version id that belongs to another profile.
        ids["mismatched"], _, _ = insert_profile(
            connection, (f"{child_uri}/version/{other_version}",)
        )
        # A version id that is not stored at all.
        ids["missing"], _, _ = insert_profile(
            connection, (f"{child_uri}/version/999999",)
        )
        # Plain and versioned references to the same child.
        ids["both"], _, _ = insert_profile(
            connection, (child_uri, f"{child_uri}/version/{child_version}")
        )
        # A profile naming its own version.
        looping, looping_uri, _ = insert_profile(connection)
        looping_version = connection.execute(
            text(
                "INSERT INTO versions (resource_id, data, created_at)"
                " VALUES (:id, '{}', now() + interval '1 second') RETURNING id"
            ),
            {"id": looping},
        ).scalar()
        connection.execute(
            text("UPDATE resource_base SET data = :data WHERE id = :id"),
            {
                "id": looping,
                "data": json.dumps(
                    profile_doc(
                        looping_uri, (f"{looping_uri}/version/{looping_version}",)
                    )
                ),
            },
        )
        ids["looping"] = looping
        versions = connection.execute(text("SELECT count(*) FROM versions")).scalar()
    return migration_engine, config, ids, versions


def test_upgrade_records_edges_for_versioned_references(migrated):
    engine, config, ids, _ = migrated
    assert edges(engine) == set()

    command.upgrade(config, AFTER)

    assert edges(engine) == {
        (ids["parent"], ids["child"]),
        (ids["both"], ids["child"]),
    }


def test_upgrade_writes_no_versions(migrated):
    engine, config, _, versions = migrated
    command.upgrade(config, AFTER)

    with engine.begin() as connection:
        assert (
            connection.execute(text("SELECT count(*) FROM versions")).scalar()
            == versions
        )


def test_rerunning_changes_nothing(migrated):
    engine, config, _, _ = migrated
    command.upgrade(config, AFTER)
    first = edges(engine)

    command.downgrade(config, BEFORE)
    assert edges(engine) == first

    command.upgrade(config, AFTER)
    assert edges(engine) == first
