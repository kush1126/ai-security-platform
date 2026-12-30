const API_BASE = (import.meta.env.VITE_API_BASE_URL || "http://127.0.0.1:8000").replace(/\/+$/, "");

async function request(path, options = {}) {
  const resp = await fetch(`${API_BASE}${path}`, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  let body = null;
  try {
    body = await resp.json();
  } catch {
    body = null;
  }
  if (!resp.ok) {
    const detail = body?.detail
      ? typeof body.detail === "string"
        ? body.detail
        : JSON.stringify(body.detail)
      : `HTTP ${resp.status}`;
    throw new Error(detail);
  }
  return body;
}

export function getHealth() {
  return request("/health");
}

export function getModelInfo(modelName, featureMode) {
  const params = new URLSearchParams({ model_name: modelName, feature_mode: featureMode });
  return request(`/model-info?${params.toString()}`);
}

export function getMetrics(modelName, featureMode, includeComparison = true) {
  const params = new URLSearchParams({
    model_name: modelName,
    feature_mode: featureMode,
    include_comparison: String(includeComparison),
  });
  return request(`/metrics?${params.toString()}`);
}

export function getFeatureImportance(modelName, featureMode) {
  const params = new URLSearchParams({ model_name: modelName, feature_mode: featureMode });
  return request(`/feature-importance?${params.toString()}`);
}

export function predictUrl(payload) {
  return request("/predict", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function batchPredictUrls(payload) {
  return request("/batch-predict", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export { API_BASE };
