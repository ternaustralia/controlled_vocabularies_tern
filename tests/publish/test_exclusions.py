from __future__ import annotations

import sys
from pathlib import Path

import pytest
from rdflib import BNode, Graph, Literal, URIRef
from rdflib.collection import Collection
from rdflib.namespace import DCTERMS, RDF, SKOS

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.publish.exclusions import Exclusions, apply_exclusions  # noqa: E402

EX = "http://example.com/"


def u(name: str) -> URIRef:
    return URIRef(EX + name)


def _concept(graph: Graph, name: str, *, broader: str | None = None, source: str | None = None) -> URIRef:
    node = u(name)
    graph.add((node, RDF.type, SKOS.Concept))
    graph.add((node, SKOS.prefLabel, Literal(name)))
    graph.add((node, SKOS.inScheme, u("scheme")))
    if broader:
        graph.add((node, SKOS.broader, u(broader)))
    if source:
        graph.add((node, DCTERMS.source, URIRef(source)))
    return node


def test_from_config_rejects_unknown_keys():
    with pytest.raises(ValueError):
        Exclusions.from_config({"member": ["x"]})


def test_from_config_accepts_single_string_and_strips():
    rules = Exclusions.from_config({"concepts": " http://example.com/a "})
    assert rules.concepts == ("http://example.com/a",)
    assert Exclusions.from_config(None).is_empty()


def test_descendants_of_drops_subtree_but_keeps_node():
    graph = Graph()
    _concept(graph, "dslr")
    _concept(graph, "camera1", broader="dslr")
    _concept(graph, "lens", broader="camera1")
    graph.add((u("dslr"), SKOS.narrower, u("camera2")))
    _concept(graph, "camera2")
    _concept(graph, "other")

    result = apply_exclusions(graph, Exclusions(descendants_of=(EX + "dslr",)))

    assert result.descendants == 3
    for gone in ("camera1", "lens", "camera2"):
        assert (u(gone), None, None) not in graph
        assert (None, None, u(gone)) not in graph
    assert (u("dslr"), SKOS.prefLabel, Literal("dslr")) in graph
    assert (u("other"), RDF.type, SKOS.Concept) in graph


def test_source_exclusion_removes_concepts_and_dangling_links():
    graph = Graph()
    p07 = "http://vocab.nerc.ac.uk/collection/P07/current/"
    _concept(graph, "cf_wind", source=p07)
    _concept(graph, "tern_component", broader="cf_wind")
    graph.add((u("scheme"), SKOS.hasTopConcept, u("cf_wind")))

    result = apply_exclusions(graph, Exclusions(source=(p07,)))

    assert result.source == 1
    assert (u("cf_wind"), None, None) not in graph
    assert (u("tern_component"), SKOS.broader, None) not in graph  # dangling link removed
    assert (u("tern_component"), SKOS.prefLabel, Literal("tern_component")) in graph  # orphan kept
    assert (u("scheme"), SKOS.hasTopConcept, None) not in graph


def test_concepts_and_collections_are_dropped():
    graph = Graph()
    _concept(graph, "keep")
    _concept(graph, "drop")
    graph.add((u("cameras"), RDF.type, SKOS.Collection))
    graph.add((u("cameras"), SKOS.member, u("keep")))

    result = apply_exclusions(
        graph, Exclusions(concepts=(EX + "drop",), collections=(EX + "cameras",))
    )

    assert (result.concepts, result.collections) == (1, 1)
    assert (u("drop"), None, None) not in graph
    assert (u("cameras"), None, None) not in graph
    assert (u("keep"), RDF.type, SKOS.Concept) in graph


def test_members_cut_prunes_only_what_is_reachable_through_cut_collection():
    graph = Graph()
    root, kept_col, cut_col = u("root"), u("kept"), u("asls")
    for col in (root, kept_col, cut_col):
        graph.add((col, RDF.type, SKOS.Collection))
    graph.add((root, SKOS.member, kept_col))
    graph.add((root, SKOS.member, cut_col))
    shared = _concept(graph, "shared")
    only_cut = _concept(graph, "only_cut")
    graph.add((kept_col, SKOS.member, shared))
    graph.add((cut_col, SKOS.member, shared))
    graph.add((cut_col, SKOS.member, only_cut))

    result = apply_exclusions(graph, Exclusions(members=(str(cut_col),)), root=str(root))

    assert result.members == 1
    assert (cut_col, None, None) not in graph
    assert (root, SKOS.member, cut_col) not in graph
    assert (only_cut, None, None) not in graph
    assert (kept_col, SKOS.member, shared) in graph


def test_concept_in_ordered_list_is_spliced_not_broken():
    graph = Graph()
    col = u("ordered")
    graph.add((col, RDF.type, SKOS.OrderedCollection))
    items = [_concept(graph, name) for name in ("a", "b", "c")]
    head = BNode()
    Collection(graph, head, items)
    graph.add((col, SKOS.memberList, head))

    apply_exclusions(graph, Exclusions(concepts=(EX + "b",)))

    remaining = list(graph.items(graph.value(col, SKOS.memberList)))
    assert remaining == [u("a"), u("c")]
