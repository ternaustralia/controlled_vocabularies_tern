from __future__ import annotations

import sys
from pathlib import Path

from rdflib import Graph, URIRef
from rdflib.namespace import SKOS

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.ingest import pull_skos_collection as pull  # noqa: E402

ROOT = "http://example.com/root"
CHILD = "http://example.com/child"
CUT = "http://example.com/cut"
GRANDCHILD = "http://example.com/grandchild"

TURTLE = """
@prefix skos: <http://www.w3.org/2004/02/skos/core#> .
<http://example.com/root> a skos:Collection ; skos:prefLabel "Root" ;
    skos:member <http://example.com/child> .
<http://example.com/child> a skos:OrderedCollection ; skos:prefLabel "Child" ;
    skos:memberList ( <http://example.com/a> <http://example.com/b> <http://example.com/c>
                      <http://example.com/d> <http://example.com/e> <http://example.com/f>
                      <http://example.com/g> ) .
"""

TREE = {ROOT: [CHILD, CUT], CHILD: [GRANDCHILD], CUT: [], GRANDCHILD: []}


class FakeResponse:
    def __init__(self, *, json_data=None, text=""):
        self._json = json_data
        self.text = text

    def raise_for_status(self):
        return None

    def json(self):
        return self._json


def _fake_post(calls):
    def fake(endpoint, data, headers, timeout):
        calls.append(data)
        query = data["query"]
        if query.lstrip().upper().startswith("PREFIX") and "SELECT DISTINCT ?child" in query:
            parents = [iri for iri in TREE if f"<{iri}>" in query.split("VALUES ?parent", 1)[1].split("}", 1)[0]]
            kids = [kid for parent in parents for kid in TREE[parent]]
            return FakeResponse(json_data={"results": {"bindings": [{"child": {"value": k}} for k in kids]}})
        return FakeResponse(text=TURTLE)

    return fake


def test_every_request_sends_infer_false(monkeypatch):
    calls = []
    monkeypatch.setattr(pull.requests, "post", _fake_post(calls))
    found = pull.discover_collections("http://endpoint", ROOT, max_depth=3)
    pull.fetch_collections("http://endpoint", found, "text/turtle")
    assert calls and all(call["infer"] == "false" for call in calls)


def test_discovery_respects_max_depth_and_exclusions(monkeypatch):
    monkeypatch.setattr(pull.requests, "post", _fake_post([]))
    assert pull.discover_collections("http://e", ROOT, max_depth=0) == {ROOT}
    assert pull.discover_collections("http://e", ROOT, max_depth=1) == {ROOT, CHILD, CUT}
    assert pull.discover_collections("http://e", ROOT, max_depth=3) == {ROOT, CHILD, CUT, GRANDCHILD}
    assert pull.discover_collections("http://e", ROOT, max_depth=3, exclude={CUT}) == {
        ROOT,
        CHILD,
        GRANDCHILD,
    }


def test_single_construct_keeps_full_ordered_list(monkeypatch):
    calls = []
    monkeypatch.setattr(pull.requests, "post", _fake_post(calls))
    graph = pull.fetch_collections("http://e", {ROOT, CHILD}, "text/turtle")
    assert len(calls) == 1
    heads = list(graph.objects(URIRef(CHILD), SKOS.memberList))
    assert len(heads) == 1
    items = [str(item).rsplit("/", 1)[-1] for item in graph.items(heads[0])]
    assert items == list("abcdefg")


def test_fetch_query_walks_every_cell_and_skips_rdf_nil():
    query = pull.FETCH_QUERY_TEMPLATE.substitute(collections="<x>")
    assert "skos:memberList/rdf:rest* ?node" in query
    assert "FILTER(?node != rdf:nil)" in query
