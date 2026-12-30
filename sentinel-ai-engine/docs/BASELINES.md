# Baseline Models Report — Phase 3

All three baseline families (**Logistic Regression**, **Random Forest**, and **XGBoost**) were trained and evaluated on the exact saved domain-aware split (`data/splits/domain_split_v1.csv`, `0` cross-split registered-domain overlap).

## 1. Experimental Setup & Holdout Discipline

- **Feature modes compared:**
  - `full` (`38` features): URL-only features including `is_https`, `is_http`, and `has_www`.
  - `stripped` (`35` features): leading `scheme://` and leading subdomain `www.` stripped **before** computing every feature.
  - `host_only` (`9` features): pure stripped-hostname features (`host_length`, `tld_length`, `subdomain_count`, `is_host_ip`, `has_non_standard_port`, `has_punycode`, `hyphen_count_host`, `host_digit_ratio`, `host_shannon_entropy`) — removes **both** the `https://`/`www.` shortcut and the bare-homepage path/query bias.
- **Deduplication:** `288` exact duplicate URLs removed from `train` only (`164,697 → 164,409`). `val` (`35,163`, `48` exact dup URLs) and `test` (`35,935`, `89` exact dup URLs) kept faithful to the saved split.
- **Preprocessing:** `StandardScaler` inside `sklearn.pipeline.Pipeline` for Logistic Regression, fit on `train` only.
- **Hardware:** XGBoost (`tree_method="hist"`) ran on **CUDA (`RTX 3050 Laptop GPU`)**; Logistic Regression and Random Forest (`n_jobs=-1`) ran on CPU.
- **Selection rule:** Best model per mode (by `val` PR-AUC) and operating thresholds (`max F1` and `FPR <= 1%`) were selected strictly on **`val`**. `test` was evaluated once solely for reporting.
- **Seed:** `42`.

## 2. Full Comparison Table (`val` and `test` at `val`-tuned max-F1 threshold)

### `full` mode (38 features — includes `https://` & `www.` shortcuts)

| Model | Fit (s) | Size | Val thr | Val PR-AUC | Val F1 | Test Acc | Test Prec | Test Rec | Test F1 | Test Spec | Test FPR | Test FNR | Test ROC-AUC | Test PR-AUC |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Logistic Regression | 0.37 | 2.5 KB | 0.361 | 0.9985 | 0.9966 | 0.9969 | 0.9968 | 0.9962 | 0.9965 | 0.9975 | 0.0025 | 0.0038 | 0.9988 | 0.9991 |
| **Random Forest** *(val best)* | 13.73 | 24.6 MiB | 0.634 | **0.9985** | **0.9969** | 0.9984 | 1.0000 | 0.9962 | **0.9981** | 1.0000 | 0.0000 | 0.0038 | **0.9988** | **0.9991** |
| XGBoost | 1.72 | 877 KB | 0.485 | 0.9985 | 0.9969 | 0.9982 | 0.9996 | 0.9964 | 0.9980 | 0.9997 | 0.0003 | 0.0036 | 0.9987 | 0.9991 |

### `stripped` mode (35 features — scheme & leading `www.` removed before extraction)

| Model | Fit (s) | Size | Val thr | Val PR-AUC | Val F1 | Test Acc | Test Prec | Test Rec | Test F1 | Test Spec | Test FPR | Test FNR | Test ROC-AUC | Test PR-AUC |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Logistic Regression | 0.65 | 2.4 KB | 0.342 | 0.8861 | 0.7998 | 0.8913 | 0.9276 | 0.8149 | 0.8676 | 0.9506 | 0.0494 | 0.1851 | 0.9162 | 0.9327 |
| Random Forest | 11.53 | 158.8 MiB | 0.366 | 0.8992 | 0.8067 | 0.8890 | 0.9136 | 0.8241 | 0.8666 | 0.9394 | 0.0606 | 0.1759 | 0.9238 | 0.9381 |
| **XGBoost** *(val best)* | 1.78 | 1.2 MiB | 0.347 | **0.9036** | **0.8131** | 0.8898 | 0.9090 | 0.8311 | **0.8683** | 0.9354 | 0.0646 | 0.1689 | **0.9280** | **0.9404** |

### `host_only` mode (9 features — pure stripped hostname, no path/query)

| Model | Fit (s) | Size | Val thr | Val PR-AUC | Val F1 | Test Acc | Test Prec | Test Rec | Test F1 | Test Spec | Test FPR | Test FNR | Test ROC-AUC | Test PR-AUC |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Logistic Regression | 0.16 | 1.6 KB | 0.248 | 0.7961 | 0.6906 | 0.7703 | 0.7063 | 0.8126 | 0.7557 | 0.7375 | 0.2625 | 0.1874 | 0.8625 | 0.8825 |
| Random Forest | 7.73 | 168.4 MiB | 0.302 | 0.8176 | 0.7099 | 0.8147 | 0.7839 | 0.7955 | 0.7896 | 0.8296 | 0.1704 | 0.2045 | 0.8789 | 0.8964 |
| **XGBoost** *(val best)* | 1.39 | 1.2 MiB | 0.302 | **0.8252** | **0.7185** | 0.8173 | 0.7853 | 0.8013 | **0.7932** | 0.8298 | 0.1702 | 0.1987 | **0.8851** | **0.9021** |

### Confusion Matrices (`stripped` mode, `test` @ `val`-tuned max-F1 threshold)

- **Logistic Regression** (`thr = 0.342`): `TN = 19,225`, `FP = 999`, `FN = 2,908`, `TP = 12,803`
- **Random Forest** (`thr = 0.366`): `TN = 18,999`, `FP = 1,225`, `FN = 2,763`, `TP = 12,948`
- **XGBoost** (`thr = 0.347`): `TN = 18,917`, `FP = 1,307`, `FN = 2,654`, `TP = 13,057`

### Security Operating Point (`val` FPR `<= 1%` threshold, reported on `test`)

| Mode | Model | Val `FPR<=1%` thr | Test Recall | Test FPR | Test Precision | Test F1 |
|---|---|---:|---:|---:|---:|---:|
| `full` | XGBoost | 0.063 | 0.9969 | 0.0053 | 0.9932 | 0.9950 |
| `stripped` | XGBoost | 0.657 | 0.7751 | 0.0114 | 0.9814 | 0.8661 |
| `host_only` | XGBoost | 0.748 | 0.6285 | 0.0100 | 0.9800 | 0.7659 |

*(For reference, default threshold `0.50` on `stripped` XGBoost gives `F1 = 0.8696`, `FPR = 0.0274`, `FNR = 0.2035`.)*

## 3. Key Scientific Takeaways

1. **Shortcut collapse is massive and real:** Removing `https://` and `www.` drops validation F1 from **`0.9969 → 0.8131`** (`-18.38` pts) and validation PR-AUC from **`0.9985 → 0.9036`** (`-9.49` pts). The near-perfect `full` score mostly reflects PhiUSIIL's `https://www.` collection shortcut.
2. **Bare-homepage bias accounts for another large chunk:** Stripping path/query cues (`stripped → host_only`) drops validation F1 another **`-9.46` pts** (`0.8131 → 0.7185`) and validation PR-AUC **`-7.84` pts** (`0.9036 → 0.8252`).
3. **XGBoost dominates efficiency and ranking:** On both `stripped` and `host_only`, XGBoost ranks first in validation PR-AUC/F1 and test ROC-AUC/PR-AUC, trains in **`~1.8s` on CUDA**, and is **`~1.2 MiB`** vs. **`158.8 MiB`** for Random Forest.
4. **Why `stripped` test beats `val`:** Because domain-aware group splitting keeps large multi-tenant phishing hosts intact inside one split, `val` and `test` exhibit modest group-level variance. All selection and threshold choices stayed strictly on `val`.

## 4. Feature Importance & Error Analysis (`stripped` XGBoost)

### Top 5 Native Gain vs. Validation Permutation Importance (PR-AUC drop)

| Feature | Normalized Gain | Val Perm. PR-AUC Drop (± std) |
|---|---:|---:|
| `path_length` | **0.6446** | **0.1057** (± 0.0020) |
| `slash_count` | **0.2721** | 0.0119 (± 0.0007) |
| `subdomain_count` | 0.0206 | **0.0366** (± 0.0011) |
| `path_depth` | 0.0201 | — |
| `dot_count` | 0.0059 | **0.0197** (± 0.0009) |
| `tld_length` | 0.0028 | **0.0161** (± 0.0001) |
| `digit_count` | 0.0104 | **0.0133** (± 0.0007) |

`path_length` + `slash_count` supply **`91.7%`** of XGBoost's normalized split gain because every legitimate PhiUSIIL row is a bare homepage.

### Notable Test Error Slices (`stripped` XGBoost @ `thr = 0.347`, zero raw URLs)

| Slice | Rows | Legit | Phish | FP | FN | FPR | FNR |
|---|---:|---:|---:|---:|---:|---:|---:|
| `has_path` | 11,087 | 0 | 11,087 | 0 | 0 | — | **0.0000** |
| `bare_no_path` | 24,848 | 20,224 | 4,624 | **1,307** | **2,654** | 0.0646 | **0.5740** |
| `has_non_www_subdomain` | 11,155 | 590 | 10,565 | 348 | 99 | **0.5898** | 0.0094 |
| `has_www` | 25,108 | 20,216 | 4,892 | 1,307 | 2,531 | 0.0647 | **0.5174** |
| `no_www` | 10,827 | 8 | 10,819 | 0 | 123 | 0.0000 | 0.0114 |
| `scheme_http` | 6,685 | 0 | 6,685 | 0 | 2,587 | — | 0.3870 |
| `scheme_https` | 29,250 | 20,224 | 9,026 | 1,307 | 67 | 0.0646 | 0.0074 |
| `url_len_le_30` | 22,696 | 15,507 | 7,189 | 1,090 | 2,296 | 0.0703 | 0.3194 |
| `is_host_ip` | 91 | 0 | 91 | 0 | 0 | — | 0.0000 |

Every single false positive (`1,307`) and false negative (`2,654`) occurs on bare-homepage (`bare_no_path`) URLs. Legitimate URLs with non-`www` subdomains suffer a `58.98%` FPR — highlighting why augmenting the legitimate class with real deep-path and subdomain URLs is essential before any production deployment.

## 5. Artifacts Generated (Git-Ignored)

- `data/processed/url_features_{full,stripped}_v1.0.0.npz`
- `artifacts/baselines/{full,stripped,host_only}/{logistic_regression,random_forest,xgboost}/{model.joblib,metadata.json}`
- `artifacts/baselines/phase3_results.json`
- `artifacts/baselines/plots/01_ablation_roc_pr_auc.png` through `06_error_analysis_fp_fn.png`
