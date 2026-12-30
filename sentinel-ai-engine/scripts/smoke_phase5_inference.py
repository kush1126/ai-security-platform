"""Offline smoke test for Phase 5 inference using synthetic RFC 2606/5737 URLs only."""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from sentinel_ai.inference import VALID_MODELS, PhishingPredictor  # noqa: E402

SYNTHETIC_URLS = [
    "https://www.example.com",
    "https://example.com/docs/getting-started",
    "http://192.0.2.1:8080/login/verify%20account",
    "https://sub.example.co.uk/update?id=123",
]


def main() -> None:
    for mname in VALID_MODELS:
        predictor = PhishingPredictor.from_artifacts(
            model_name=mname,
            feature_mode="stripped",
            device="cpu",
        )
        results = predictor.predict_batch(SYNTHETIC_URLS, top_k=3)
        print(f"\n=== {mname} (stripped, thr={predictor.default_threshold:.3f}) ===")
        for res in results:
            top_feats = ", ".join(
                f"{c['feature']}={c['value']}({c['contribution']})"
                for c in res["explanation"]["top_contributors"]
            )
            print(
                f"  [{res['label']:10s}] p={res['probability']:.4f} band={res['risk_band']:7s} "
                f"ms={res['inference_ms']:.2f} warnings={len(res['warnings'])} | {res['url']}"
            )
            print(f"    {res['explanation']['method']}: {top_feats}")


if __name__ == "__main__":
    main()
