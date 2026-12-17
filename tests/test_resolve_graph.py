import inspect
from collections import Counter

import pytest
from policy_cases import CASES, PolicyCase, _record, ext_uri, minted, row
from rdflib import Graph, URIRef
from test_save_plan import _record_with_stub, _table_counts

from bluecore_models.bluecore_graph import (
    Action,
    BluecoreGraph,
    BluecoreGraphError,
    Ingest,
    Resolution,
    resolve_graph,
    save_graph,
)
from bluecore_models.bluecore_graph.policy import _mode
from bluecore_models.models import Work
from bluecore_models.namespaces import BF


def _decisions(resolution: Resolution) -> Counter:
    """Each resource's kind, source, role and action, which minting can't change."""
    return Counter(
        (
            entry.kind,
            str(entry.original),
            entry.role,
            resolution.actions[str(entry.subject)],
        )
        for entries in resolution.entries.values()
        for entry in entries
        if str(entry.subject) in resolution.actions
    )


def _saves(case: PolicyCase, pg_session, monkeypatch) -> list[tuple[Counter, Counter]]:
    """
    Run the case, resolving each save's payload with resolve_graph just before
    the save, with the same arguments. Return what each predicted and did.
    """
    compared: list[tuple[Counter, Counter]] = []
    init, save = BluecoreGraph.__init__, BluecoreGraph.save

    def recording_init(
        self,
        graph,
        namespace="https://bcld.info/",
        source=None,
        record_derived_from=True,
    ):
        init(self, graph, namespace, source, record_derived_from)
        self._payload = (graph, namespace, source)

    def predicting_save(self, *args, **kwargs):
        graph, namespace, source = self._payload
        bound = inspect.signature(save).bind(self, *args, **kwargs)
        bound.apply_defaults()
        given = bound.arguments
        predicted = resolve_graph(
            given["session_maker"],
            graph,
            namespace,
            primary_class=given["primary_class"],
            update_other_resources=given["update_other_resources"],
            replace=given["replace"],
            source=source,
        )
        try:
            return save(self, *args, **kwargs)
        finally:
            if self.resolution is not None:
                compared.append((_decisions(predicted), _decisions(self.resolution)))

    monkeypatch.setattr(BluecoreGraph, "__init__", recording_init)
    monkeypatch.setattr(BluecoreGraph, "save", predicting_save)
    case.run(pg_session)
    return compared


@pytest.mark.parametrize("case", CASES, ids=[c.id for c in CASES])
def test_resolve_graph_predicts_what_the_save_does(case, pg_session, monkeypatch):
    compared = _saves(case, pg_session, monkeypatch)

    # every case saves through BluecoreGraph, so none goes unchecked
    assert compared
    for predicted, done in compared:
        assert predicted == done


def test_resolve_graph_writes_nothing(pg_session):
    work = URIRef(ext_uri("works"))
    save_graph(pg_session, _record_with_stub(work))
    before = _table_counts(pg_session)

    resolution = resolve_graph(pg_session, _record_with_stub(work))

    assert _table_counts(pg_session) == before
    # the rows it read are still readable once its session has closed
    assert resolution.stored
    assert all(stored.data is not None for stored in resolution.stored.values())
    assert set(resolution.actions.values()) >= {Action.INSERT, Action.KEEP}


def test_resolve_graph_leaves_the_callers_graph_alone(pg_session):
    g = _record_with_stub()
    before = set(g)

    resolve_graph(pg_session, g)

    assert set(g) == before


def test_resolve_graph_checks_the_namespace_as_a_save_does(pg_session):
    with pytest.raises(TypeError, match="cannot be None"):
        resolve_graph(pg_session, Graph(), namespace=None)
    with pytest.raises(BluecoreGraphError, match="must be a URL"):
        resolve_graph(pg_session, Graph(), namespace="example.edu")

    resolution = resolve_graph(pg_session, _record_with_stub(), "https://example.edu")

    minted_uris = [
        str(entry.subject)
        for entries in resolution.entries.values()
        for entry in entries
        if entry.minted
    ]
    assert minted_uris
    assert all(uri.startswith("https://example.edu/") for uri in minted_uris)


def test_save_graph_replaces_when_asked(pg_session):
    source = ext_uri("works")
    uri = minted(save_graph(pg_session, _record(source, "FIRST LOAD")), source)

    save_graph(pg_session, _record(source, "CORRECTED"), replace=True)

    with pg_session() as session:
        data = str(row(session, Work, uri).data)
    assert "CORRECTED" in data and "FIRST LOAD" not in data


def test_save_graph_keeps_what_it_matches_by_default(pg_session):
    source = ext_uri("works")
    uri = minted(save_graph(pg_session, _record(source, "FIRST LOAD")), source)

    save_graph(pg_session, _record(source, "CORRECTED"))

    with pg_session() as session:
        data = str(row(session, Work, uri).data)
    assert "FIRST LOAD" in data and "CORRECTED" not in data


@pytest.mark.parametrize(
    "call",
    [
        lambda s, g: save_graph(s, g, primary_class=BF.Work, replace=True),
        lambda s, g: BluecoreGraph(g).save(s, primary_class=BF.Work, replace=True),
        lambda s, g: resolve_graph(s, g, primary_class=BF.Work, replace=True),
    ],
    ids=["save_graph", "BluecoreGraph.save", "resolve_graph"],
)
def test_a_write_cannot_replace(call, pg_session):
    before = _table_counts(pg_session)

    with pytest.raises(BluecoreGraphError, match="replace"):
        call(pg_session, _record_with_stub())

    assert _table_counts(pg_session) == before


def test_a_refused_save_leaves_the_bluecore_graph_able_to_save(pg_session):
    bg = BluecoreGraph(_record_with_stub())
    with pytest.raises(BluecoreGraphError, match="replace"):
        bg.save(pg_session, primary_class=BF.Work, replace=True)
    before = _table_counts(pg_session)

    bg.save(pg_session)

    assert _table_counts(pg_session)["resource_base"] > before["resource_base"]
    assert set(bg.resolution.actions.values()) == {Action.INSERT}


def test_mode_passes_replace_to_an_ingest():
    assert _mode(None, False, replace=True) == Ingest(update_others=False, replace=True)
    assert _mode(None, True) == Ingest(update_others=True)
    with pytest.raises(BluecoreGraphError, match="replace"):
        _mode(BF.Work, True, replace=True)


def test_a_bluecore_graph_has_no_resolution_before_it_saves(pg_session):
    bg = BluecoreGraph(_record_with_stub())
    assert bg.resolution is None

    bg.save(pg_session)

    assert bg.resolution is not None
    assert set(bg.resolution.actions.values()) == {Action.INSERT}
