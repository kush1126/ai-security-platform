"""Validation checks for the NetworkX service dependency graph (Phase 6)."""

from __future__ import annotations

from typing import Any

import networkx as nx


def validate_service_graph(graph: nx.DiGraph) -> dict[str, Any]:
    """Validate node/edge integrity, provenance, and graph topology properties."""
    errors: list[str] = []
    warnings: list[str] = []

    if graph.number_of_nodes() == 0:
        errors.append("empty_graph_zero_nodes")
    if graph.number_of_edges() == 0:
        errors.append("empty_graph_zero_edges")

    for node_id, attrs in graph.nodes(data=True):
        if not attrs.get("service_name"):
            errors.append(f"node_missing_service_name:{node_id}")
        if not attrs.get("system"):
            errors.append(f"node_missing_system:{node_id}")
        if not attrs.get("source_cases"):
            errors.append(f"node_missing_source_cases:{node_id}")

    inferred_edges = 0
    zero_obs_edges = 0
    for u, v, attrs in graph.edges(data=True):
        if u == v:
            warnings.append(f"self_loop_edge:{u}")
        if attrs.get("evidence_type") != "exact_parent_child_span":
            inferred_edges += 1
        if int(attrs.get("observation_count", 0)) <= 0:
            zero_obs_edges += 1
            errors.append(f"edge_zero_observations:{u}->{v}")
        if not attrs.get("sample_trace_ids"):
            warnings.append(f"edge_missing_sample_trace_ids:{u}->{v}")

    # Group topology stats by system
    by_system: dict[str, Any] = {}
    systems = sorted({attrs.get("system", "unknown") for _, attrs in graph.nodes(data=True)})
    for sys_code in systems:
        sys_nodes = [n for n, a in graph.nodes(data=True) if a.get("system") == sys_code]
        sub = graph.subgraph(sys_nodes)
        undir = sub.to_undirected()
        components = nx.number_connected_components(undir) if len(sub) > 0 else 0
        cycles = sum(1 for _ in nx.simple_cycles(sub)) if sub.number_of_edges() <= 300 else -1
        by_system[sys_code] = {
            "nodes": sub.number_of_nodes(),
            "edges": sub.number_of_edges(),
            "connected_components": int(components),
            "isolated_nodes": int(sum(1 for n in sub.nodes() if sub.degree(n) == 0)),
            "simple_cycles_count": int(cycles),
        }

    return {
        "valid": len(errors) == 0,
        "node_count": graph.number_of_nodes(),
        "edge_count": graph.number_of_edges(),
        "inferred_edge_count": inferred_edges,
        "zero_observation_edges": zero_obs_edges,
        "by_system": by_system,
        "errors": errors[:25],
        "warnings": warnings[:25],
    }
