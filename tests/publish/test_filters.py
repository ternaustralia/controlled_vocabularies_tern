from __future__ import annotations

import sys
from pathlib import Path

from rdflib import BNode, Graph, Literal, URIRef
from rdflib.collection import Collection
from rdflib.namespace import OWL, RDF, SKOS

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.publish.filters import (
    FilterResults,
    add_inverse_hierarchy,
    apply_publish_filters,
    remove_broad_matches,
    remove_deprecated_concepts,
    remove_invalid_hierarchy_links,
    remove_nodes,
)


def test_remove_deprecated_concepts_removes_subject_and_references():
    graph = Graph()
    active = URIRef("http://example.com/concept/active")
    deprecated = URIRef("http://example.com/concept/deprecated")
    scheme = URIRef("http://example.com/scheme")

    graph.add((active, SKOS.narrower, deprecated))
    graph.add((deprecated, SKOS.prefLabel, Literal("Deprecated")))
    graph.add((deprecated, OWL.deprecated, Literal(True)))
    graph.add((scheme, SKOS.hasTopConcept, deprecated))

    removed = remove_deprecated_concepts(graph)

    assert removed == 1
    assert list(graph.triples((deprecated, None, None))) == []
    assert list(graph.triples((None, None, deprecated))) == []


def test_remove_broad_matches_removes_triples_only():
    graph = Graph()
    concept = URIRef("http://example.com/concept")
    external = URIRef("http://external.example.com/concept")

    graph.add((concept, SKOS.prefLabel, Literal("Concept")))
    graph.add((concept, SKOS.broadMatch, external))
    graph.add((external, SKOS.prefLabel, Literal("External")))

    removed = remove_broad_matches(graph)

    assert removed == 1
    assert list(graph.triples((concept, SKOS.broadMatch, external))) == []
    assert list(graph.triples((external, None, None)))  # untouched triples remain


def test_remove_invalid_hierarchy_links_only_targets_without_type():
    graph = Graph()
    concept = URIRef("http://example.com/concept")
    valid_target = URIRef("http://example.com/valid")
    invalid_target = URIRef("http://example.com/invalid")

    graph.add((concept, RDF.type, SKOS.Concept))
    graph.add((valid_target, RDF.type, SKOS.Concept))

    graph.add((concept, SKOS.narrower, valid_target))
    graph.add((concept, SKOS.broader, invalid_target))

    removed = remove_invalid_hierarchy_links(graph)

    assert removed == 1
    assert list(graph.triples((concept, SKOS.broader, invalid_target))) == []
    assert list(graph.triples((concept, SKOS.narrower, valid_target)))


def test_apply_publish_filters_combines_results():
    graph = Graph()
    deprecated = URIRef("http://example.com/deprecated")
    graph.add((deprecated, OWL.deprecated, Literal(True)))
    graph.add((URIRef("http://example.com/a"), SKOS.broadMatch, URIRef("http://example.com/b")))
    graph.add((URIRef("http://example.com/a"), SKOS.broader, URIRef("http://example.com/missing")))

    results = apply_publish_filters(graph)

    assert isinstance(results, FilterResults)
    assert results.deprecated_concepts_removed == 1
    assert results.broad_matches_removed == 1
    assert results.invalid_hierarchy_links_removed == 1


def _ordered(graph: Graph, names: list[str]) -> tuple[URIRef, list[URIRef]]:
    col = URIRef("http://example.com/ordered")
    graph.add((col, RDF.type, SKOS.OrderedCollection))
    items = [URIRef(f"http://example.com/{n}") for n in names]
    for item in items:
        graph.add((item, RDF.type, SKOS.Concept))
    head = BNode()
    Collection(graph, head, items)
    graph.add((col, SKOS.memberList, head))
    return col, items


def _remaining(graph: Graph, col: URIRef) -> list[URIRef]:
    return list(graph.items(graph.value(col, SKOS.memberList)))


def test_deprecated_items_are_spliced_from_head_middle_and_tail():
    for position in (0, 2, 4):
        graph = Graph()
        col, items = _ordered(graph, ["a", "b", "c", "d", "e"])
        graph.add((items[position], OWL.deprecated, Literal(True)))

        assert remove_deprecated_concepts(graph) == 1
        expected = [item for i, item in enumerate(items) if i != position]
        assert _remaining(graph, col) == expected
        assert (None, RDF.first, items[position]) not in graph


def test_removing_every_item_leaves_an_empty_list():
    graph = Graph()
    col, items = _ordered(graph, ["a", "b"])
    remove_nodes(graph, items)
    assert graph.value(col, SKOS.memberList) == RDF.nil
    assert not list(graph.triples((None, RDF.first, None)))


def test_deprecated_ordered_collection_list_cells_are_removed():
    graph = Graph()
    col, _items = _ordered(graph, ["a", "b", "c"])
    graph.add((col, OWL.deprecated, Literal(True)))

    remove_deprecated_concepts(graph)

    assert (col, None, None) not in graph
    assert not list(graph.triples((None, RDF.first, None)))
    assert not list(graph.triples((None, RDF.rest, None)))


def test_add_inverse_hierarchy_adds_narrower_and_top_concepts():
    graph = Graph()
    scheme = URIRef("http://example.com/scheme")
    parent = URIRef("http://example.com/parent")
    child = URIRef("http://example.com/child")
    outside = URIRef("http://example.com/not-in-graph")
    for node in (parent, child):
        graph.add((node, RDF.type, SKOS.Concept))
    graph.add((child, SKOS.broader, parent))
    graph.add((child, SKOS.broader, outside))
    graph.add((parent, SKOS.topConceptOf, scheme))

    assert add_inverse_hierarchy(graph) == (1, 1)
    assert (parent, SKOS.narrower, child) in graph
    assert (outside, None, None) not in graph  # no stub resource created
    assert (scheme, SKOS.hasTopConcept, parent) in graph
    assert add_inverse_hierarchy(graph) == (0, 0)  # idempotent


def test_add_inverse_hierarchy_can_skip_top_concepts():
    graph = Graph()
    concept = URIRef("http://example.com/c")
    graph.add((concept, SKOS.topConceptOf, URIRef("http://example.com/scheme")))
    assert add_inverse_hierarchy(graph, top_concepts=False) == (0, 0)
    assert (None, SKOS.hasTopConcept, None) not in graph
