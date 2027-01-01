"""Additive synthetic microservices telemetry and testing pipeline for ORBIT-X.

Strictly isolated from the existing RCAEval RE2 pipeline (`ingestion/`,
`preprocessing/`, `correlation/`, `incident_dataset/`, `dataset_preparation/`).
Generates harmless, controlled, seed-repeatable simulations only — no malware,
no destructive payloads, and no real exploitation.
"""

__all__ = [
    "config",
    "generator",
    "preprocessing",
    "correlation",
    "export",
]
