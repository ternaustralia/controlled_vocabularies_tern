"""Pass/fail fixtures for the predicate allow-list, orphan-concept and parameter unit shapes."""

from __future__ import annotations

from pathlib import Path

import pytest
from rdflib import Graph, Namespace
from rdflib.namespace import SH

pyshacl = pytest.importorskip("pyshacl")

SHAPES = Path(__file__).resolve().parents[2] / "shapes"
PREFIXES = """
@prefix skos: <http://www.w3.org/2004/02/skos/core#> .
@prefix dcterms: <http://purl.org/dc/terms/> .
@prefix tern: <https://w3id.org/tern/ontologies/tern/> .
@prefix unit: <http://qudt.org/vocab/unit/> .
@prefix ex: <http://example.com/> .
"""


def _results(shape_file: str, data: str) -> list[tuple[str, str]]:
    shapes = Graph().parse(SHAPES / shape_file)
    graph = Graph().parse(data=PREFIXES + data, format="turtle")
    _conforms, report, _text = pyshacl.validate(graph, shacl_graph=shapes)
    return [
        (str(report.value(r, SH.resultSeverity)).rsplit("#", 1)[-1], str(report.value(r, SH.resultPath)))
        for r in report.subjects(SH.focusNode, None)
    ]


def test_allow_list_warns_on_typo_predicates_only():
    results = _results(
        "predicate-allowlist.ttl",
        """
        ex:a a skos:Concept ; skos:prefLabel "a" ; dcterms:sources "x" ; skos:defintion "y" ;
            dcterms:source "ok" ; skos:definition "ok" ; tern:unit unit:PERCENT ;
            <http://schema.org/model> "anything" .
        """,
    )
    assert sorted(results) == [
        ("Warning", "http://purl.org/dc/terms/sources"),
        ("Warning", "http://www.w3.org/2004/02/skos/core#defintion"),
    ]


def test_orphan_concept_is_a_warning_in_collection_baseline():
    results = _results(
        "collection-basics.ttl",
        """
        ex:col a skos:Collection ; skos:prefLabel "c" ; skos:member ex:in .
        ex:in a skos:Concept ; skos:prefLabel "in" ; skos:definition "d" .
        ex:orphan a skos:Concept ; skos:prefLabel "orphan" ; skos:definition "d" .
        """,
    )
    assert [severity for severity, _ in results] == ["Warning"]


def test_parameter_units_allow_two_iris_but_not_literals():
    ok = _results(
        "parameter_type_shapes.ttl",
        'ex:p a skos:Concept ; dcterms:source "s" ; tern:unit unit:PERCENT, unit:MilliGM-PER-KiloGM .',
    )
    assert ok == []
    bad = _results(
        "parameter_type_shapes.ttl", 'ex:p a skos:Concept ; dcterms:source "s" ; tern:unit "mg/kg" .'
    )
    assert bad == [("Violation", "https://w3id.org/tern/ontologies/tern/unit")]
