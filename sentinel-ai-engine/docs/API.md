# Sentinel AI Engine — API Reference (Phase 6)

Standalone offline FastAPI service (`src/sentinel_ai/api/app.py`). Submitted URLs are **never** visited, resolved, or fetched.

## Running Locally

```powershell
conda activate sentinel-ai
python scripts/run_api.py
```

- Base URL: `http://127.0.0.1:8000`
- Interactive OpenAPI docs: `http://127.0.0.1:8000/docs`
- Default model/mode: `pytorch_mlp` / `stripped` (`35` URL-only features, `14,977` params, `val`-tuned threshold `0.391`).
- CORS allowlist: localhost Vite dev origins (`http://localhost:5173`, `http://127.0.0.1:5173`, `http://localhost:4173`, `http://127.0.0.1:4173`).

## Endpoints

| Method | Path | Query / Body | Purpose |
|---|---|---|---|
| `GET` | `/health` | — | Service status, default model/mode, loaded predictors, `offline_only: true` |
| `GET` | `/model-info` | `?model_name=&feature_mode=` | Active model schema, feature names & order, parameter count (MLP), thresholds, available models/modes |
| `GET` | `/metrics` | `?model_name=&feature_mode=&include_comparison=false` | Validation & test metrics (`@0.5`, `@val max-F1`, `@val FPR<=1%`) plus optional 12-row 4-model comparison table |
| `GET` | `/feature-importance` | `?model_name=&feature_mode=` | Validation permutation importance (top 15) and native model importances |
| `POST` | `/predict` | JSON `PredictRequest` | Score and locally explain a single URL offline |
| `POST` | `/batch-predict` | JSON `BatchPredictRequest` | Score and explain 1–500 URLs offline in one vectorized call |

Valid `model_name`: `pytorch_mlp`, `xgboost`, `random_forest`, `logistic_regression`.  
Valid `feature_mode`: `stripped` (default), `full`, `host_only`.

## Example Requests (Synthetic URLs Only)

```powershell
curl.exe -s http://127.0.0.1:8000/health

curl.exe -s -X POST http://127.0.0.1:8000/predict `
  -H "Content-Type: application/json" `
  -d '{"url":"https://www.example.com","top_k":5}'

curl.exe -s -X POST http://127.0.0.1:8000/batch-predict `
  -H "Content-Type: application/json" `
  -d '{"urls":["https://www.example.com","https://example.com/docs/getting-started"],"model_name":"xgboost","feature_mode":"stripped","top_k":4}'
```

## Validation & Error Codes

- `422 Unprocessable Entity`: empty/whitespace URL, control characters (`\x00`, `\r`, `\n`, `\t`), URL length `> 4096`, batch empty or `> 500`, threshold outside `[0, 1]`, invalid `model_name`/`feature_mode`, or unexpected extra JSON fields (`extra="forbid"`).
- `404 Not Found`: requested model/mode artifact bundle is missing on disk.
- `400 Bad Request`: artifact schema guard rejected mismatched feature names/order/version.

## Note on Response Warnings

Each prediction includes a `warnings` list that honestly flags known PhiUSIIL training biases (such as `bare_no_path` legitimate bias, non-`www` subdomain FPR, or `full`-mode `https://www.` shortcut reliance).
