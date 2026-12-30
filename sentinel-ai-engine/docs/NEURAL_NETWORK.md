# PyTorch Neural Network Report — Phase 4

## 1. Architecture (`PhishingMLP`)

Source: `src/sentinel_ai/models/mlp.py`

```text
input_dim -> Linear(input_dim, 128) -> ReLU
          -> Linear(128, 64)        -> ReLU
          -> Linear(64, 32)         -> ReLU
          -> Linear(32, 1)          -> raw logit z
```

- **Loss function:** `torch.nn.BCEWithLogitsLoss()` applied directly to the raw logit $z$.
  - Mathematically combines $\sigma(z) = \frac{1}{1 + e^{-z}}$ and binary cross-entropy using the log-sum-exp trick:
    $$\ell(z, y) = \max(z, 0) - z y + \log(1 + e^{-|z|})$$
  - This avoids numerical overflow/underflow ($\log 0$) when logits have large magnitude.
- **Activation:** $\operatorname{ReLU}(u) = \max(0, u)$ on hidden layers only.
- **Inference:** Sigmoid $\hat{p} = \sigma(z)$ is applied **only** in `predict_proba()` (during validation/test evaluation and production inference), never inside `forward()`.

### Verified Parameter Counts (Computed in Code)

Formula across layer dimensions $(d_0, d_1, d_2, d_3, d_4) = (d_{\text{in}}, 128, 64, 32, 1)$:
$$P = \sum_{l=0}^{3} (d_l d_{l+1} + d_{l+1})$$

| Layer | `full` ($d_{\text{in}} = 38$) | `stripped` ($d_{\text{in}} = 35$) | `host_only` ($d_{\text{in}} = 9$) |
|---|---:|---:|---:|
| `network.0` (`Linear(d_in, 128)`) | `38×128 + 128 = 4,992` | `35×128 + 128 = 4,608` | `9×128 + 128 = 1,280` |
| `network.2` (`Linear(128, 64)`) | `128×64 + 64 = 8,256` | `8,256` | `8,256` |
| `network.4` (`Linear(64, 32)`) | `64×32 + 32 = 2,080` | `2,080` | `2,080` |
| `network.6` (`Linear(32, 1)`) | `32×1 + 1 = 33` | `33` | `33` |
| **Total (all trainable)** | **`15,361`** | **`14,977`** | **`11,649`** |
| Saved `model.pt` size | `63.9 KB` | `62.3 KB` | `48.8 KB` |
| Saved `scaler.joblib` size | `1.5 KB` | `1.4 KB` | `0.8 KB` |

## 2. Training Setup

- **Hardware:** `cuda:0` (`NVIDIA GeForce RTX 3050 Laptop GPU`).
- **Scaling:** `StandardScaler` fit strictly on `train` only, saved as `scaler.joblib` beside `model.pt`.
- **Optimizer:** `AdamW(lr=1e-3, weight_decay=1e-4)`.
- **Batch size / schedule:** `1024`, deterministic shuffled mini-batches (`seed = 42`), `max_epochs = 40`.
- **Early stopping:** patience `6` epochs monitoring validation `BCEWithLogitsLoss`, restoring the exact best validation checkpoint.
- **Thresholds & model selection:** Selected strictly on `val`; `test` evaluated once for reporting only.

| Mode | Params | Best / Run Epochs | Best Val BCE Loss | Train Time (s) | Val thr (`max F1`) |
|---|---:|---:|---:|---:|---:|
| `full` (38) | 15,361 | `10 / 16` | `0.015397` | `7.51` | `0.460` |
| `stripped` (35) | 14,977 | `12 / 18` | `0.341838` | `7.91` | `0.391` |
| `host_only` (9) | 11,649 | `12 / 18` | `0.479012` | `8.10` | `0.361` |

## 3. PyTorch MLP Results (`val` & `test` @ `val`-tuned max-F1 threshold)

| Mode | Val PR-AUC | Val F1 | Test Acc | Test Prec | Test Rec | Test F1 | Test Spec | Test FPR | Test FNR | Test ROC-AUC | Test PR-AUC |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `full` (38) | 0.9985 | 0.9969 | 0.9982 | 0.9997 | 0.9963 | 0.9980 | 0.9998 | 0.0002 | 0.0037 | 0.9987 | 0.9991 |
| `stripped` (35) | **0.9039** | 0.8123 | 0.8852 | 0.9061 | 0.8227 | 0.8624 | 0.9337 | 0.0663 | 0.1773 | 0.9277 | 0.9398 |
| `host_only` (9) | 0.8210 | 0.7174 | 0.8138 | 0.7779 | 0.8036 | 0.7906 | 0.8217 | 0.1783 | 0.1964 | 0.8826 | 0.9001 |

**Confusion matrices on `test` (`@ val max-F1 thr`):**
- `full`: `TN = 20,219`, `FP = 5`, `FN = 58`, `TP = 15,653`
- `stripped`: `TN = 18,884`, `FP = 1,340`, `FN = 2,786`, `TP = 12,925`
- `host_only`: `TN = 16,619`, `FP = 3,605`, `FN = 3,085`, `TP = 12,626`

**Security operating point (`val FPR <= 1%` threshold, reported on `test`):**
- `full` (`thr = 0.024`): recall `0.9970`, FPR `0.0103`, precision `0.9868`, F1 `0.9919`
- `stripped` (`thr = 0.662`): recall `0.7767`, FPR `0.0116`, precision `0.9811`, F1 `0.8670`
- `host_only` (`thr = 0.814`): recall `0.6302`, FPR `0.0099`, precision `0.9802`, F1 `0.7672`

*(Reference `@ 0.50` on `stripped` test: `F1 = 0.8669`, `FPR = 0.0329`, `FNR = 0.2025`.)*

## 4. Complete 4-Model Comparison (Same Domain-Aware Split)

| Mode | Model | Size | Val PR-AUC | Val F1 | Test PR-AUC | Test ROC-AUC | Test F1 |
|---|---|---:|---:|---:|---:|---:|---:|
| `full` (38) | Logistic Regression | 2.5 KB | 0.9985 | 0.9966 | 0.9991 | 0.9988 | 0.9965 |
| `full` (38) | Random Forest | 24.6 MiB | 0.9985 | 0.9969 | 0.9991 | 0.9988 | 0.9981 |
| `full` (38) | XGBoost | 877 KB | 0.9985 | 0.9969 | 0.9991 | 0.9987 | 0.9980 |
| `full` (38) | **PyTorch MLP** ★ | 63.9 KB | **0.9985** | **0.9969** | 0.9991 | 0.9987 | 0.9980 |
| `stripped` (35) | Logistic Regression | 2.4 KB | 0.8861 | 0.7998 | 0.9327 | 0.9162 | 0.8676 |
| `stripped` (35) | Random Forest | 158.8 MiB | 0.8992 | 0.8067 | 0.9381 | 0.9238 | 0.8666 |
| `stripped` (35) | XGBoost | 1.2 MiB | 0.9036 | 0.8131 | 0.9404 | 0.9280 | 0.8683 |
| `stripped` (35) | **PyTorch MLP** ★ | 62.3 KB | **0.9039** | 0.8123 | 0.9398 | 0.9277 | 0.8624 |
| `host_only` (9) | Logistic Regression | 1.6 KB | 0.7961 | 0.6906 | 0.8825 | 0.8625 | 0.7557 |
| `host_only` (9) | Random Forest | 168.4 MiB | 0.8176 | 0.7099 | 0.8964 | 0.8789 | 0.7896 |
| `host_only` (9) | **XGBoost** ★ | 1.2 MiB | **0.8252** | **0.7185** | **0.9021** | **0.8851** | **0.7932** |
| `host_only` (9) | PyTorch MLP | 48.8 KB | 0.8210 | 0.7174 | 0.9001 | 0.8826 | 0.7906 |

★ = ranked #1 by `val` PR-AUC (tie-break: `val` F1).

**Honest takeaway:** On tabular URL features, PyTorch MLP and XGBoost are virtually tied in `stripped` mode (`0.9039` vs. `0.9036` val PR-AUC; `0.9398` vs. `0.9404` test PR-AUC), while XGBoost edges the MLP in `host_only` (`0.8252` vs. `0.8210`). The MLP uses only **`62.3 KB`** on disk (~20× smaller than XGBoost and ~2,600× smaller than Random Forest). Both suffer the exact same PhiUSIIL bare-homepage dataset bias: `100%` of `stripped` MLP test errors (`1,340` FPs, `2,786` FNs) occur on `bare_no_path` URLs, and legitimate non-`www` subdomains have `58.98%` FPR.

## 5. Interpretability Contrast (`stripped` Mode, Val Permutation PR-AUC Drop)

- **PyTorch MLP top 5:** `slash_count` (`0.1785`), `subdomain_count` (`0.0580`), `path_depth` (`0.0355`), `special_char_ratio` (`0.0321`), `url_shannon_entropy` (`0.0307`).
- **XGBoost top 5:** `path_length` (`0.1057`), `subdomain_count` (`0.0366`), `dot_count` (`0.0197`), `tld_length` (`0.0161`), `digit_count` (`0.0133`).

Both models exploit the same underlying bare-homepage signal, but distribute credit differently across collinear path features (`slash_count` vs. `path_length`).

## 6. Generated Artifacts (Git-Ignored)

- `artifacts/neural_network/{full,stripped,host_only}/{model.pt,scaler.joblib,metadata.json}`
- `artifacts/neural_network/phase4_results.json`
- `artifacts/neural_network/plots/01_learning_curves_all_modes.png` through `05_mlp_error_slices_and_importance.png`
