# Model Dictionary — All 12 Trained Runs

Every artifact is trained on the exact same saved domain-aware split (`data/splits/domain_split_v1.csv`, seed `42`, `0` domain overlap, `train = 164,409` deduplicated rows, `val = 35,163`, `test = 35,935`) using feature extractor schema `v1.0.0`.

## 1. Feature Modes

| Mode | Features | Scheme / `www.` | Path / Query | Purpose |
|---|---:|---|---|---|
| `stripped` *(default)* | `35` | Stripped **before** extraction | Kept | Fair primary mode without `https://www.` shortcut |
| `full` | `38` | Included (`is_https`, `is_http`, `has_www`) | Kept | Demonstrates shortcut inflation on PhiUSIIL |
| `host_only` | `9` | Stripped **before** extraction | Excluded | Isolates pure hostname signal without bare-homepage bias |

## 2. Model Hyperparameters & Artifact Specs

### `logistic_regression`
- **Pipeline:** `StandardScaler()` (fit on `train` only) → `LogisticRegression(C=1.0, max_iter=1000, solver="lbfgs", random_state=42)`
- **Explanation method:** `coef_x_standardized_input` (exact)
- **Compute:** CPU

### `random_forest`
- **Estimator:** `RandomForestClassifier(n_estimators=300, max_depth=24, min_samples_leaf=2, n_jobs=-1, random_state=42)`
- **Explanation method:** `global_importance_context` (global Gini + raw values)
- **Compute:** CPU

### `xgboost`
- **Estimator:** `XGBClassifier(n_estimators=400, max_depth=6, learning_rate=0.08, subsample=0.8, colsample_bytree=0.8, reg_lambda=1.0, tree_method="hist", eval_metric="logloss", device="cuda", random_state=42)` (switched to `cpu` during inference to avoid device-mismatch warnings)
- **Explanation method:** `xgboost_treeshap` (exact native TreeSHAP)
- **Compute:** RTX 3050 CUDA (train), CPU (serve)

### `pytorch_mlp` *(default serving model in `stripped` mode)*
- **Architecture:** `Linear(d_in, 128) → ReLU → Linear(128, 64) → ReLU → Linear(64, 32) → ReLU → Linear(32, 1)` (raw logit output)
- **Preprocessing:** `StandardScaler()` fit on `train` only (`scaler.joblib`)
- **Training:** `BCEWithLogitsLoss`, `AdamW(lr=1e-3, weight_decay=1e-4)`, `batch_size=1024`, `max_epochs=40`, early stopping `patience=6` on `val` loss, `seed=42`
- **Explanation method:** `gradient_x_standardized_input`
- **Compute:** RTX 3050 CUDA (train), CPU (serve)

## 3. Complete 12-Bundle Registry (Git-Ignored under `artifacts/`)

| Artifact Path (relative to `artifacts/`) | Model | Mode | Params / Trees | Size | Fit (s) | Val thr (`max F1`) | Val thr (`FPR<=1%`) |
|---|---|---|---:|---:|---:|---:|---:|
| `baselines/full/logistic_regression/` | LogReg | `full` | 39 weights+bias | 2.5 KB | 0.37 | 0.361 | 0.038 |
| `baselines/full/random_forest/` | RF | `full` | 300 trees | 24.6 MiB | 13.73 | 0.634 | 0.106 |
| `baselines/full/xgboost/` | XGBoost | `full` | 400 trees | 877 KB | 1.72 | 0.485 | 0.063 |
| `neural_network/full/` | MLP | `full` | 15,361 params | 63.9 KB | 7.51 | 0.460 | 0.024 |
| `baselines/stripped/logistic_regression/` | LogReg | `stripped` | 36 weights+bias | 2.4 KB | 0.65 | 0.342 | 0.670 |
| `baselines/stripped/random_forest/` | RF | `stripped` | 300 trees | 158.8 MiB | 11.53 | 0.366 | 0.692 |
| `baselines/stripped/xgboost/` | XGBoost | `stripped` | 400 trees | 1.2 MiB | 1.78 | 0.347 | 0.657 |
| `neural_network/stripped/` ★ | MLP | `stripped` | 14,977 params | 62.3 KB | 7.91 | 0.391 | 0.662 |
| `baselines/host_only/logistic_regression/` | LogReg | `host_only` | 10 weights+bias | 1.6 KB | 0.16 | 0.248 | 0.856 |
| `baselines/host_only/random_forest/` | RF | `host_only` | 300 trees | 168.4 MiB | 7.73 | 0.302 | 0.776 |
| `baselines/host_only/xgboost/` | XGBoost | `host_only` | 400 trees | 1.2 MiB | 1.39 | 0.302 | 0.748 |
| `neural_network/host_only/` | MLP | `host_only` | 11,649 params | 48.8 KB | 8.10 | 0.361 | 0.814 |

★ = default model served by `PhishingPredictor` and FastAPI (highest validation PR-AUC in `stripped` mode: `0.9039`).
