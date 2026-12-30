# Sentinel AI Engine

The self-contained AI/ML module of the **AI Security Platform**, built to detect phishing URLs strictly from **offline, URL-only features** computed by one shared Python extractor.

- **Owner:** Kush (AI Engineer)
- **Branch:** `feature/kush-ai-engine` (PRs target `develop`, never `main`)
- **Status:** **All 8 phases complete and committed locally** (`36/36` pytest tests passed; Vite production build passed; Chrome live visual check skipped because remote debugging was off).
- **Default served model:** `pytorch_mlp` / `stripped` (`35` URL-only features, `14,977` params, `62.3 KB`, `val` PR-AUC `0.9039`, `test` PR-AUC `0.9398`, `test` F1 `0.8624` @ `val` thr `0.391`).

> **Important Honesty Note:** PhiUSIIL contains severe `https://www.` and bare-homepage collection biases. Removing `https://` and `www.` drops validation F1 from `0.9969` (`full`) to `0.8123` (`stripped`, MLP) / `0.8131` (XGBoost), and removing path/query cues (`host_only`) drops it further to `0.7174` / `0.7185`. Every prediction surfaces structured `warnings` when a URL hits a known training bias.

## Setup (Windows PowerShell)

```powershell
cd "C:\Users\maury\OneDrive\Desktop\ORBIT X\ai-security-platform\sentinel-ai-engine"
conda create -n sentinel-ai python=3.11   # skip if already exists
conda activate sentinel-ai
# Install CUDA-enabled PyTorch first (RTX 3050 Laptop GPU, CUDA 13.x driver)
python -m pip install "torch>=2.4,<3" --index-url https://download.pytorch.org/whl/cu130
python -m pip install -r requirements.txt
python -m pip check
```

*(On CPU-only machines, omit `--index-url https://download.pytorch.org/whl/cu130`.)*

## Dataset

[PhiUSIIL Phishing URL Dataset](https://archive.ics.uci.edu/dataset/967/phiusiil+phishing+url+dataset) (UCI id 967, CC BY 4.0) by Arvind Prasad and Shalini Chandra. Never committed or modified; stored locally at `C:\Users\maury\sentinel-data\PhiUSIIL_Phishing_URL_Dataset.csv` (`235,795` rows × `56` cols, UTF-8 BOM loaded via `encoding="utf-8-sig"`).

| Raw label | Meaning | Rows | Project target (`1 - label`) |
|---|---|---:|---|
| `1` | legitimate | 134,850 (57.19%) | `0` |
| `0` | phishing | 100,945 (42.81%) | `1` |

## Quick Commands

```powershell
# Re-run full ML pipeline from scratch (writes git-ignored data/ and artifacts/)
python scripts/run_phase2_eda.py
python scripts/run_phase3_baselines.py
python scripts/run_phase4_nn.py
python scripts/smoke_phase5_inference.py

# Run all 36 unit & FastAPI integration tests
python -m pytest -v

# Start standalone FastAPI service (http://127.0.0.1:8000/docs)
python scripts/run_api.py

# Start small internal test UI (second terminal -> http://127.0.0.1:5173)
cd frontend
npm install
npm run dev
```

## Documentation Index

| Document | Contents |
|---|---|
| [docs/AI_MODULE_SCOPE.md](docs/AI_MODULE_SCOPE.md) | Scope, exclusions, agreed rules, and approved decisions |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Mermaid architecture diagram, package layout, invariants |
| [docs/DATASET.md](docs/DATASET.md) | Data integrity, domain-aware split, leakage & shortcut audits |
| [docs/FEATURE_ENGINEERING.md](docs/FEATURE_ENGINEERING.md) | All `38`/`35` URL-only features, train AUCs, CSV cross-checks |
| [docs/MATHEMATICAL_FOUNDATIONS.md](docs/MATHEMATICAL_FOUNDATIONS.md) | Every formula with every symbol defined |
| [docs/BASELINES.md](docs/BASELINES.md) | Phase 3 LogReg, Random Forest, XGBoost ablation report |
| [docs/NEURAL_NETWORK.md](docs/NEURAL_NETWORK.md) | Phase 4 PyTorch MLP architecture, param counts, curves, 4-model comparison |
| [docs/MODEL_DICTIONARY.md](docs/MODEL_DICTIONARY.md) | All 12 trained bundles, hyperparameters, sizes, thresholds |
| [docs/TRAINING.md](docs/TRAINING.md) | Exact reproducible setup & training runbook |
| [docs/EVALUATION.md](docs/EVALUATION.md) | Unified 4-model × 3-mode evaluation matrix & confusion matrices |
| [docs/MODEL_CARD.md](docs/MODEL_CARD.md) | Intended use, out-of-scope, metrics, risks, transparency |
| [docs/LIMITATIONS.md](docs/LIMITATIONS.md) | Honest limitations & production hardening roadmap |
| [docs/API.md](docs/API.md) | All 6 FastAPI endpoints, examples, validation errors |
| [docs/INTEGRATION_CONTRACT.md](docs/INTEGRATION_CONTRACT.md) | **PROVISIONAL** team integration contract & open questions |

## Roadmap Status

- [x] Phase 1 — Planning, scope, requirements & CUDA environment
- [x] Phase 2 — Dataset validation, leakage/shortcut audit, offline domain-aware split & EDA
- [x] Phase 3 — Baselines (Logistic Regression, Random Forest, XGBoost × 3 feature modes)
- [x] Phase 4 — PyTorch MLP (`input-128-64-32-1 logit`, CUDA, `BCEWithLogitsLoss`)
- [x] Phase 5 — Offline inference engine, schema guards & local explainability
- [x] Phase 6 — Standalone FastAPI service (all 6 endpoints + Pydantic v2 + tests)
- [x] Phase 7 — Small internal React + Vite + Recharts test UI (`vite build` verified)
- [x] Phase 8 — Complete documentation, model card, math reference & provisional contract
