#!/usr/bin/env python3
"""Pull a SKOS Collection from a SPARQL endpoint and store a snapshot.

Nested collections are found first, then fetched in a single CONSTRUCT so that
the blank-node cells of ordered lists stay complete. Requests use ``infer=false``.
"""

from __future__ import annotations

import argparse
import datetime as dt
import re
import sys
from pathlib import Path
from string import Template

import requests
from rdflib import Graph, URIRef
from rdflib.namespace import RDF, SKOS
from zoneinfo import ZoneInfo

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from publish.filters import add_inverse_hierarchy, remove_deprecated_concepts

PREFIXES = f"PREFIX skos: <{SKOS}>\nPREFIX rdf: <{RDF}>\n"

DISCOVER_QUERY_TEMPLATE = Template(
    """SELECT DISTINCT ?child WHERE {
  VALUES ?parent { $parents }
  ?parent (skos:member|skos:memberList/rdf:rest*/rdf:first) ?child .
  { ?child a skos:Collection } UNION { ?child a skos:OrderedCollection }
}
"""
)

FETCH_QUERY_TEMPLATE = Template(
    """CONSTRUCT {
  ?collection ?collection_p ?collection_o .
  ?node ?node_p ?node_o .
  ?member ?member_p ?member_o .
}
WHERE {
  VALUES ?collection { $collections }
  { ?collection ?collection_p ?collection_o . }
  UNION { ?collection skos:member ?member . ?member ?member_p ?member_o . }
  UNION { ?collection skos:memberList/rdf:rest* ?node . FILTER(?node != rdf:nil) ?node ?node_p ?node_o . }
  UNION { ?collection skos:memberList/rdf:rest*/rdf:first ?member . ?member ?member_p ?member_o . }
}
"""
)

FORMAT_MAP = {
    "text/turtle": "turtle",
    "application/ld+json": "json-ld",
    "application/rdf+xml": "xml",
}


def _post_query(endpoint: str, query: str, accept: str) -> requests.Response:
    response = requests.post(
        endpoint,
        data={"query": query, "infer": "false"},
        headers={"Accept": accept},
        timeout=300,
    )
    response.raise_for_status()
    return response


def _values(iris: set[str] | list[str]) -> str:
    return " ".join(f"<{iri}>" for iri in sorted(iris))


def discover_collections(
    endpoint: str,
    root: str,
    max_depth: int,
    exclude: set[str] | None = None,
) -> set[str]:
    """Return the root plus every nested collection IRI down to ``max_depth``."""

    skip = set(exclude or ())
    seen: set[str] = {root}
    frontier: set[str] = {root}
    for _ in range(max_depth):
        if not frontier:
            break
        query = PREFIXES + DISCOVER_QUERY_TEMPLATE.substitute(parents=_values(frontier))
        rows = _post_query(endpoint, query, "application/sparql-results+json").json()
        found = {binding["child"]["value"] for binding in rows["results"]["bindings"]}
        found -= skip
        frontier = found - seen
        seen |= found
    return seen


def fetch_collections(endpoint: str, collections: set[str], request_format: str) -> Graph:
    query = PREFIXES + FETCH_QUERY_TEMPLATE.substitute(collections=_values(collections))
    data = _post_query(endpoint, query, request_format).text
    graph = Graph()
    graph.parse(data=data, format=FORMAT_MAP[request_format])
    return graph


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Fetch a SKOS Collection and write it to data/snapshots."
    )
    parser.add_argument("endpoint", help="URL of the SPARQL endpoint")
    parser.add_argument("collection", help="IRI of the SKOS Collection to fetch")
    parser.add_argument(
        "--format",
        default="text/turtle",
        choices=list(FORMAT_MAP.keys()),
        help="Serialization format to request from the endpoint",
    )
    parser.add_argument(
        "--max-depth",
        type=int,
        required=True,
        help="Maximum nesting depth of collection members to pull",
    )
    parser.add_argument(
        "--exclude",
        action="append",
        default=[],
        metavar="IRI",
        help="Collection IRI not to descend into (repeatable).",
    )
    parser.add_argument(
        "--keep-deprecated",
        action="store_true",
        help="Keep deprecated items; the workflow pipeline strips them after exclusions.",
    )
    args = parser.parse_args()

    if args.max_depth < 0:
        parser.error("--max-depth must be >= 0")

    snapshots_dir = Path(__file__).resolve().parents[2] / "data" / "snapshots"
    snapshots_dir.mkdir(parents=True, exist_ok=True)

    try:
        collections = discover_collections(
            args.endpoint, args.collection, args.max_depth, set(args.exclude)
        )
        graph = fetch_collections(args.endpoint, collections, args.format)
    except requests.HTTPError as err:
        sys.stderr.write(f"Failed to fetch Collection: {err}\n")
        raise SystemExit(1) from err
    print(f"Fetched {len(collections)} collection(s), {len(graph)} triples.")

    if not args.keep_deprecated:
        removed = remove_deprecated_concepts(graph)
        if removed:
            print(f"Filtered out {removed} deprecated concept(s) prior to snapshot serialization.")
    add_inverse_hierarchy(graph, top_concepts=False)

    collection_ref = URIRef(args.collection)
    label = None
    fallback = None
    for candidate in graph.objects(collection_ref, SKOS.prefLabel):
        text = str(candidate).strip()
        if not text:
            continue
        if getattr(candidate, "language", None) in (None, "", "en"):
            label = text
            break
        if fallback is None:
            fallback = text
    label_text = label or fallback or "collection"
    slug = re.sub(r"[^0-9A-Za-z]+", "_", label_text).strip("_") or "collection"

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
    print(f"COLLECTION_SLUG={slug}")


if __name__ == "__main__":
    main()
