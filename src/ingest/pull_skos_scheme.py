#!/usr/bin/env python3
"""Pull a SKOS ConceptScheme from a SPARQL endpoint and store a snapshot."""

from __future__ import annotations

import argparse
import datetime as dt
import re
import sys
from pathlib import Path
from string import Template

import requests
from rdflib import Graph, URIRef
from rdflib.namespace import SKOS
from zoneinfo import ZoneInfo

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from publish.filters import add_inverse_hierarchy, remove_deprecated_concepts

PREFIXES = f"PREFIX skos: <{SKOS}>\n"
CONSTRUCT_BODY_TEMPLATE = Template(
    """CONSTRUCT {
  <$scheme> ?scheme_p ?scheme_o .
  ?concept ?concept_p ?concept_o .
}
WHERE {
  BIND(<$scheme> AS ?scheme)
  {
    ?scheme ?scheme_p ?scheme_o .
  } UNION {
    ?concept skos:inScheme ?scheme .
    ?concept ?concept_p ?concept_o .
  }
}
"""
)

FORMAT_MAP = {
    "text/turtle": "turtle",
    "application/ld+json": "json-ld",
    "application/rdf+xml": "xml",
}


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Fetch a SKOS ConceptScheme and write it to data/snapshots."
    )
    parser.add_argument("endpoint", help="URL of the SPARQL endpoint")
    parser.add_argument("scheme", help="IRI of the SKOS ConceptScheme to fetch")
    parser.add_argument(
        "--format",
        default="text/turtle",
        choices=list(FORMAT_MAP.keys()),
        help="Serialization format to request from the endpoint",
    )
    parser.add_argument(
        "--keep-deprecated",
        action="store_true",
        help="Keep deprecated items; the workflow pipeline strips them after exclusions.",
    )
    args = parser.parse_args()

    snapshots_dir = Path(__file__).resolve().parents[2] / "data" / "snapshots"
    snapshots_dir.mkdir(parents=True, exist_ok=True)

    query = PREFIXES + CONSTRUCT_BODY_TEMPLATE.substitute(scheme=args.scheme)
    try:
        response = requests.post(
            args.endpoint,
            # The repositories have reasoning on; fetch asserted triples only.
            data={"query": query, "infer": "false"},
            headers={"Accept": args.format},
            timeout=300,
        )
        response.raise_for_status()
    except requests.HTTPError as err:
        sys.stderr.write(f"Failed to fetch ConceptScheme: {err}\n")
        raise SystemExit(1) from err

    graph = Graph()
    graph.parse(data=response.text, format=FORMAT_MAP[args.format])
    if not args.keep_deprecated:
        removed = remove_deprecated_concepts(graph)
        if removed:
            print(f"Filtered out {removed} deprecated concept(s) prior to snapshot serialization.")
    add_inverse_hierarchy(graph)

    scheme_ref = URIRef(args.scheme)
    label = None
    fallback = None
    for candidate in graph.objects(scheme_ref, SKOS.prefLabel):
        text = str(candidate).strip()
        if not text:
            continue
        if getattr(candidate, "language", None) in (None, "", "en"):
            label = text
            break
        if fallback is None:
            fallback = text
    label_text = label or fallback or "concept_scheme"
    slug = re.sub(r"[^0-9A-Za-z]+", "_", label_text).strip("_") or "concept_scheme"

    brisbane_now = dt.datetime.now(ZoneInfo("Australia/Brisbane"))
    timestamp = brisbane_now.strftime("%Y%m%dT%H%M%S%z")
    extension = {
        "text/turtle": "ttl",
        "application/ld+json": "jsonld",
        "application/rdf+xml": "rdf",
    }[args.format]
    destination = snapshots_dir / f"{slug}_{timestamp}.{extension}"

    graph.serialize(destination, format=FORMAT_MAP[args.format])
    print(f"Wrote snapshot to {destination}")
    print(f"SNAPSHOT_PATH={destination}")
    print(f"SCHEME_SLUG={slug}")


if __name__ == "__main__":
    main()
