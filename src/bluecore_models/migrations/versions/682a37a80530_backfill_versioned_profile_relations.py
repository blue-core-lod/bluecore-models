"""Backfill profile_relations for versioned profile references

A profile names the profiles it nests with sinopia:hasResourceTemplateId, and
that reference is now usually a versioned profile URI,
{profile uri}/version/{versions.id} -- the version_uri bluecore_api hands out.
Until #246, neither saves nor the 20261001 backfill resolved that form: only a
plain profile URI recorded an edge, and re-saving a parent with versioned
references deleted the edges it had. Databases loaded since then (dev, after
the stage load) have profiles whose data nests others with no edges recorded.

This records one edge per versioned reference that names a stored version of
a stored profile, by the same rule as _resolve_child_ids: the version has to
belong to the profile the URI names, because versions.id is global.

Core SQL only, so no listener fires and no Version rows are written.

Revision ID: 682a37a80530
Revises: 61063b015817
Create Date: 2026-12-07 09:23:40.969105

"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "682a37a80530"
down_revision: str = "61063b015817"
branch_labels = None
depends_on = None

HAS_RESOURCE_TEMPLATE_ID = "http://sinopia.io/vocabulary/hasResourceTemplateId"

# The same shape as bluecore_models.models.profile.VERSION_URI, anchored.
VERSION_URI = "^(.+/profiles/[0-9a-f-]{36})/version/([0-9]+)$"


def upgrade() -> None:
    connection = op.get_bind()
    result = connection.execute(
        sa.text(
            """
            INSERT INTO profile_relations (parent_profile_id, child_profile_id)
            SELECT DISTINCT parent.id, child.id
            FROM resource_base parent
            JOIN profiles parent_p ON parent_p.id = parent.id
            CROSS JOIN LATERAL jsonb_path_query(
                parent.data, CAST(:path AS jsonpath)
            ) AS ref(value)
            CROSS JOIN LATERAL regexp_match(
                ref.value #>> '{}', :version_uri
            ) AS m(parts)
            JOIN resource_base child ON child.uri = m.parts[1]
            JOIN profiles child_p ON child_p.id = child.id
            JOIN versions v
              ON v.resource_id = child.id
             AND v.id = CAST(m.parts[2] AS bigint)
            WHERE parent.id <> child.id
            ON CONFLICT DO NOTHING
            """
        ),
        {
            "path": f'$.**."{HAS_RESOURCE_TEMPLATE_ID}"[*]."@id"',
            "version_uri": VERSION_URI,
        },
    )
    print(f"profile_relations: recorded {result.rowcount} versioned edge(s)")


def downgrade() -> None:
    """Leave the edges in place.

    They are what the models now derive from the stored data on every save, so
    removing them would only make the database disagree with itself until each
    parent was saved again. Nothing distinguishes the rows this added anyway.
    """
