"""Remove the parts of a vocabulary listed under a registry entry's ``exclude:`` key.

The keys are documented in ``config/schemes.yaml`` and ``config/collections.yaml``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Mapping

from rdflib import Graph
from rdflib.namespace import DCTERMS, RDF, SKOS
from rdflib.term import Node, URIRef

from .filters import remove_nodes


_KEYS = ("members", "descendants_of", "concepts", "collections", "source")


@dataclass(frozen=True)
class Exclusions:
    members: tuple[str, ...] = ()
    descendants_of: tuple[str, ...] = ()
    concepts: tuple[str, ...] = ()
    collections: tuple[str, ...] = ()
    source: tuple[str, ...] = ()

    @classmethod
    def from_config(cls, data: Mapping | None) -> "Exclusions":
        if not data:
            return cls()
        unknown = set(data) - set(_KEYS)
        if unknown:
            raise ValueError(f"Unknown exclude key(s): {', '.join(sorted(unknown))}")

        def _values(key: str) -> tuple[str, ...]:
            raw = data.get(key) or []
            if isinstance(raw, str):
                raw = [raw]
            return tuple(str(value).strip() for value in raw if str(value).strip())

        return cls(**{key: _values(key) for key in _KEYS})

    def is_empty(self) -> bool:
        return not any(getattr(self, key) for key in _KEYS)

    @property
    def skip_collections(self) -> tuple[str, ...]:
        """Collections a collection pull should not descend into."""
        return self.members + self.collections


@dataclass(frozen=True)
class ExclusionResult:
    members: int = 0
    descendants: int = 0
    concepts: int = 0
    collections: int = 0
    source: int = 0

    @property
    def total(self) -> int:
        return self.members + self.descendants + self.concepts + self.collections + self.source

    def summary(self) -> str:
        parts = [
            f"{label}={value}"
            for label, value in (
                ("members", self.members),
                ("descendants", self.descendants),
                ("concepts", self.concepts),
                ("collections", self.collections),
                ("source", self.source),
            )
            if value
        ]
        return ", ".join(parts) if parts else "nothing"


def _children(graph: Graph, node: Node) -> set[Node]:
    kids = set(graph.subjects(SKOS.broader, node)) | set(graph.objects(node, SKOS.narrower))
    return {kid for kid in kids if kid != node}


def _descendants(graph: Graph, roots: Iterable[Node]) -> set[Node]:
    found: set[Node] = set()
    stack = list(roots)
    while stack:
        node = stack.pop()
        for kid in _children(graph, node):
            if kid not in found:
                found.add(kid)
                stack.append(kid)
    return found - set(roots)


def _collection_members(graph: Graph, node: Node) -> set[Node]:
    members = set(graph.objects(node, SKOS.member))
    for head in graph.objects(node, SKOS.memberList):
        try:
            members.update(graph.items(head))
        except Exception:  # pragma: no cover - malformed list
            continue
    return members


def _reachable(graph: Graph, start: Iterable[Node], blocked: set[Node]) -> set[Node]:
    seen: set[Node] = set()
    stack = [node for node in start if node not in blocked]
    while stack:
        node = stack.pop()
        if node in seen:
            continue
        seen.add(node)
        stack.extend(m for m in _collection_members(graph, node) if m not in blocked and m not in seen)
    return seen


def _concepts_with_source(graph: Graph, values: tuple[str, ...]) -> set[Node]:
    wanted = set(values)
    return {
        subject
        for subject, value in graph.subject_objects(DCTERMS.source)
        if str(value).strip() in wanted and (subject, RDF.type, SKOS.Concept) in graph
    }


def apply_exclusions(graph: Graph, rules: Exclusions, root: str | None = None) -> ExclusionResult:
    """Apply ``rules`` to ``graph`` in place and return how many nodes each rule removed."""

    if rules.is_empty():
        return ExclusionResult()

    root_ref = URIRef(root) if root else None

    # Find descendants before anything is removed.
    descendants = _descendants(graph, [URIRef(iri) for iri in rules.descendants_of])

    # Cut members, plus anything reachable only through them.
    members_removed = 0
    if rules.members:
        cut = {URIRef(iri) for iri in rules.members}
        doomed = set(cut)
        if root_ref is not None:
            via_cut = _reachable(graph, cut, blocked=set())
            kept = _reachable(graph, [root_ref], blocked=cut)
            doomed |= via_cut - kept
        present = {node for node in cut if (node, None, None) in graph or (None, None, node) in graph}
        remove_nodes(graph, doomed)
        members_removed = len(present)

    descendants_removed = remove_nodes(graph, descendants)

    concepts_removed = remove_nodes(graph, [URIRef(iri) for iri in rules.concepts])
    collections_removed = remove_nodes(graph, [URIRef(iri) for iri in rules.collections])
    source_removed = remove_nodes(graph, _concepts_with_source(graph, rules.source))

    return ExclusionResult(
        members=members_removed,
        descendants=descendants_removed,
        concepts=concepts_removed,
        collections=collections_removed,
        source=source_removed,
    )
