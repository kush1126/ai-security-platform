# Integration Contract — **PROVISIONAL**

> **Status: PROVISIONAL.** No teammate interface has been confirmed yet (Ashu's security backend, Nihar's telemetry pipeline, and the main frontend dashboard are owned by other branches). This document describes **only what Sentinel AI Engine currently exposes** on `feature/kush-ai-engine` so the team can align `shared/contracts/` later without guesswork.

## 1. Service Boundary

- **Owner:** Kush (`feature/kush-ai-engine`, folder `sentinel-ai-engine/`).
- **Standalone base URL (local dev):** `http://127.0.0.1:8000` (OpenAPI spec live at `/openapi.json`, interactive docs at `/docs`).
- **Network behavior:** Strictly offline — accepts URL strings, never visits/resolves/fetches them.
- **Stateless:** No database, authentication, or telemetry storage inside this module.

## 2. Implemented Endpoints Offered to Teammates

| Method | Path | Request Body / Query | Response Summary |
|---|---|---|---|
| `GET` | `/health` | None | `status`, `service`, `default_model`, `default_feature_mode`, `loaded_models`, `offline_only`, `feature_schema_version` |
| `GET` | `/model-info` | `?model_name=&feature_mode=` | Active schema (`feature_names`, `n_features`, `include_scheme_and_www`), `selected_threshold`, `alt_threshold_fpr_le_1pct`, `total_params` (MLP) |
| `GET` | `/metrics` | `?model_name=&feature_mode=&include_comparison=` | Validation & test metrics (`@0.5`, `@val max-F1`, `@val FPR<=1%`) and optional 12-row `comparison` array |
| `GET` | `/feature-importance` | `?model_name=&feature_mode=` | Top-15 validation permutation importances and native importances |
| `POST` | `/predict` | `{url, model_name?, feature_mode?, threshold?, top_k?}` | `is_phishing`, `label`, `probability`, `logit`, `threshold_used`, `risk_band`, `warnings[]`, `explanation{method, base_value, note, top_contributors[]}`, `inference_ms` |
| `POST` | `/batch-predict` | `{urls[1..500], model_name?, feature_mode?, threshold?, top_k?}` | `count`, `phishing_count`, `legitimate_count`, `model_name`, `feature_mode`, `threshold_used`, `predictions[]` |

### Error Format
- `422`: Pydantic validation failure (blank/oversized/control-char URL, extra JSON keys, batch `> 500`, invalid enum/range).
- `404`: Requested `(model_name, feature_mode)` artifact bundle is not trained/present on disk.
- `400`: Schema version or feature order mismatch detected at load time.

## 3. Recommended Integration Pattern (Pending Team Confirmation)

```text
Main Frontend (4th member)
    --> Security Backend (Ashu)  [auth, rate limiting, logging, orchestration]
        --> POST /predict or /batch-predict on Sentinel AI Engine (Kush)
        --> Telemetry / Data Service (Nihar) [if URLs come from telemetry feeds]
```

**Important for consumers:**
- Always display or log `warnings[]` alongside `probability` / `label` so known PhiUSIIL dataset biases remain visible.
- Never render returned `url` values as clickable hyperlinks.
- Prefer default `feature_mode="stripped"` unless explicitly demonstrating the `full`-mode shortcut ablation.
- If the backend needs low alert volume (`~1%` false positives on PhiUSIIL), query `alt_threshold_fpr_le_1pct` from `/model-info` and pass it as `threshold`.

## 4. Open Questions Before Finalizing `shared/contracts/`

1. **Ashu (Security Backend):** Will the backend call Sentinel AI over HTTP (`/predict`, `/batch-predict`) or import the Python package? What auth header / internal timeout / error envelope does the backend expect?
2. **Nihar (Telemetry):** Does telemetry produce raw URL strings, batches, or pre-parsed hostnames? What throughput / batch size is needed (current cap is `500` URLs/request)?
3. **4th Member (Main Frontend):** Which response fields will the main dashboard display (`risk_band`, `warnings[]`, `explanation.top_contributors[]`, model-comparison metrics)?
4. **Team:** Where should trained model artifacts be hosted/versioned for combined running (avoid committing large binaries or raw datasets into Git)?
