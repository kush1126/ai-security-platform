# Reproducible Training Guide

All steps run locally on Windows PowerShell inside the `sentinel-ai` conda environment (`Python 3.11.16`, `torch 2.14.1+cu130`). Never edit the raw dataset CSV.

## 1. Environment Setup

```powershell
conda create -n sentinel-ai python=3.11   # skip if already created
conda activate sentinel-ai
python -m pip install "torch>=2.4,<3" --index-url https://download.pytorch.org/whl/cu130
python -m pip install -r requirements.txt
python -m pip check
```

*(On CPU-only machines, omit `--index-url https://download.pytorch.org/whl/cu130`.)*

## 2. Dataset Location

Place `PhiUSIIL_Phishing_URL_Dataset.csv` at `C:\Users\maury\sentinel-data\PhiUSIIL_Phishing_URL_Dataset.csv` (or update `dataset.path` in [configs/default.yaml](../configs/default.yaml)).

## 3. Full Pipeline Execution Order

From `sentinel-ai-engine/`:

```powershell
# Phase 2: validation, offline eTLD+1 split, leakage & shortcut audit, EDA plots (~224s)
python scripts/run_phase2_eda.py

# Phase 3: cache URL features + train/evaluate LogReg, RF, XGBoost x 3 modes (~114s)
python scripts/run_phase3_baselines.py

# Phase 4: train/evaluate PyTorch MLP on CUDA x 3 modes + 4-model comparison (~32s)
python scripts/run_phase4_nn.py

# Phase 5: synthetic offline inference smoke test across all 4 stripped models
python scripts/smoke_phase5_inference.py

# Verify all 36 unit & API integration tests
python -m pytest -v
```

## 4. Reproducibility Controls

- **Global seed:** `42` across Python `random`, NumPy, scikit-learn, XGBoost, PyTorch CPU/CUDA, and cuDNN deterministic flags.
- **Fixed split artifact:** `data/splits/domain_split_v1.csv` (`StratifiedGroupKFold`, `20` folds, `14/3/3` allocation).
- **Deduplication rule:** `288` exact duplicate URLs are dropped from `train` only (`164,697 → 164,409`). `val` (`35,163`) and `test` (`35,935`) remain faithful to the saved split.
- **Feature cache:** `data/processed/url_features_{full,stripped}_v1.0.0.npz` stores exact `feature_names` and schema version; cache automatically rebuilds if schema changes.
- **Zero leakage:** `StandardScaler` is fit on `train` only; early stopping (`patience=6` on `val` `BCEWithLogitsLoss`), threshold selection (`max F1` & `FPR <= 1%`), and best-model selection (`val` PR-AUC) never touch `test`.
