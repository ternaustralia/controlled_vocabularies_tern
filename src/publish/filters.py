"""Utility functions to clean vocab graphs before publication."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from rdflib import Graph
from rdflib.namespace import OWL, RDF, SKOS
from rdflib.term import BNode, Literal, Node, URIRef


@dataclass(frozen=True)
class FilterResults:
    deprecated_concepts_removed: int = 0
    broad_matches_removed: int = 0
    invalid_hierarchy_links_removed: int = 0


def _literal_is_true(values: Iterable[object]) -> bool:
    for value in values:
        if isinstance(value, Literal):
            python_value = value.toPython()
            if isinstance(python_value, bool) and python_value:
                return True
    return False


def _list_cells(graph: Graph, head: Node) -> list[Node]:
    """Return the blank-node cells of an RDF list, in order (cycle safe)."""

    cells: list[Node] = []
    seen: set[Node] = set()
    node = head
    while isinstance(node, BNode) and node not in seen:
        seen.add(node)
        cells.append(node)
        node = graph.value(node, RDF.rest)
    return cells


def _splice_list_cell(graph: Graph, cell: Node) -> None:
    """Remove one cell from an RDF list, keeping the rest of the list intact."""

    rest = graph.value(cell, RDF.rest) or RDF.nil
    for subject, predicate in list(graph.subject_predicates(cell)):
        graph.remove((subject, predicate, cell))
        graph.add((subject, predicate, rest))
    graph.remove((cell, None, None))


def remove_nodes(graph: Graph, nodes: Iterable[Node]) -> int:
    """Remove ``nodes`` and every triple that references them.

    List cells that point to a removed node are spliced out, so ordered lists
    stay intact. Returns the number of nodes that were in the graph.
    """

    targets = {node for node in nodes if (node, None, None) in graph or (None, None, node) in graph}
    if not targets:
        return 0

    for node in targets:
        for cell in list(graph.subjects(RDF.first, node)):
            if isinstance(cell, BNode):
                _splice_list_cell(graph, cell)
        for head in list(graph.objects(node, SKOS.memberList)):
            for cell in _list_cells(graph, head):
                graph.remove((cell, None, None))

    for node in targets:
        graph.remove((node, None, None))
        graph.remove((None, None, node))

    return len(targets)


def find_deprecated(graph: Graph) -> set[Node]:
    return {
        subject
        for subject in set(graph.subjects(OWL.deprecated, None))
        if _literal_is_true(graph.objects(subject, OWL.deprecated))
    }


def remove_deprecated_concepts(graph: Graph) -> int:
    """Remove deprecated concepts and collections, and references to them."""

    deprecated = find_deprecated(graph)
    if not deprecated:
        return 0
    remove_nodes(graph, deprecated)
    return len(deprecated)


def add_inverse_hierarchy(graph: Graph, *, top_concepts: bool = True) -> tuple[int, int]:
    """Add ``skos:narrower`` and ``skos:hasTopConcept`` from their asserted inverses.

    Pulls use ``infer=false``, so the inverses are not in the data. ``narrower``
    is only added when the parent is a concept in the graph.
    Returns ``(narrower_added, top_added)``.
    """

    concepts = set(graph.subjects(RDF.type, SKOS.Concept))
    narrower_added = 0
    for child, parent in list(graph.subject_objects(SKOS.broader)):
        if parent in concepts and (parent, SKOS.narrower, child) not in graph:
            graph.add((parent, SKOS.narrower, child))
            narrower_added += 1

    top_added = 0
    if not top_concepts:
        return narrower_added, top_added
    for concept, scheme in list(graph.subject_objects(SKOS.topConceptOf)):
        if isinstance(scheme, URIRef) and (scheme, SKOS.hasTopConcept, concept) not in graph:
            graph.add((scheme, SKOS.hasTopConcept, concept))
            top_added += 1
    return narrower_added, top_added


def remove_broad_matches(graph: Graph) -> int:
    """Remove all skos:broadMatch triples."""

    triples = list(graph.triples((None, SKOS.broadMatch, None)))
    for triple in triples:
        graph.remove(triple)
    return len(triples)


def remove_invalid_hierarchy_links(graph: Graph) -> int:
    """Remove skos:broader/narrower triples whose object is not a skos:Concept."""

    concept_nodes = {subject for subject in graph.subjects(RDF.type, SKOS.Concept)}
    removed = 0
    for predicate in (SKOS.broader, SKOS.narrower):
        for triple in list(graph.triples((None, predicate, None))):
            if triple[2] not in concept_nodes:
                graph.remove(triple)
                removed += 1
    return removed


def apply_publish_filters(graph: Graph) -> FilterResults:
    """Apply all publish-time filters and return their impact summary."""

    deprecated_removed = remove_deprecated_concepts(graph)
    broad_removed = remove_broad_matches(graph)
    hierarchy_removed = remove_invalid_hierarchy_links(graph)

    return FilterResults(
        deprecated_concepts_removed=deprecated_removed,
        broad_matches_removed=broad_removed,
        invalid_hierarchy_links_removed=hierarchy_removed,
    )
