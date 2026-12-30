"""Export NetworkX service dependency graph to JSON, GraphML, and CSV tables."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import networkx as nx
import pandas as pd

from preprocessing.common import PROJECT_ROOT

GRAPH_DIR = PROJECT_ROOT / "data" / "dependency_graph"


def _graphml_safe_copy(graph: nx.DiGraph) -> nx.DiGraph:
    """GraphML only supports scalar attributes; serialize list fields cleanly."""
    safe = nx.DiGraph()
    for node_id, attrs in graph.nodes(data=True):
        safe_attrs = {
            k: (";".join(str(x) for x in v) if isinstance(v, list) else ("" if v is None else v))
            for k, v in attrs.items()
        }
        safe.add_node(node_id, **safe_attrs)

    for u, v, attrs in graph.edges(data=True):
        safe_attrs = {
            k: (";".join(str(x) for x in val) if isinstance(val, list) else ("" if val is None else val))
            for k, val in attrs.items()
        }
        safe.add_edge(u, v, **safe_attrs)
    return safe


def export_service_graph(
    graph: nx.DiGraph,
    validation: dict[str, Any],
    metadata: dict[str, Any],
    output_dir: Path = GRAPH_DIR,
) -> dict[str, str]:
    """Export dependency graph to JSON, GraphML, services.csv, and service_relationships.csv."""
    output_dir.mkdir(parents=True, exist_ok=True)

    nodes_list: list[dict[str, Any]] = []
    for node_id, attrs in sorted(graph.nodes(data=True)):
        nodes_list.append({
            "node_id": node_id,
            **attrs,
            "in_degree": int(graph.in_degree(node_id)),
            "out_degree": int(graph.out_degree(node_id)),
        })

    edges_list: list[dict[str, Any]] = []
    for u, v, attrs in sorted(graph.edges(data=True)):
        edges_list.append({
            "source_node": u,
            "destination_node": v,
            **attrs,
        })

    json_payload = {
        "metadata": metadata,
        "validation": validation,
        "nodes": nodes_list,
        "edges": edges_list,
    }
    json_path = output_dir / "service_dependency_graph.json"
    with json_path.open("w", encoding="utf-8") as f:
        json.dump(json_payload, f, indent=2)

    graphml_path = output_dir / "service_dependency_graph.graphml"
    nx.write_graphml(_graphml_safe_copy(graph), str(graphml_path))

    # Flat CSV exports (easy for Kush / dashboards / Excel inspection)
    services_rows = [
        {
            "node_id": n["node_id"],
            "service_name": n["service_name"],
            "system": n["system"],
            "system_name": n["system_name"],
            "in_degree": n["in_degree"],
            "out_degree": n["out_degree"],
            "span_count": n["span_count"],
            "source_case_count": n["source_case_count"],
            "first_observed_utc": n["first_observed_utc"],
            "last_observed_utc": n["last_observed_utc"],
            "source_cases": ";".join(n["source_cases"]),
        }
        for n in nodes_list
    ]
    services_csv = output_dir / "services.csv"
    pd.DataFrame(services_rows).to_csv(services_csv, index=False)

    rel_rows = [
        {
            "system": e["system"],
            "system_name": e["system_name"],
            "source_service": e["source_service"],
            "destination_service": e["destination_service"],
            "relationship_type": e["relationship_type"],
            "evidence_type": e["evidence_type"],
            "observation_count": e["observation_count"],
            "supporting_case_count": e["supporting_case_count"],
            "mean_child_duration_ms": e["mean_child_duration_ms"],
            "first_observed_utc": e["first_observed_utc"],
            "last_observed_utc": e["last_observed_utc"],
            "sample_trace_ids": ";".join(e["sample_trace_ids"]),
        }
        for e in edges_list
    ]
    rel_csv = output_dir / "service_relationships.csv"
    pd.DataFrame(rel_rows).to_csv(rel_csv, index=False)

    return {
        "json": str(json_path),
        "graphml": str(graphml_path),
        "services_csv": str(services_csv),
        "relationships_csv": str(rel_csv),
    }
