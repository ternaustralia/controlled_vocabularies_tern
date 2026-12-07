"""Turn a pulled snapshot into the release file, which is then validated and published."""

from __future__ import annotations

from dataclasses import dataclass

from rdflib import Graph, URIRef
from rdflib.namespace import OWL, RDF, RDFS, SKOS

from .exclusions import ExclusionResult, Exclusions, _reachable, apply_exclusions
from .filters import (
    FilterResults,
    add_inverse_hierarchy,
    apply_publish_filters,
    remove_deprecated_concepts,
    remove_invalid_hierarchy_links,
    remove_nodes,
)


TRIVIAL_TYPES = (RDFS.Resource, OWL.Thing)
_NODE_TYPES = (SKOS.Concept, SKOS.Collection, SKOS.OrderedCollection)


def remove_unreachable(graph: Graph, root: str) -> int:
    """Remove concepts and collections the root collection no longer reaches.

    E.g. concepts whose only collection is deprecated, which RVA would list as
    top-level items. Does nothing if the root is not in the graph.
    """

    root_ref = URIRef(root)
    if (root_ref, None, None) not in graph:
        return 0
    kept = _reachable(graph, [root_ref], blocked=set())
    nodes = {node for cls in _NODE_TYPES for node in graph.subjects(RDF.type, cls)}
    return remove_nodes(graph, nodes - kept)


def remove_trivial_types(graph: Graph) -> int:
    """Remove ``rdf:type rdfs:Resource`` and ``rdf:type owl:Thing`` triples."""

    triples = [t for cls in TRIVIAL_TYPES for t in graph.triples((None, RDF.type, cls))]
    for triple in triples:
        graph.remove(triple)
    return len(triples)


@dataclass(frozen=True)
class PrepareResult:
    exclusions: ExclusionResult
    deprecated_removed: int
    dangling_hierarchy_removed: int
    narrower_added: int
    top_concepts_added: int
    filters: FilterResults
    trivial_types_removed: int = 0
    unreachable_removed: int = 0

    def lines(self) -> list[str]:
        out = [f"Exclusions removed: {self.exclusions.summary()}."]
        if self.deprecated_removed:
            out.append(f"Removed {self.deprecated_removed} deprecated item(s).")
        if self.unreachable_removed:
            out.append(
                f"Removed {self.unreachable_removed} item(s) the root collection no longer reaches "
                "(e.g. their only collection is deprecated)."
            )
        if self.dangling_hierarchy_removed:
            out.append(
                f"Removed {self.dangling_hierarchy_removed} broader/narrower link(s) to items not in the release."
            )
        if self.narrower_added or self.top_concepts_added:
            out.append(
                f"Added {self.narrower_added} skos:narrower and {self.top_concepts_added} skos:hasTopConcept triple(s)."
            )
        if self.trivial_types_removed:
            out.append(f"Removed {self.trivial_types_removed} rdf:type rdfs:Resource/owl:Thing triple(s).")
        if self.filters.broad_matches_removed:
            out.append(f"Removed {self.filters.broad_matches_removed} skos:broadMatch triple(s).")
        return out


def prepare_release_graph(
    graph: Graph,
    *,
    kind: str,
    root: str,
    rules: Exclusions | None = None,
) -> PrepareResult:
    """Apply the release steps to ``graph`` in place.

    ``kind`` is ``"scheme"`` or ``"collection"``; ``root`` is the concept scheme
    or root collection IRI. Collection releases get no ``skos:hasTopConcept``.
    """

    if kind not in {"scheme", "collection"}:
        raise ValueError(f"kind must be 'scheme' or 'collection', not {kind!r}")

    exclusion_result = apply_exclusions(
        graph, rules or Exclusions(), root if kind == "collection" else None
    )
    deprecated = remove_deprecated_concepts(graph)
    unreachable = remove_unreachable(graph, root) if kind == "collection" else 0
    dangling = remove_invalid_hierarchy_links(graph)
    narrower_added, top_added = add_inverse_hierarchy(graph, top_concepts=(kind == "scheme"))
    trivial = remove_trivial_types(graph)
    filters = apply_publish_filters(graph)

    return PrepareResult(
        exclusions=exclusion_result,
        deprecated_removed=deprecated,
        dangling_hierarchy_removed=dangling + filters.invalid_hierarchy_links_removed,
        narrower_added=narrower_added,
        top_concepts_added=top_added,
        filters=filters,
        trivial_types_removed=trivial,
        unreachable_removed=unreachable,
    )
