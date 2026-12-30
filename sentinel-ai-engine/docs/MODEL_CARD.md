# Model Card — Sentinel AI Engine (`pytorch_mlp` / `stripped` v1.0.0)

## Model Details
- **Module / Owner:** Sentinel AI Engine — Kush (AI Engineer, `feature/kush-ai-engine`).
- **Default served model:** `PhishingMLP` (`35 → 128 → 64 → 32 → 1 logit`, ReLU, `BCEWithLogitsLoss`, `14,977` trainable parameters, `62.3 KB` checkpoint + `1.4 KB` `StandardScaler`).
- **Alternative bundled models:** `xgboost` (`stripped`, `1.2 MiB`, TreeSHAP), `random_forest` (`158.8 MiB`), `logistic_regression` (`2.4 KB`), plus `full` (`38`) and `host_only` (`9`) ablation variants.
- **Schema version:** `1.0.0` (URL-only, offline, zero network access).
- **Training date:** 2026-12-30 (`seed = 42`, RTX 3050 Laptop GPU).

## Intended Use
- Educational, research, and prototype cybersecurity triage inside the AI Security Platform college project.
- Scoring submitted URL strings **offline** with human-readable local explanations and dataset-bias warnings.
- Benchmarking classical baselines against a small PyTorch MLP under strict domain-aware evaluation.

## Out-of-Scope / Prohibited Use
- Do **not** deploy as a standalone blocking firewall or sole production security control without retraining on diverse, non-biased real-world legitimate deep-link URLs and fresh phishing feeds.
- Do **not** treat a `legitimate` score as proof that a URL is safe — static lexical features cannot detect compromised benign sites or malicious HTML/JS payloads.
- Do **not** submit sensitive credentials or private internal URLs if shared logs are added later.

## Training & Evaluation Data
- **Source:** PhiUSIIL Phishing URL Dataset (UCI id 967, CC BY 4.0).
- **Rows:** `235,795` (`134,850` legitimate `0`, `100,945` phishing `1`).
- **Split:** Offline registered-domain `StratifiedGroupKFold` (`20` folds → `train 164,409` after removing `288` exact duplicate URLs, `val 35,163`, `test 35,935`; `0` domain overlap).
- **Excluded leakage/fetch columns:** `FILENAME`, raw `URL`/`Domain`/`TLD`, `URLSimilarityIndex` (confirmed leakage, sep. AUC `0.9959`), `URLCharProb`, `TLDLegitimateProb`, and all `29` webpage/fetch-derived columns.

## Quantitative Performance (`stripped`, 35 features, `val thr = 0.391`)
- **Validation:** `PR-AUC = 0.9039`, `ROC-AUC = 0.8896`, `F1 = 0.8123`, `FPR = 0.0648`, `FNR = 0.2561`.
- **Test (one-shot reported):** `PR-AUC = 0.9398`, `ROC-AUC = 0.9277`, `F1 = 0.8624`, `Precision = 0.9061`, `Recall = 0.8227`, `Specificity = 0.9337`, `FPR = 0.0663`, `FNR = 0.1773`.
- **Confusion matrix (`test`):** `TN = 18,884`, `FP = 1,340`, `FN = 2,786`, `TP = 12,925`.
- **Security operating point (`val FPR<=1%`, `thr = 0.662`):** `test Recall = 0.7767`, `test FPR = 0.0116`, `test Precision = 0.9811`.

## Known Limitations & Ethical / Security Risks
See [LIMITATIONS.md](LIMITATIONS.md) for the complete list. Highest-severity caveats:
1. **Bare-homepage legitimate bias:** `100%` of legitimate PhiUSIIL training URLs have `path_length = 0` and `query_length = 0`; legitimate deep links (e.g., `example.com/docs/getting-started`) are routinely over-flagged.
2. **Non-`www` subdomain bias:** `58.98%` FPR on legitimate non-`www` subdomains in `test`.
3. **False negatives on clean-looking phishing:** `bare_no_path` phishing URLs suffer `60.25%` FNR (`stripped` MLP) and `57.40%` FNR (`stripped` XGBoost).
4. **No live verification:** Static URL scoring cannot observe redirects, TLS certs, DNS age, or page content.

## Transparency Controls Built In
- API and UI return structured `warnings` whenever a URL hits a known PhiUSIIL blind spot.
- Local per-URL explanations disclose exact contribution method (`gradient_x_standardized_input`, `xgboost_treeshap`, `coef_x_standardized_input`, or honest `global_importance_context` for Random Forest).
- URLs are never visited, fetched, or rendered as clickable links.
