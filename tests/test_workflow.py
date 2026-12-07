"""Tests for workflow helpers."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import OWL, SKOS

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import workflow  # noqa: E402
from validation.export_validation_report import load_violations  # noqa: E402
from workflow import WorkflowError, strip_deprecated_concepts_from_snapshot  # noqa: E402


def _write_graph(graph: Graph, destination: Path) -> None:
    serialized = graph.serialize(format="turtle")
    destination.write_text(serialized, encoding="utf-8")


def test_strip_deprecated_concepts_updates_snapshot(tmp_path: Path) -> None:
    snapshot = tmp_path / "scheme.ttl"
    graph = Graph()
    scheme = URIRef("http://example.com/scheme")
    deprecated = URIRef("http://example.com/concept/deprecated")
    active = URIRef("http://example.com/concept/active")

    graph.add((scheme, SKOS.prefLabel, Literal("Example Scheme")))
    graph.add((scheme, SKOS.hasTopConcept, deprecated))
    graph.add((deprecated, SKOS.inScheme, scheme))
    graph.add((deprecated, SKOS.prefLabel, Literal("Deprecated Concept")))
    graph.add((deprecated, OWL.deprecated, Literal(True)))
    graph.add((active, SKOS.inScheme, scheme))
    graph.add((active, SKOS.prefLabel, Literal("Active Concept", lang="en")))

    _write_graph(graph, snapshot)

    removed = strip_deprecated_concepts_from_snapshot(snapshot)

    assert removed == 1

    updated = Graph()
    updated.parse(str(snapshot))
    assert list(updated.triples((deprecated, None, None))) == []
    assert list(updated.triples((None, None, deprecated))) == []
    assert (active, SKOS.prefLabel, Literal("Active Concept", lang="en")) in updated


def test_strip_deprecated_concepts_raises_for_invalid_snapshot(tmp_path: Path) -> None:
    snapshot = tmp_path / "broken.ttl"
    snapshot.write_text("this is not valid turtle", encoding="utf-8")

    with pytest.raises(WorkflowError):
        strip_deprecated_concepts_from_snapshot(snapshot)


def test_run_pyshacl_merges_all_validators_into_one_shapes_file(tmp_path, monkeypatch):
    first = tmp_path / "a.ttl"
    second = tmp_path / "b.ttl"
    first.write_text("<http://example.com/A> a <http://www.w3.org/ns/shacl#NodeShape> .")
    second.write_text("<http://example.com/B> a <http://www.w3.org/ns/shacl#NodeShape> .")
    seen = {}

    def fake_run(cmd, capture_output, text):
        seen["cmd"] = cmd
        shapes = Graph().parse(cmd[cmd.index("-s") + 1])
        seen["subjects"] = {str(s) for s in shapes.subjects()}

        class Done:
            returncode = 0
            stderr = stdout = ""

        return Done()

    monkeypatch.setattr(workflow.subprocess, "run", fake_run)
    workflow._run_pyshacl(tmp_path / "data.ttl", [first, second], "pyshacl", "")
    assert seen["cmd"].count("-s") == 1  # pyshacl keeps only the last -s
    assert seen["subjects"] == {"http://example.com/A", "http://example.com/B"}


def test_load_violations_reads_severity(tmp_path):
    report = tmp_path / "report.jsonld"
    g = Graph()
    g.parse(
        data="""
        @prefix sh: <http://www.w3.org/ns/shacl#> .
        [] a sh:ValidationResult ; sh:focusNode <http://example.com/w> ;
           sh:resultMessage "warn" ; sh:resultSeverity sh:Warning .
        [] a sh:ValidationResult ; sh:focusNode <http://example.com/v> ;
           sh:resultMessage "viol" ; sh:resultSeverity sh:Violation .
        """,
        format="turtle",
    )
    g.serialize(report, format="json-ld")
    rows = load_violations(report)
    assert [row[3] for row in rows] == ["Violation", "Warning"]


def test_publish_dry_run_reads_ids_from_registry(tmp_path, capsys):
    snapshot = tmp_path / "vocab.ttl"
    snapshot.write_text(
        "<http://example.com/c> a <http://www.w3.org/2004/02/skos/core#Concept> .", encoding="utf-8"
    )
    config = tmp_path / "schemes.yaml"
    config.write_text(
        """schemes:
  - id: "http://example.com/scheme"
    name: "Example"
    endpoint: "http://example.com/sparql"
    concept_scheme: "http://example.com/scheme"
    rva: {demo_id: "11", prod_id: "", web_page_url: "http://example.com/scheme"}
"""
    )
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "http://example.com/scheme": {
                    "name": "Example",
                    "kind": "scheme",
                    "config": str(config),
                    "snapshot": str(snapshot),
                    "pulled": "2026-11-26T14:00:00+10:00",
                    "counts": {"concepts": 1},
                    "validation": {},
                }
            }
        )
    )
    status = workflow.main(
        ["publish", "--manifest", str(manifest), "--environment", "test", "--all", "--dry-run", "--note", "Nov"]
    )
    out = capsys.readouterr().out
    assert status == 0
    assert "Record 11, version '2026-11-26'" in out
    assert "Note: Nov" in out

    # prod has no ID yet: the entry fails, nothing is sent
    assert (
        workflow.main(
            ["publish", "--manifest", str(manifest), "--environment", "prod", "--only", "Example", "--dry-run"]
        )
        == 1
    )
    # neither --only nor --all: refused
    assert workflow.main(["publish", "--manifest", str(manifest), "--environment", "test", "--dry-run"]) == 1


def test_publish_refuses_a_file_changed_after_validation(tmp_path):
    snapshot = tmp_path / "vocab.ttl"
    snapshot.write_text("<http://example.com/c> <http://example.com/p> <http://example.com/o> .")
    config = tmp_path / "schemes.yaml"
    config.write_text(
        """schemes:
  - id: "http://example.com/scheme"
    name: "Example"
    endpoint: "http://example.com/sparql"
    concept_scheme: "http://example.com/scheme"
    rva: {demo_id: "11"}
"""
    )
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "http://example.com/scheme": {
                    "name": "Example",
                    "kind": "scheme",
                    "config": str(config),
                    "snapshot": str(snapshot),
                    "pulled": "2026-11-26T14:00:00+10:00",
                    "sha256": "0" * 64,
                }
            }
        )
    )
    args = ["publish", "--manifest", str(manifest), "--environment", "test", "--all", "--dry-run"]
    assert workflow.main(args) == 1
