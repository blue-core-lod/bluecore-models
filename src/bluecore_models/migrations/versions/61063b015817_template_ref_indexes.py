"""Template Ref indexes

Revision ID: 61063b015817
Revises: 20261104
Create Date: 2026-12-01 09:57:48.794452

Deleting a profile first checks that nothing still uses it, including any
Hub, Work or Instance, now or in an earlier version, made with it. Without an
index that means reading every record and every version. These index the
record's hasResourceTemplate @id, the same expression as template_ref() in
bluecore_models.models.resource, with text_pattern_ops so they serve both
equality and the "<profile>/version/" prefix LIKE. Partial, since only records
name a template.

Both are built CONCURRENTLY so that loads can keep writing while they are
created; on a large versions table that takes a while. Each is dropped first,
since a failed concurrent build leaves an INVALID index that a rerun would
otherwise keep.
"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "61063b015817"
down_revision: str | None = "20261104"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# Spelled exactly as SQLAlchemy compiles template_ref(): Postgres only uses an
# expression index when the query's expression matches it.
TEMPLATE_REF = (
    "((data['http://sinopia.io/vocabulary/hasResourceTemplate'][0]) ->> '@id')"
)

INDEXES = {
    "index_resource_base_on_template_ref": "resource_base",
    "index_versions_on_template_ref": "versions",
}


def upgrade() -> None:
    with op.get_context().autocommit_block():
        for name, table in INDEXES.items():
            # A CREATE INDEX CONCURRENTLY that fails leaves an INVALID index
            # under this name, and the revision unrecorded. Dropping first makes
            # the rerun rebuild it, where IF NOT EXISTS would skip it silently.
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
            op.execute(
                f"CREATE INDEX CONCURRENTLY {name} "
                f"ON {table} ({TEMPLATE_REF} text_pattern_ops) "
                f"WHERE {TEMPLATE_REF} IS NOT NULL"
            )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        for name in INDEXES:
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
