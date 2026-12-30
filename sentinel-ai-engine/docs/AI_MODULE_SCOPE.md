# AI Module Scope

## Responsibilities (Kush)

Dataset validation, EDA, URL feature extraction, preprocessing, baseline models, a PyTorch neural network, training, evaluation, explainability, inference, a standalone FastAPI service, a small test UI, tests and documentation.

## Excluded

The main web application and dashboard, authentication, databases, telemetry and log collection, network monitoring, SIEM integration, other members' APIs and whole-project deployment.

## Teammate dependencies

None for standalone development. Shared contracts are still pending in the team repository, so no teammate interface is assumed. The integration contract will be agreed in Phase 8 or earlier if the team asks.

## Design decisions

These are agreed rules. None is implemented yet.

1. **URL-only features.** Every feature is computed from the URL string by this module's own code. The same function serves training and prediction.
2. **No network access during prediction.** Submitted URLs are never visited, resolved or fetched. Any domain-suffix list is used offline.
3. **Labels.** Phishing = 1, legitimate = 0 (`target = 1 - raw label`). The raw file stays unchanged.
4. **Consistent schema.** Feature names and order are saved with each model and checked at inference.
5. **No leakage from preprocessing.** Split first, then fit transformations on the training split only.
6. **Domain-aware split.** All URLs with the same registered domain go to one split. Target is 70/15/15, seed 42, with class balance as close as grouping allows. How to group shared hosting platforms will be decided after inspecting the data.
7. **No performance claims before evaluation.** The test split is not used for model or threshold selection.
8. **Compute device.** PyTorch uses CUDA on the RTX 3050 Laptop GPU (4 GB VRAM) when available, with automatic CPU fallback.
9. **Baseline models.** Compare **both** Random Forest and XGBoost alongside Logistic Regression and the PyTorch MLP (`input -> 128 -> 64 -> 32 -> 1 logit`, ReLU, `BCEWithLogitsLoss`).

## Leakage risks to investigate (Phase 2)

These are suspicions to test, not findings.

| Item | Concern | Planned handling |
|---|---|---|
| `URLSimilarityIndex` | May nearly give away the label | Exclude; measure how well it separates the classes and document it |
| `Domain`, `TLD`, raw `URL` | Model may memorise sites | Not used directly as model inputs |
| `TLDLegitimateProb`, `URLCharProb` | Derived from reference data that may overlap test rows | Exclude unless rebuilt from the training split only |
| Webpage-source columns | Require visiting the page | Exclude |
| `FILENAME` | Identifier | Exclude |
| `https://` and `www.` patterns | May reflect how the data was collected, not phishing | Compare results with and without these signals |

## Phase 1 exit criteria

- [x] `README.md`, `.gitignore`, `requirements.txt` and this file reviewed and approved (2026-12-30)
- [x] Dependencies installed in the `sentinel-ai` environment (2026-12-30, verified: `torch 2.14.1+cu130`, CUDA available on RTX 3050 Laptop GPU, `pip check` passed)

No model implementation starts before Phase 2 is approved.
