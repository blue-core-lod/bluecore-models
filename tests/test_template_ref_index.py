"""The template_ref indexes on resource_base and versions, and the expression
they are built on."""

import pytest
from sqlalchemy import Select, select, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session, sessionmaker

from bluecore_models.models import ResourceBase, Version, Work
from bluecore_models.models.resource import HAS_RESOURCE_TEMPLATE, template_ref

PROFILE = "https://bcld.info/profiles/00000000-0000-0000-0000-000000000001"
BF_WORK = "http://id.loc.gov/ontologies/bibframe/Work"

INDEXES = {
    "index_resource_base_on_template_ref": ResourceBase,
    "index_versions_on_template_ref": Version,
}


def _plan(session: Session, stmt: Select) -> str:
    """EXPLAIN the statement as the driver sends it, bound parameters and all.

    Compiling with literal values would test a query nobody runs: the API binds
    the profile URI as a parameter, and the planner has to match the index
    expression with it bound.
    """
    compiled = stmt.compile(dialect=postgresql.psycopg.dialect())
    # The test tables hold a handful of rows, so a sequential scan is always
    # cheapest; turning it off asks whether the index can serve the query at all.
    session.execute(text("SET LOCAL enable_seqscan = off"))
    rows = session.connection().exec_driver_sql(f"EXPLAIN {compiled}", compiled.params)
    return "\n".join(row[0] for row in rows)


def test_template_ref_reads_the_template_id(pg_session: sessionmaker[Session]):
    with pg_session() as session:
        # Typed and identified as a real record is, since framing drops a node
        # that is not a bf:Work. What survives is the shape template_ref reads.
        made_with = Work(
            uri="https://bcld.info/works/made-with",
            data={
                "@id": "https://bcld.info/works/made-with",
                "@type": [BF_WORK],
                HAS_RESOURCE_TEMPLATE: [{"@id": PROFILE}],
            },
        )
        made_without = Work(
            uri="https://bcld.info/works/made-without",
            data={"@id": "https://bcld.info/works/made-without", "@type": [BF_WORK]},
        )
        session.add_all([made_with, made_without])
        session.flush()

        refs: dict[str, str | None] = dict(
            session.execute(
                select(Work.uri, template_ref(Work.data)).where(
                    Work.uri.in_([made_with.uri, made_without.uri])
                )
            ).all()
        )

    assert refs == {made_with.uri: PROFILE, made_without.uri: None}


@pytest.mark.parametrize("name,model", INDEXES.items())
@pytest.mark.parametrize(
    "lookup",
    [
        pytest.param(lambda ref: ref == PROFILE, id="plain"),
        pytest.param(
            lambda ref: ref.startswith(f"{PROFILE}/version/", autoescape=True),
            id="version",
        ),
    ],
)
def test_lookup_uses_the_index(pg_session: sessionmaker[Session], name, model, lookup):
    with pg_session() as session:
        stmt = select(model.id).where(lookup(template_ref(model.data)))
        assert name in _plan(session, stmt)


@pytest.mark.parametrize("name,model", INDEXES.items())
def test_index_is_partial_with_pattern_ops(
    pg_session: sessionmaker[Session], name, model
):
    with pg_session() as session:
        definition = session.execute(
            text("SELECT indexdef FROM pg_indexes WHERE indexname = :name"),
            {"name": name},
        ).scalar_one()

    assert f"ON public.{model.__tablename__} " in definition
    assert "text_pattern_ops" in definition
    assert "IS NOT NULL" in definition
