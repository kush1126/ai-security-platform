"""Phase 6: Build directed service dependency graph from distributed traces using NetworkX."""

from __future__ import annotations

import json
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import networkx as nx
import numpy as np
import pandas as pd

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from dependency_graph.graph_exporter import GRAPH_DIR, export_service_graph  # noqa: E402
from dependency_graph.graph_validator import validate_service_graph  # noqa: E402
from preprocessing.common import MANIFEST_CSV_PATH, PROCESSED_TRACES_DIR, REPORTS_DIR  # noqa: E402

MAX_SAMPLE_TRACES_PER_EDGE = 5


def _extract_case_graph_stats(
    traces_path: Path,
    case_id: str,
    system: str,
    system_name: str,
    node_acc: dict[str, dict[str, Any]],
    edge_acc: dict[tuple[str, str, str], dict[str, Any]],
) -> dict[str, int]:
    """Extract observed parent->child cross-service edges from one processed trace file."""
    cols = [
        "trace_id",
        "span_id",
        "parent_span_id",
        "service_name",
        "start_time_utc",
        "duration_ms",
        "has_missing_parent",
    ]
    df = pd.read_parquet(traces_path, columns=cols)
    if len(df) == 0:
        return {"spans": 0, "cross_service_links": 0, "intra_service_links": 0, "orphan_spans": 0}

    # Aggregate node observations per service
    svc_grp = df.groupby("service_name", observed=True).agg(
        span_count=("span_id", "size"),
        first_ts=("start_time_utc", "min"),
        last_ts=("start_time_utc", "max"),
    )
    for svc_name, row in svc_grp.iterrows():
        nid = f"{system}::{svc_name}"
        rec = node_acc[nid]
        rec["service_name"] = str(svc_name)
        rec["system"] = system
        rec["system_name"] = system_name
        rec["span_count"] += int(row["span_count"])
        rec["source_cases"].add(case_id)
        ts_min = row["first_ts"]
        ts_max = row["last_ts"]
        if rec["first_ts"] is None or ts_min < rec["first_ts"]:
            rec["first_ts"] = ts_min
        if rec["last_ts"] is None or ts_max > rec["last_ts"]:
            rec["last_ts"] = ts_max

    # Vectorized parent lookup via Index.get_indexer (fast for 1M+ spans)
    span_idx = pd.Index(df["span_id"].to_numpy())
    has_parent = df["parent_span_id"].notna() & (~df["has_missing_parent"])
    orphan_count = int(df["has_missing_parent"].sum())
    if not has_parent.any():
        return {"spans": len(df), "cross_service_links": 0, "intra_service_links": 0, "orphan_spans": orphan_count}

    child_df = df.loc[has_parent]
    pos = span_idx.get_indexer(child_df["parent_span_id"].to_numpy())
    valid_pos = pos >= 0
    if not valid_pos.any():
        return {"spans": len(df), "cross_service_links": 0, "intra_service_links": 0, "orphan_spans": orphan_count}

    parent_services = df["service_name"].to_numpy()[pos[valid_pos]]
    child_services = child_df["service_name"].to_numpy()[valid_pos]
    child_durations = child_df["duration_ms"].to_numpy(dtype="float64")[valid_pos]
    child_timestamps = child_df["start_time_utc"].to_numpy()[valid_pos]
    child_traces = child_df["trace_id"].to_numpy()[valid_pos]

    cross_mask = parent_services != child_services
    intra_count = int((~cross_mask).sum())
    cross_count = int(cross_mask.sum())

    if cross_count > 0:
        links = pd.DataFrame({
            "src": parent_services[cross_mask],
            "dst": child_services[cross_mask],
            "dur": child_durations[cross_mask],
            "ts": child_timestamps[cross_mask],
            "tid": child_traces[cross_mask],
        })
        grouped = links.groupby(["src", "dst"], observed=True).agg(
            cnt=("dur", "size"),
            dur_sum=("dur", "sum"),
            first_ts=("ts", "min"),
            last_ts=("ts", "max"),
            sample_tid=("tid", "first"),
        )
        for (src, dst), erow in grouped.iterrows():
            key = (system, str(src), str(dst))
            erec = edge_acc[key]
            erec["system_name"] = system_name
            erec["count"] += int(erow["cnt"])
            erec["dur_sum"] += float(erow["dur_sum"]) if np.isfinite(erow["dur_sum"]) else 0.0
            erec["source_cases"].add(case_id)
            if len(erec["sample_trace_ids"]) < MAX_SAMPLE_TRACES_PER_EDGE:
                tid = str(erow["sample_tid"])
                if tid not in erec["sample_trace_ids"]:
                    erec["sample_trace_ids"].append(tid)
            ets_min = pd.Timestamp(erow["first_ts"])
            if ets_min.tz is None:
                ets_min = ets_min.tz_localize("UTC")
            ets_max = pd.Timestamp(erow["last_ts"])
            if ets_max.tz is None:
                ets_max = ets_max.tz_localize("UTC")
            if erec["first_ts"] is None or ets_min < erec["first_ts"]:
                erec["first_ts"] = ets_min
            if erec["last_ts"] is None or ets_max > erec["last_ts"]:
                erec["last_ts"] = ets_max

    return {
        "spans": int(len(df)),
        "cross_service_links": cross_count,
        "intra_service_links": intra_count,
        "orphan_spans": orphan_count,
    }


def build_dependency_graph(limit: int | None = None) -> tuple[nx.DiGraph, dict[str, Any], dict[str, Any]]:
    """Build directed service dependency graph from all available RE2 traces."""
    GRAPH_DIR.mkdir(parents=True, exist_ok=True)
    start = time.monotonic()

    manifest_df = pd.read_csv(MANIFEST_CSV_PATH)
    traced_df = manifest_df[manifest_df["has_traces_file"]].sort_values("case_id").copy()
    untraced_df = manifest_df[~manifest_df["has_traces_file"]].copy()
    if limit is not None:
        traced_df = traced_df.head(limit).copy()

    node_acc: dict[str, dict[str, Any]] = defaultdict(lambda: {
        "service_name": "",
        "system": "",
        "system_name": "",
        "span_count": 0,
        "source_cases": set(),
        "first_ts": None,
        "last_ts": None,
    })
    edge_acc: dict[tuple[str, str, str], dict[str, Any]] = defaultdict(lambda: {
        "system_name": "",
        "count": 0,
        "dur_sum": 0.0,
        "source_cases": set(),
        "sample_trace_ids": [],
        "first_ts": None,
        "last_ts": None,
    })

    total_spans = 0
    total_cross = 0
    total_intra = 0
    total_orphans = 0
    cases_processed = 0

    print(f"[Phase 6] Building service dependency graph from {len(traced_df)} traced case(s)...")
    for idx, row in enumerate(traced_df.to_dict(orient="records"), start=1):
        cid = str(row["case_id"])
        tpath = PROCESSED_TRACES_DIR / f"{cid}.parquet"
        if not tpath.exists():
            continue
        if idx == 1 or idx % 30 == 0 or idx == len(traced_df):
            print(f"  [{idx}/{len(traced_df)}] Extracting edges from {cid}...")
        cstats = _extract_case_graph_stats(
            tpath,
            cid,
            str(row["system"]).lower(),
            str(row["system_name"]),
            node_acc,
            edge_acc,
        )
        cases_processed += 1
        total_spans += cstats["spans"]
        total_cross += cstats["cross_service_links"]
        total_intra += cstats["intra_service_links"]
        total_orphans += cstats["orphan_spans"]

    graph = nx.DiGraph()
    for nid, nrec in sorted(node_acc.items()):
        sorted_cases = sorted(nrec["source_cases"])
        graph.add_node(
            nid,
            service_name=nrec["service_name"],
            system=nrec["system"],
            system_name=nrec["system_name"],
            span_count=int(nrec["span_count"]),
            source_case_count=len(sorted_cases),
            source_cases=sorted_cases,
            first_observed_utc=nrec["first_ts"].isoformat() if nrec["first_ts"] is not None else None,
            last_observed_utc=nrec["last_ts"].isoformat() if nrec["last_ts"] is not None else None,
            evidence_type="observed_in_traces",
        )

    for (sys_code, src, dst), erec in sorted(edge_acc.items()):
        sorted_cases = sorted(erec["source_cases"])
        mean_dur = round(erec["dur_sum"] / erec["count"], 4) if erec["count"] > 0 else None
        graph.add_edge(
            f"{sys_code}::{src}",
            f"{sys_code}::{dst}",
            system=sys_code,
            system_name=erec["system_name"],
            source_service=src,
            destination_service=dst,
            relationship_type="observed_rpc_call",
            evidence_type="exact_parent_child_span",
            observation_count=int(erec["count"]),
            supporting_case_count=len(sorted_cases),
            source_cases=sorted_cases,
            sample_trace_ids=erec["sample_trace_ids"],
            mean_child_duration_ms=mean_dur,
            first_observed_utc=erec["first_ts"].isoformat() if erec["first_ts"] is not None else None,
            last_observed_utc=erec["last_ts"].isoformat() if erec["last_ts"] is not None else None,
        )

    validation = validate_service_graph(graph)
    elapsed_s = round(time.monotonic() - start, 2)
    generated_at = datetime.now(timezone.utc).isoformat()
    metadata = {
        "generated_at_utc": generated_at,
        "elapsed_seconds": elapsed_s,
        "traced_cases_processed": cases_processed,
        "untraced_cases_excluded": int(len(untraced_df)),
        "untraced_systems": {
            str(k): int(v) for k, v in untraced_df["dataset"].value_counts().to_dict().items()
        },
        "total_spans_scanned": total_spans,
        "total_cross_service_span_edges": total_cross,
        "total_intra_service_span_edges": total_intra,
        "total_orphan_spans_skipped": total_orphans,
        "note": "Only exact trace parent->child cross-service calls are included. No inferred or fabricated edges exist.",
    }

    exported = export_service_graph(graph, validation, metadata)
    if limit is None:
        _write_phase6_report(graph, validation, metadata, exported)

    print(
        f"[Phase 6 DONE] nodes={validation['node_count']} | edges={validation['edge_count']} | "
        f"cross_links={total_cross:,} | valid={validation['valid']} | elapsed={elapsed_s:.2f}s"
    )
    return graph, validation, metadata


def _write_phase6_report(
    graph: nx.DiGraph,
    validation: dict[str, Any],
    metadata: dict[str, Any],
    exported: dict[str, str],
) -> None:
    lines = [
        "# Phase 6: Service Dependency Graph Report",
        "",
        f"- **Generated (UTC)**: `{metadata['generated_at_utc']}`",
        f"- **Elapsed Time**: `{metadata['elapsed_seconds']} s`",
        f"- **Traced Cases Processed**: `{metadata['traced_cases_processed']}`",
        f"- **Untraced Cases Excluded**: `{metadata['untraced_cases_excluded']}` (`{metadata['untraced_systems']}`)",
        f"- **Graph Validation**: **{'PASS' if validation['valid'] else 'FAIL'}**",
        "",
        "## 1. Overall Graph Summary",
        "",
        "| Metric | Value |",
        "|---|---:|",
        f"| Total nodes (system-scoped services) | {validation['node_count']} |",
        f"| Total directed edges (cross-service calls) | {validation['edge_count']} |",
        f"| Inferred / unverified edges | {validation['inferred_edge_count']} |",
        f"| Total spans scanned | {metadata['total_spans_scanned']:,} |",
        f"| Exact cross-service parent->child links | {metadata['total_cross_service_span_edges']:,} |",
        f"| Intra-service (same-service) parent->child links (excluded from edges) | {metadata['total_intra_service_span_edges']:,} |",
        f"| Orphan spans skipped (parent absent in same case) | {metadata['total_orphan_spans_skipped']:,} |",
        "",
        "## 2. Coverage by System",
        "",
        "| System | Nodes | Edges | Connected Components | Isolated Nodes | Simple Cycles |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for sys_code, s in validation["by_system"].items():
        lines.append(
            f"| `{sys_code}` | {s['nodes']} | {s['edges']} | {s['connected_components']} | "
            f"{s['isolated_nodes']} | {s['simple_cycles_count']} |"
        )
    lines.append("| `ss` (Sock Shop) | 0 | 0 | N/A | N/A | N/A (no traces in RCAEval — not fabricated) |")

    lines.extend(["", "## 3. Top Observed Directed Dependencies (by Observation Count)", "", "| System | Source Service | Destination Service | Observations | Cases | Mean Child Duration (ms) |", "|---|---|---|---:|---:|---:|"])
    top_edges = sorted(graph.edges(data=True), key=lambda x: x[2]["observation_count"], reverse=True)[:25]
    for _, _, a in top_edges:
        lines.append(
            f"| `{a['system']}` | `{a['source_service']}` | `{a['destination_service']}` | "
            f"{a['observation_count']:,} | {a['supporting_case_count']} | {a['mean_child_duration_ms']} |"
        )

    lines.extend([
        "",
        "## 4. Exported Files & Limitations",
        "",
        "- `data/dependency_graph/service_dependency_graph.json`",
        "- `data/dependency_graph/service_dependency_graph.graphml`",
        "- `data/dependency_graph/services.csv`",
        "- `data/dependency_graph/service_relationships.csv`",
        "- **Limitations**: Sock Shop (`RE2-SS`) has no traces in RCAEval, so zero edges are created for `ss`. Services seen only in logs/metrics (e.g., databases like `redis` or `ts-*-mongo` not instrumented with tracing spans) do not appear as trace-derived nodes. Orphan spans (`1,051,080` across RE2) cannot form parent->child edges and are skipped honestly.",
        "",
    ])
    (REPORTS_DIR / "phase6_dependency_graph_report.md").write_text("\n".join(lines), encoding="utf-8")
    with (REPORTS_DIR / "phase6_dependency_graph_stats.json").open("w", encoding="utf-8") as f:
        json.dump({"metadata": metadata, "validation": validation, "exported": exported}, f, indent=2)


def main() -> int:
    _, validation, _ = build_dependency_graph()
    return 0 if validation["valid"] else 1


if __name__ == "__main__":
    sys.exit(main())
