# Sentinel AI Engine

The AI/ML module of the AI Security Platform. It will detect phishing URLs from features computed from the URL string alone.

**Owner:** Kush (AI Engineer). **Branch:** `feature/kush-ai-engine`.

## Status

Phase 4 (PyTorch MLP `input-128-64-32-1 logit` trained on CUDA and compared against all 3 baselines across `full`, `stripped`, and `host_only` modes) complete. Inference engine & explainability are next (Phase 5).

See [docs/AI_MODULE_SCOPE.md](docs/AI_MODULE_SCOPE.md), [docs/DATASET.md](docs/DATASET.md), [docs/FEATURE_ENGINEERING.md](docs/FEATURE_ENGINEERING.md), [docs/BASELINES.md](docs/BASELINES.md), and [docs/NEURAL_NETWORK.md](docs/NEURAL_NETWORK.md).

## Setup (Windows PowerShell)

Run from this folder.

```powershell
conda create -n sentinel-ai python=3.11   # skip if it already exists
conda activate sentinel-ai
# Install CUDA-enabled PyTorch first (RTX 3050 Laptop GPU, CUDA 13.x driver)
python -m pip install "torch>=2.4,<3" --index-url https://download.pytorch.org/whl/cu130
python -m pip install -r requirements.txt
```

On a CPU-only machine, skip the `--index-url` line and install directly from `requirements.txt`.

## Dataset

[PhiUSIIL Phishing URL Dataset](https://archive.ics.uci.edu/dataset/967/phiusiil+phishing+url+dataset) (UCI id 967, CC BY 4.0), by Arvind Prasad and Shalini Chandra.

The data is not committed and is never edited. On this machine it is stored at `C:\Users\maury\sentinel-data\PhiUSIIL_Phishing_URL_Dataset.csv` (or place a copy in `data/raw/`, which is git-ignored). Note: the CSV has a UTF-8 BOM on the first column (`FILENAME`), so load it with `encoding="utf-8-sig"`.

Checked on 2026-12-30: 235,795 rows, 56 columns.

| Raw label | Meaning | Rows | Label in this project |
|---|---|---|---|
| 1 | legitimate | 134,850 | 0 |
| 0 | phishing | 100,945 | 1 |

The meaning of the raw labels comes from UCI's description; the row counts match it.

## Roadmap

1. Planning
2. Dataset inspection and EDA
3. Baseline models
4. PyTorch neural network
5. Inference
6. FastAPI
7. Basic UI
8. Documentation and integration readiness
