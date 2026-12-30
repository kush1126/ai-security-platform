# Sentinel AI Engine — System Architecture

Sentinel AI Engine is a **self-contained, offline URL phishing detection module** inside `ai-security-platform/sentinel-ai-engine/` (branch `feature/kush-ai-engine`). It never visits, resolves, or fetches any URL during training or inference.

## 1. End-to-End Architecture

```mermaid
flowchart LR
    subgraph Offline["Offline Training & Evaluation (Phases 2-4)"]
        CSV["Raw PhiUSIIL CSV\n(read-only, utf-8-sig)"] --> VAL["validation.py\nschema & integrity"]
        VAL --> SPLIT["splitting.py\noffline tldextract eTLD+1\nStratifiedGroupKFold (20 folds)"]
        SPLIT --> FEAT_TR["features.py (v1.0.0)\n38 full / 35 stripped / 9 host_only"]
        FEAT_TR --> CACHE["data/processed/*.npz\n(git-ignored)"]
        CACHE --> BASE["models/baselines.py\nLogReg / RF / XGBoost"]
        CACHE --> MLP["models/mlp.py + nn_trainer.py\nPyTorch MLP (CUDA)"]
        BASE --> EVAL["evaluation/metrics.py\nval threshold tuning\none-shot test report"]
        MLP --> EVAL
        EVAL --> ART["artifacts/\nweights + scaler + metadata.json\n(git-ignored)"]
    end

    subgraph Serving["Online-Free Serving (Phases 5-7)"]
        UI["frontend/\nInternal React+Vite+Recharts UI\n(non-clickable URLs)"] -->|HTTP localhost:8000| API["api/app.py\nFastAPI + Pydantic v2"]
        API --> PRED["inference/predictor.py\nPhishingPredictor + schema guard"]
        ART --> PRED
        FEAT_INF["features.py (v1.0.0)\nEXACT SAME EXTRACTOR"] --> PRED
        PRED --> API
    end
```

## 2. Package Layout (`sentinel-ai-engine/`)

```text
sentinel-ai-engine/
├── configs/default.yaml              # Single source of truth (paths, split, columns, inference defaults)
├── pyproject.toml                    # src/ layout + pytest config
├── requirements.txt                  # Python 3.11 dependencies (CUDA PyTorch note)
├── docs/                             # Complete engineering, math, model, API & contract docs
├── scripts/
│   ├── run_phase2_eda.py             # Validation, offline split, leakage/shortcut audit, EDA plots
│   ├── run_phase3_baselines.py       # LogReg, Random Forest, XGBoost across 3 modes
│   ├── run_phase4_nn.py              # PyTorch MLP on CUDA + 4-model comparison
│   ├── smoke_phase5_inference.py     # Offline synthetic URL smoke test across all 4 models
│   └── run_api.py                    # Local Uvicorn launcher (127.0.0.1:8000)
├── src/sentinel_ai/
│   ├── data/                         # validation.py, features.py, splitting.py
│   ├── models/                       # baselines.py, mlp.py
│   ├── training/                     # data_loading.py, nn_trainer.py
│   ├── evaluation/                   # metrics.py
│   ├── inference/                    # predictor.py
│   ├── api/                          # schemas.py, app.py
│   └── utils/                        # config.py, device.py
├── tests/                            # 36 unit & API integration tests (synthetic URLs only)
├── frontend/                         # Small internal React + Vite + Recharts test UI
├── data/                             # git-ignored: splits/ and processed/ caches
└── artifacts/                        # git-ignored: EDA plots, model bundles, results JSONs
```

## 3. Core Architectural Invariants

1. **Zero training/serving skew:** `src/sentinel_ai/data/features.py` is the only URL feature extractor in the repo; both training and `PhishingPredictor` call it directly.
2. **Schema enforcement on load:** Every model bundle stores `feature_names` (exact order), `include_scheme_and_www`, and `feature_schema_version` (`1.0.0`). `PhishingPredictor` raises `ValueError` immediately if any mismatch exists.
3. **Strict offline operation:** `tldextract` runs with `suffix_list_urls=(), fallback_to_snapshot=True`. No sockets, DNS lookups, HTTP fetches, or external LLMs exist in the inference path.
4. **Holdout integrity:** Preprocessing (`StandardScaler`), early stopping, model selection (`val` PR-AUC), and thresholds (`max F1`, `FPR <= 1%`) use `train`/`val` only. `test` is evaluated once per experiment for reporting.
5. **Safe module boundaries:** No database, auth, SIEM, telemetry, or Docker dependencies; teammate interfaces are never assumed (see [INTEGRATION_CONTRACT.md](INTEGRATION_CONTRACT.md)).
