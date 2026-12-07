from __future__ import annotations

import sys
from pathlib import Path

from rdflib import BNode, Graph, Literal, URIRef
from rdflib.collection import Collection
from rdflib.namespace import DCTERMS, OWL, RDF, RDFS, SKOS

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.publish.exclusions import Exclusions  # noqa: E402
from src.publish.filters import apply_publish_filters  # noqa: E402
from src.publish.release import prepare_release_graph  # noqa: E402

EX = "http://example.com/"
P07 = "http://vocab.nerc.ac.uk/collection/P07/current/"


def u(name: str) -> URIRef:
    return URIRef(EX + name)


def test_exclusions_run_before_deprecated_strip_and_publish_filters_become_no_ops():
    graph = Graph()
    scheme = u("scheme")
    for name in ("dslr", "dep", "camera", "param", "cf"):
        graph.add((u(name), RDF.type, SKOS.Concept))
        graph.add((u(name), SKOS.inScheme, scheme))
    # a deprecated node between the excluded root and its descendant
    graph.add((u("dep"), SKOS.broader, u("dslr")))
    graph.add((u("dep"), OWL.deprecated, Literal(True)))
    graph.add((u("camera"), SKOS.broader, u("dep")))
    graph.add((u("param"), SKOS.broader, u("cf")))
    graph.add((u("param"), SKOS.broadMatch, URIRef("http://other.example/x")))
    graph.add((u("cf"), DCTERMS.source, URIRef(P07)))
    graph.add((u("dslr"), SKOS.topConceptOf, scheme))
    graph.add((u("param"), RDF.type, RDFS.Resource))

    rules = Exclusions(descendants_of=(EX + "dslr",), source=(P07,))
    result = prepare_release_graph(graph, kind="scheme", root=str(scheme), rules=rules)

    assert result.exclusions.descendants == 2  # dep and camera, found before dep was stripped
    assert (u("camera"), None, None) not in graph
    assert result.exclusions.source == 1
    assert (u("param"), SKOS.broader, None) not in graph
    assert (scheme, SKOS.hasTopConcept, u("dslr")) in graph
    assert (u("param"), RDF.type, RDFS.Resource) not in graph
    assert (None, SKOS.broadMatch, None) not in graph

    again = apply_publish_filters(graph)
    assert (again.deprecated_concepts_removed, again.broad_matches_removed, again.invalid_hierarchy_links_removed) == (0, 0, 0)


def test_collection_release_drops_items_only_in_deprecated_collections():
    graph = Graph()
    graph.add((u("root"), RDF.type, SKOS.Collection))
    graph.add((u("root"), SKOS.member, u("live")))
    graph.add((u("root"), SKOS.member, u("old")))
    graph.add((u("live"), RDF.type, SKOS.OrderedCollection))
    graph.add((u("old"), RDF.type, SKOS.Collection))
    graph.add((u("old"), OWL.deprecated, Literal(True)))
    graph.add((u("old"), SKOS.member, u("stranded")))
    graph.add((u("old"), SKOS.member, u("sub")))
    graph.add((u("sub"), RDF.type, SKOS.Collection))
    graph.add((u("sub"), SKOS.member, u("deep")))
    head = BNode()
    Collection(graph, head, [u("listed"), u("both")])
    graph.add((u("live"), SKOS.memberList, head))
    graph.add((u("old"), SKOS.member, u("both")))
    for name in ("stranded", "deep", "listed", "both"):
        graph.add((u(name), RDF.type, SKOS.Concept))
    graph.add((u("stranded"), SKOS.related, u("listed")))

    result = prepare_release_graph(graph, kind="collection", root=EX + "root")

    assert result.deprecated_removed == 1
    assert result.unreachable_removed == 3  # stranded, sub, deep
    for gone in ("old", "stranded", "sub", "deep"):
        assert (u(gone), None, None) not in graph and (None, None, u(gone)) not in graph
    assert [str(x) for x in graph.items(graph.value(u("live"), SKOS.memberList))] == [EX + "listed", EX + "both"]
    assert any("no longer reaches" in line for line in result.lines())


def test_scheme_release_keeps_concepts_outside_collections():
    graph = Graph()
    graph.add((u("scheme"), RDF.type, SKOS.ConceptScheme))
    graph.add((u("a"), RDF.type, SKOS.Concept))
    graph.add((u("a"), SKOS.topConceptOf, u("scheme")))
    result = prepare_release_graph(graph, kind="scheme", root=EX + "scheme")
    assert result.unreachable_removed == 0
    assert (u("a"), RDF.type, SKOS.Concept) in graph


def test_collection_release_does_not_add_has_top_concept():
    graph = Graph()
    graph.add((u("root"), RDF.type, SKOS.Collection))
    graph.add((u("root"), SKOS.member, u("value")))
    graph.add((u("value"), RDF.type, SKOS.Concept))
    graph.add((u("value"), SKOS.topConceptOf, u("scheme")))
    prepare_release_graph(graph, kind="collection", root=EX + "root")
    assert (u("scheme"), None, None) not in graph
