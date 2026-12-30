# Unified Evaluation Report — All 4 Models × 3 Feature Modes

All metrics below come directly from `artifacts/baselines/phase3_results.json` and `artifacts/neural_network/phase4_results.json` on the exact same domain-aware split (`0` cross-split registered-domain overlap; `test` evaluated once strictly for reporting).

## 1. Selection & Holdout Protocol

1. **Primary selection metric:** validation PR-AUC (tie-break: validation F1).
2. **Primary operating threshold:** `max F1` grid search (`0.01..0.99`, `199` steps) on `val` only.
3. **Security operating threshold:** lowest threshold with `FPR <= 1%` on `val` only.
4. **`test` split:** never used for feature exploration, scaling, early stopping, model choice, or threshold choice.

## 2. Full Comparison Matrix (`val`-tuned max-F1 threshold)

| Mode | Model | Val PR-AUC | Val F1 | Test Acc | Test Prec | Test Rec | Test F1 | Test Spec | Test FPR | Test FNR | Test ROC-AUC | Test PR-AUC |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `full` (38) | Logistic Regression | 0.9985 | 0.9966 | 0.9969 | 0.9968 | 0.9962 | 0.9965 | 0.9975 | 0.0025 | 0.0038 | 0.9988 | 0.9991 |
| `full` (38) | Random Forest | 0.9985 | 0.9969 | 0.9984 | 1.0000 | 0.9962 | 0.9981 | 1.0000 | 0.0000 | 0.0038 | 0.9988 | 0.9991 |
| `full` (38) | XGBoost | 0.9985 | 0.9969 | 0.9982 | 0.9996 | 0.9964 | 0.9980 | 0.9997 | 0.0003 | 0.0036 | 0.9987 | 0.9991 |
| `full` (38) | **PyTorch MLP** ★ | **0.9985** | **0.9969** | 0.9982 | 0.9997 | 0.9963 | 0.9980 | 0.9998 | 0.0002 | 0.0037 | 0.9987 | 0.9991 |
| `stripped` (35) | Logistic Regression | 0.8861 | 0.7998 | 0.8913 | 0.9276 | 0.8149 | 0.8676 | 0.9506 | 0.0494 | 0.1851 | 0.9162 | 0.9327 |
| `stripped` (35) | Random Forest | 0.8992 | 0.8067 | 0.8890 | 0.9136 | 0.8241 | 0.8666 | 0.9394 | 0.0606 | 0.1759 | 0.9238 | 0.9381 |
| `stripped` (35) | XGBoost | 0.9036 | 0.8131 | 0.8898 | 0.9090 | 0.8311 | 0.8683 | 0.9354 | 0.0646 | 0.1689 | 0.9280 | 0.9404 |
| `stripped` (35) | **PyTorch MLP** ★ | **0.9039** | 0.8123 | 0.8852 | 0.9061 | 0.8227 | 0.8624 | 0.9337 | 0.0663 | 0.1773 | 0.9277 | 0.9398 |
| `host_only` (9) | Logistic Regression | 0.7961 | 0.6906 | 0.7703 | 0.7063 | 0.8126 | 0.7557 | 0.7375 | 0.2625 | 0.1874 | 0.8625 | 0.8825 |
| `host_only` (9) | Random Forest | 0.8176 | 0.7099 | 0.8147 | 0.7839 | 0.7955 | 0.7896 | 0.8296 | 0.1704 | 0.2045 | 0.8789 | 0.8964 |
| `host_only` (9) | **XGBoost** ★ | **0.8252** | **0.7185** | 0.8173 | 0.7853 | 0.8013 | 0.7932 | 0.8298 | 0.1702 | 0.1987 | 0.8851 | 0.9021 |
| `host_only` (9) | PyTorch MLP | 0.8210 | 0.7174 | 0.8138 | 0.7779 | 0.8036 | 0.7906 | 0.8217 | 0.1783 | 0.1964 | 0.8826 | 0.9001 |

## 3. Confusion Matrices (`stripped` Mode, `test` @ `val` max-F1 thr)

| Model | Threshold | TN | FP | FN | TP |
|---|---:|---:|---:|---:|---:|
| Logistic Regression | 0.342 | 19,225 | 999 | 2,908 | 12,803 |
| Random Forest | 0.366 | 18,999 | 1,225 | 2,763 | 12,948 |
| XGBoost | 0.347 | 18,917 | 1,307 | 2,654 | 13,057 |
| PyTorch MLP | 0.391 | 18,884 | 1,340 | 2,786 | 12,925 |

## 4. Security Operating Point (`val FPR <= 1%` threshold, reported on `test`)

| Mode | Model | `val` thr | Test Recall | Test FPR | Test Precision | Test F1 |
|---|---|---:|---:|---:|---:|---:|
| `stripped` | XGBoost | 0.657 | 0.7751 | 0.0114 | 0.9814 | 0.8661 |
| `stripped` | PyTorch MLP | 0.662 | 0.7767 | 0.0116 | 0.9811 | 0.8670 |
| `host_only` | XGBoost | 0.748 | 0.6285 | 0.0100 | 0.9800 | 0.7659 |
| `host_only` | PyTorch MLP | 0.814 | 0.6302 | 0.0099 | 0.9802 | 0.7672 |

## 5. Summary of Key Findings

- **Shortcut ablation proves why `full` is misleading:** `val` F1 drops `0.9969 → 0.8131` (XGBoost) when `https://` and `www.` are stripped, and `0.8131 → 0.7185` when path/query cues are removed (`host_only`).
- **Model efficiency vs. accuracy:** `PyTorch MLP` (`62.3 KB`) and `XGBoost` (`1.2 MiB`) virtually tie on `stripped` (`0.9039` vs. `0.9036` val PR-AUC), while `Random Forest` is `~130×` larger than XGBoost (`158.8 MiB`) and slightly behind in PR-AUC/ROC-AUC.
- **Error concentration:** Across both `stripped` XGBoost and `stripped` MLP, `100%` of test errors occur on `bare_no_path` URLs, and legitimate non-`www` subdomains incur **`58.98%` FPR**.
- See [BASELINES.md](BASELINES.md) and [NEURAL_NETWORK.md](NEURAL_NETWORK.md) for plots, full slice tables, and interpretability contrasts.
