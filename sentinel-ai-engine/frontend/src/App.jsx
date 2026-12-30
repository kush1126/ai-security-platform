import React, { useEffect, useMemo, useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Legend,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import {
  API_BASE,
  batchPredictUrls,
  getFeatureImportance,
  getHealth,
  getMetrics,
  getModelInfo,
  predictUrl,
} from "./api.js";

const MODEL_OPTIONS = [
  { id: "pytorch_mlp", label: "PyTorch MLP (14.9k params)" },
  { id: "xgboost", label: "XGBoost (TreeSHAP)" },
  { id: "random_forest", label: "Random Forest" },
  { id: "logistic_regression", label: "Logistic Regression" },
];

const MODE_OPTIONS = [
  { id: "stripped", label: "stripped (35 feats — recommended)" },
  { id: "full", label: "full (38 feats — includes https/www)" },
  { id: "host_only", label: "host_only (9 feats — pure hostname)" },
];

// RFC 2606 / RFC 5737 synthetic URLs only (never clickable, never fetched).
const SYNTHETIC_EXAMPLES = [
  { label: "Bare example", url: "https://www.example.com" },
  { label: "Deep-link bias test", url: "https://example.com/docs/getting-started" },
  { label: "IP + port + login", url: "http://192.0.2.1:8080/login/verify%20account" },
  { label: "Subdomain + query", url: "https://sub.example.co.uk/update?id=123" },
];

const MODEL_COLORS = {
  logistic_regression: "#64748b",
  random_forest: "#22c55e",
  xgboost: "#3b82f6",
  pytorch_mlp: "#f97316",
};

const MODEL_SHORT = {
  logistic_regression: "LogReg",
  random_forest: "Random Forest",
  xgboost: "XGBoost",
  pytorch_mlp: "PyTorch MLP",
};

function fmtPct(v) {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return `${(v * 100).toFixed(2)}%`;
}

function fmtNum(v, digits = 4) {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return Number(v).toFixed(digits);
}

function fmtBytes(bytes) {
  if (!bytes && bytes !== 0) return "—";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MiB`;
}

export default function App() {
  const [tab, setTab] = useState("scanner");
  const [modelName, setModelName] = useState("pytorch_mlp");
  const [featureMode, setFeatureMode] = useState("stripped");
  const [customThresholdEnabled, setCustomThresholdEnabled] = useState(false);
  const [customThreshold, setCustomThreshold] = useState(0.5);

  const [health, setHealth] = useState(null);
  const [apiError, setApiError] = useState("");
  const [modelInfo, setModelInfo] = useState(null);
  const [metricsData, setMetricsData] = useState(null);
  const [importanceData, setImportanceData] = useState(null);
  const [compMetric, setCompMetric] = useState("val_pr_auc");

  const [scanMode, setScanMode] = useState("single");
  const [urlInput, setUrlInput] = useState("https://www.example.com");
  const [batchInput, setBatchInput] = useState(SYNTHETIC_EXAMPLES.map((e) => e.url).join("\n"));
  const [scanning, setScanning] = useState(false);
  const [scanError, setScanError] = useState("");
  const [singleResult, setSingleResult] = useState(null);
  const [batchResult, setBatchResult] = useState(null);

  useEffect(() => {
    let active = true;
    getHealth()
      .then((h) => {
        if (!active) return;
        setHealth(h);
        setApiError("");
      })
      .catch((err) => {
        if (!active) return;
        setHealth(null);
        setApiError(`Cannot reach FastAPI at ${API_BASE} (${err.message}). Start python scripts/run_api.py.`);
      });
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    let active = true;
    Promise.all([
      getModelInfo(modelName, featureMode),
      getMetrics(modelName, featureMode, true),
      getFeatureImportance(modelName, featureMode),
    ])
      .then(([info, met, imp]) => {
        if (!active) return;
        setModelInfo(info);
        setMetricsData(met);
        setImportanceData(imp);
        if (!customThresholdEnabled) {
          setCustomThreshold(Number(info.selected_threshold.toFixed(3)));
        }
        setApiError("");
      })
      .catch((err) => {
        if (!active) return;
        setApiError(`Failed loading model metadata: ${err.message}`);
      });
    return () => {
      active = false;
    };
  }, [modelName, featureMode]);

  async function handleSingleScan(e) {
    if (e) e.preventDefault();
    setScanError("");
    setScanning(true);
    try {
      const payload = {
        url: urlInput,
        model_name: modelName,
        feature_mode: featureMode,
        top_k: 8,
      };
      if (customThresholdEnabled) payload.threshold = Number(customThreshold);
      const res = await predictUrl(payload);
      setSingleResult(res);
    } catch (err) {
      setScanError(err.message);
    } finally {
      setScanning(false);
    }
  }

  async function handleBatchScan(e) {
    if (e) e.preventDefault();
    setScanError("");
    const urls = batchInput
      .split(/\r?\n/)
      .map((s) => s.trim())
      .filter(Boolean);
    if (!urls.length) {
      setScanError("Enter at least one URL (one per line).");
      return;
    }
    setScanning(true);
    try {
      const payload = {
        urls,
        model_name: modelName,
        feature_mode: featureMode,
        top_k: 4,
      };
      if (customThresholdEnabled) payload.threshold = Number(customThreshold);
      const res = await batchPredictUrls(payload);
      setBatchResult(res);
    } catch (err) {
      setScanError(err.message);
    } finally {
      setScanning(false);
    }
  }

  const contributionChartData = useMemo(() => {
    if (!singleResult?.explanation?.top_contributors) return [];
    return singleResult.explanation.top_contributors
      .map((c) => ({
        feature: c.feature,
        value: c.value,
        score: c.contribution !== null ? c.contribution : c.global_importance || 0,
        isLocal: c.contribution !== null,
        direction: c.direction,
      }))
      .reverse();
  }, [singleResult]);

  const comparisonChartData = useMemo(() => {
    const rows = metricsData?.comparison || [];
    return ["full", "stripped", "host_only"].map((mode) => {
      const entry = { mode };
      for (const r of rows) {
        if (r.feature_mode === mode) {
          entry[r.model_name] = r[compMetric];
        }
      }
      return entry;
    });
  }, [metricsData, compMetric]);

  const permImportanceData = useMemo(() => {
    const rows = importanceData?.val_permutation_importance_top15 || [];
    return rows.slice(0, 12).map((r) => ({ ...r })).reverse();
  }, [importanceData]);

  const nativeImportanceData = useMemo(() => {
    const rows = importanceData?.native_feature_importance || [];
    return rows.slice(0, 12).map((r) => ({ ...r })).reverse();
  }, [importanceData]);

  const activeTestMetrics = metricsData?.test_metrics_val_f1_threshold;
  const activeValMetrics = metricsData?.val_metrics_val_f1_threshold;

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand">
          <div className="brand-dot" aria-hidden="true" />
          <div>
            <h1>Sentinel AI Engine</h1>
            <p className="subtitle">Internal Test UI — Offline AI Module (Not the Main Platform Dashboard)</p>
          </div>
        </div>
        <div className="status-pills">
          <span className={`pill ${health ? "pill-ok" : "pill-err"}`}>
            {health ? `API OK · offline_only` : "API Offline"}
          </span>
          {modelInfo && (
            <span className="pill pill-neutral">
              {modelInfo.n_features} features · schema v{modelInfo.feature_schema_version}
            </span>
          )}
        </div>
      </header>

      {apiError && <div className="banner banner-err">{apiError}</div>}

      <section className="controls-bar">
        <div className="control-group">
          <label htmlFor="model-select">Model</label>
          <select
            id="model-select"
            value={modelName}
            onChange={(e) => setModelName(e.target.value)}
          >
            {MODEL_OPTIONS.map((opt) => (
              <option key={opt.id} value={opt.id}>
                {opt.label}
              </option>
            ))}
          </select>
        </div>

        <div className="control-group">
          <label htmlFor="mode-select">Feature Mode</label>
          <select
            id="mode-select"
            value={featureMode}
            onChange={(e) => setFeatureMode(e.target.value)}
          >
            {MODE_OPTIONS.map((opt) => (
              <option key={opt.id} value={opt.id}>
                {opt.label}
              </option>
            ))}
          </select>
        </div>

        <div className="control-group threshold-group">
          <label className="checkbox-label">
            <input
              type="checkbox"
              checked={customThresholdEnabled}
              onChange={(e) => setCustomThresholdEnabled(e.target.checked)}
            />
            Override threshold ({customThresholdEnabled ? Number(customThreshold).toFixed(3) : modelInfo ? `val ${modelInfo.selected_threshold.toFixed(3)}` : "val"})
          </label>
          <input
            type="range"
            min="0.01"
            max="0.99"
            step="0.005"
            disabled={!customThresholdEnabled}
            value={customThreshold}
            onChange={(e) => setCustomThreshold(Number(e.target.value))}
          />
        </div>
      </section>

      <nav className="tabs" role="tablist">
        <button
          className={`tab ${tab === "scanner" ? "tab-active" : ""}`}
          onClick={() => setTab("scanner")}
          role="tab"
        >
          URL Scanner
        </button>
        <button
          className={`tab ${tab === "comparison" ? "tab-active" : ""}`}
          onClick={() => setTab("comparison")}
          role="tab"
        >
          Model Comparison &amp; Metrics
        </button>
        <button
          className={`tab ${tab === "importance" ? "tab-active" : ""}`}
          onClick={() => setTab("importance")}
          role="tab"
        >
          Feature Importance
        </button>
      </nav>

      {tab === "scanner" && (
        <main className="panel-grid">
          <section className="card span-full">
            <div className="card-header-row">
              <h2>Offline URL Inspection</h2>
              <div className="segmented">
                <button
                  type="button"
                  className={scanMode === "single" ? "seg-active" : ""}
                  onClick={() => setScanMode("single")}
                >
                  Single URL
                </button>
                <button
                  type="button"
                  className={scanMode === "batch" ? "seg-active" : ""}
                  onClick={() => setScanMode("batch")}
                >
                  Batch (max 500)
                </button>
              </div>
            </div>

            {scanMode === "single" ? (
              <form onSubmit={handleSingleScan} className="scan-form">
                <input
                  type="text"
                  className="url-input mono"
                  value={urlInput}
                  onChange={(e) => setUrlInput(e.target.value)}
                  placeholder="https://www.example.com"
                  aria-label="URL string to analyze offline"
                />
                <button type="submit" className="btn-primary" disabled={scanning || !urlInput.trim()}>
                  {scanning ? "Scoring..." : "Analyze Offline"}
                </button>
              </form>
            ) : (
              <form onSubmit={handleBatchScan} className="batch-form">
                <textarea
                  className="batch-textarea mono"
                  rows={5}
                  value={batchInput}
                  onChange={(e) => setBatchInput(e.target.value)}
                  placeholder="One URL per line (never fetched or visited)"
                />
                <button type="submit" className="btn-primary" disabled={scanning}>
                  {scanning ? "Scoring batch..." : "Analyze Batch Offline"}
                </button>
              </form>
            )}

            {scanMode === "single" && (
              <div className="chip-row">
                <span className="chip-label">Synthetic examples:</span>
                {SYNTHETIC_EXAMPLES.map((ex) => (
                  <button
                    key={ex.url}
                    type="button"
                    className="chip"
                    onClick={() => setUrlInput(ex.url)}
                  >
                    {ex.label}
                  </button>
                ))}
              </div>
            )}

            <p className="safe-note">
              Submitted URLs are never visited, resolved, or rendered as clickable links.
            </p>
            {scanError && <div className="banner banner-err">{scanError}</div>}
          </section>

          {scanMode === "single" && singleResult && (
            <>
              <section className="card">
                <h2>Verdict</h2>
                <div className={`verdict-box ${singleResult.is_phishing ? "verdict-phish" : "verdict-legit"}`}>
                  <div>
                    <div className="verdict-label">{singleResult.label.toUpperCase()}</div>
                    <div className="verdict-url mono">{singleResult.url}</div>
                  </div>
                  <div className="verdict-prob">{fmtPct(singleResult.probability)}</div>
                </div>

                <div className="prob-bar-track">
                  <div
                    className={`prob-bar-fill ${singleResult.is_phishing ? "fill-phish" : "fill-legit"}`}
                    style={{ width: `${Math.min(100, Math.max(0, singleResult.probability * 100))}%` }}
                  />
                  <div
                    className="prob-bar-threshold"
                    style={{ left: `${singleResult.threshold_used * 100}%` }}
                    title={`Threshold ${singleResult.threshold_used}`}
                  />
                </div>

                <div className="kv-grid">
                  <div>
                    <span>Risk band</span>
                    <strong className="upper">{singleResult.risk_band}</strong>
                  </div>
                  <div>
                    <span>Threshold</span>
                    <strong className="mono">{fmtNum(singleResult.threshold_used, 3)}</strong>
                  </div>
                  <div>
                    <span>Raw logit / margin</span>
                    <strong className="mono">
                      {singleResult.logit === null ? "N/A (RF)" : fmtNum(singleResult.logit, 4)}
                    </strong>
                  </div>
                  <div>
                    <span>Latency</span>
                    <strong className="mono">{fmtNum(singleResult.inference_ms, 2)} ms</strong>
                  </div>
                  <div>
                    <span>Model</span>
                    <strong className="mono">{singleResult.model_name}</strong>
                  </div>
                  <div>
                    <span>Feature mode</span>
                    <strong className="mono">{singleResult.feature_mode}</strong>
                  </div>
                </div>

                {singleResult.warnings?.length > 0 && (
                  <div className="banner banner-warn">
                    <strong>Dataset-Bias Warnings:</strong>
                    <ul>
                      {singleResult.warnings.map((w, idx) => (
                        <li key={idx}>{w}</li>
                      ))}
                    </ul>
                  </div>
                )}
              </section>

              <section className="card">
                <h2>
                  Feature Explanation{" "}
                  <span className="badge mono">{singleResult.explanation.method}</span>
                </h2>
                <p className="muted-sm">{singleResult.explanation.note}</p>
                <div className="chart-box">
                  <ResponsiveContainer width="100%" height={300}>
                    <BarChart
                      data={contributionChartData}
                      layout="vertical"
                      margin={{ top: 8, right: 20, left: 24, bottom: 8 }}
                    >
                      <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                      <XAxis type="number" stroke="#94a3b8" fontSize={12} />
                      <YAxis
                        type="category"
                        dataKey="feature"
                        width={165}
                        stroke="#cbd5e1"
                        fontSize={11}
                      />
                      <ReferenceLine x={0} stroke="#475569" />
                      <Tooltip
                        contentStyle={{ background: "#0f172a", border: "1px solid #334155", borderRadius: 8 }}
                        formatter={(val, _name, item) => [
                          `${Number(val).toFixed(4)} (raw=${item.payload.value})`,
                          item.payload.isLocal ? "Contribution" : "Global Gini",
                        ]}
                      />
                      <Bar dataKey="score" radius={[0, 4, 4, 0]}>
                        {contributionChartData.map((entry, idx) => (
                          <Cell
                            key={idx}
                            fill={
                              !entry.isLocal
                                ? "#64748b"
                                : entry.score >= 0
                                  ? "#ef4444"
                                  : "#14b8a6"
                            }
                          />
                        ))}
                      </Bar>
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              </section>
            </>
          )}

          {scanMode === "batch" && batchResult && (
            <section className="card span-full">
              <div className="card-header-row">
                <h2>Batch Results</h2>
                <div className="status-pills">
                  <span className="pill pill-neutral">{batchResult.count} total</span>
                  <span className="pill pill-err">{batchResult.phishing_count} phishing</span>
                  <span className="pill pill-ok">{batchResult.legitimate_count} legitimate</span>
                </div>
              </div>
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Label</th>
                      <th>Prob.</th>
                      <th>Band</th>
                      <th>URL (plain text, non-clickable)</th>
                      <th>Warnings</th>
                    </tr>
                  </thead>
                  <tbody>
                    {batchResult.predictions.map((p, idx) => (
                      <tr key={idx}>
                        <td>
                          <span className={`tag ${p.is_phishing ? "tag-phish" : "tag-legit"}`}>
                            {p.label}
                          </span>
                        </td>
                        <td className="mono">{fmtPct(p.probability)}</td>
                        <td className="upper">{p.risk_band}</td>
                        <td className="mono break-all">{p.url}</td>
                        <td>{p.warnings.length}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          )}
        </main>
      )}

      {tab === "comparison" && metricsData && (
        <main className="panel-grid">
          <section className="card span-full">
            <div className="card-header-row">
              <h2>4-Model Ablation Comparison (Domain-Aware Split)</h2>
              <select value={compMetric} onChange={(e) => setCompMetric(e.target.value)}>
                <option value="val_pr_auc">Val PR-AUC (selection metric)</option>
                <option value="test_pr_auc">Test PR-AUC (reported)</option>
                <option value="test_roc_auc">Test ROC-AUC (reported)</option>
                <option value="test_f1">Test F1 (@ val max-F1 thr)</option>
              </select>
            </div>
            <div className="chart-box">
              <ResponsiveContainer width="100%" height={300}>
                <BarChart data={comparisonChartData} margin={{ top: 10, right: 20, left: 0, bottom: 5 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                  <XAxis dataKey="mode" stroke="#cbd5e1" />
                  <YAxis domain={[0.6, 1.02]} stroke="#94a3b8" />
                  <Tooltip
                    contentStyle={{ background: "#0f172a", border: "1px solid #334155", borderRadius: 8 }}
                    formatter={(val) => Number(val).toFixed(4)}
                  />
                  <Legend />
                  {Object.keys(MODEL_COLORS).map((m) => (
                    <Bar key={m} dataKey={m} name={MODEL_SHORT[m]} fill={MODEL_COLORS[m]} radius={[4, 4, 0, 0]} />
                  ))}
                </BarChart>
              </ResponsiveContainer>
            </div>
          </section>

          <section className="card">
            <h2>Active Model Metrics ({modelName} · {featureMode})</h2>
            {modelInfo && (
              <p className="muted-sm">
                Size: {fmtBytes(modelInfo.model_size_bytes)}
                {modelInfo.total_params ? ` · Params: ${modelInfo.total_params.toLocaleString()}` : ""}
                {modelInfo.best_epoch ? ` · Best epoch: ${modelInfo.best_epoch}/${modelInfo.epochs_run}` : ""}
                {" · "}Val threshold: {fmtNum(metricsData.selected_threshold, 3)}
              </p>
            )}
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Metric</th>
                    <th>Validation</th>
                    <th>Test (reported)</th>
                  </tr>
                </thead>
                <tbody>
                  {["accuracy", "precision", "recall", "f1", "specificity", "fpr", "fnr", "roc_auc", "pr_auc"].map(
                    (k) => (
                      <tr key={k}>
                        <td className="mono">{k}</td>
                        <td className="mono">{fmtNum(activeValMetrics?.[k], 4)}</td>
                        <td className="mono">{fmtNum(activeTestMetrics?.[k], 4)}</td>
                      </tr>
                    )
                  )}
                </tbody>
              </table>
            </div>
          </section>

          <section className="card">
            <h2>Test Confusion Matrix (@ val max-F1 thr)</h2>
            {activeTestMetrics?.confusion_matrix && (
              <div className="cm-grid">
                <div className="cm-cell cm-good">
                  <span>TN (Legit → Legit)</span>
                  <strong>{activeTestMetrics.confusion_matrix.tn.toLocaleString()}</strong>
                </div>
                <div className="cm-cell cm-bad">
                  <span>FP (Legit → Phish)</span>
                  <strong>{activeTestMetrics.confusion_matrix.fp.toLocaleString()}</strong>
                </div>
                <div className="cm-cell cm-bad">
                  <span>FN (Phish → Legit)</span>
                  <strong>{activeTestMetrics.confusion_matrix.fn.toLocaleString()}</strong>
                </div>
                <div className="cm-cell cm-good">
                  <span>TP (Phish → Phish)</span>
                  <strong>{activeTestMetrics.confusion_matrix.tp.toLocaleString()}</strong>
                </div>
              </div>
            )}
            <p className="muted-sm" style={{ marginTop: "1rem" }}>
              Security operating point (<code className="mono">val FPR &lt;= 1%</code> thr ={" "}
              <strong className="mono">{fmtNum(metricsData.alt_threshold_fpr_le_1pct, 3)}</strong>): test
              recall <strong className="mono">{fmtNum(metricsData.test_metrics_fpr_le_1pct?.recall, 4)}</strong>,
              test FPR <strong className="mono">{fmtNum(metricsData.test_metrics_fpr_le_1pct?.fpr, 4)}</strong>.
            </p>
          </section>

          <section className="card span-full">
            <h2>All 12 Runs Summary</h2>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Mode</th>
                    <th>Model</th>
                    <th>Feats</th>
                    <th>Size</th>
                    <th>Val PR-AUC</th>
                    <th>Val F1</th>
                    <th>Test PR-AUC</th>
                    <th>Test ROC-AUC</th>
                    <th>Test F1</th>
                    <th>Test FPR</th>
                    <th>Test FNR</th>
                  </tr>
                </thead>
                <tbody>
                  {(metricsData.comparison || []).map((r) => (
                    <tr
                      key={`${r.feature_mode}-${r.model_name}`}
                      className={
                        r.feature_mode === featureMode && r.model_name === modelName ? "row-active" : ""
                      }
                    >
                      <td className="mono">{r.feature_mode}</td>
                      <td className="mono">{r.model_name}</td>
                      <td className="mono">{r.n_features}</td>
                      <td className="mono">{fmtBytes(r.model_size_bytes)}</td>
                      <td className="mono">{fmtNum(r.val_pr_auc, 4)}</td>
                      <td className="mono">{fmtNum(r.val_f1, 4)}</td>
                      <td className="mono">{fmtNum(r.test_pr_auc, 4)}</td>
                      <td className="mono">{fmtNum(r.test_roc_auc, 4)}</td>
                      <td className="mono">{fmtNum(r.test_f1, 4)}</td>
                      <td className="mono">{fmtNum(r.test_fpr, 4)}</td>
                      <td className="mono">{fmtNum(r.test_fnr, 4)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </main>
      )}

      {tab === "importance" && importanceData && (
        <main className="panel-grid">
          <section className="card">
            <h2>Validation Permutation Importance ({modelName} · {featureMode})</h2>
            <p className="muted-sm">Mean PR-AUC drop when each feature is shuffled on the validation split.</p>
            <div className="chart-box">
              <ResponsiveContainer width="100%" height={360}>
                <BarChart data={permImportanceData} layout="vertical" margin={{ top: 8, right: 20, left: 24, bottom: 8 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                  <XAxis type="number" stroke="#94a3b8" fontSize={12} />
                  <YAxis type="category" dataKey="feature" width={170} stroke="#cbd5e1" fontSize={11} />
                  <Tooltip
                    contentStyle={{ background: "#0f172a", border: "1px solid #334155", borderRadius: 8 }}
                    formatter={(val, _n, item) => [
                      `${Number(val).toFixed(4)} (±${Number(item.payload.importance_std).toFixed(4)})`,
                      "PR-AUC drop",
                    ]}
                  />
                  <Bar dataKey="importance_mean" fill={MODEL_COLORS[modelName] || "#f97316"} radius={[0, 4, 4, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </section>

          <section className="card">
            <h2>Native Model Importance</h2>
            {nativeImportanceData.length > 0 ? (
              <>
                <p className="muted-sm">Kind: <span className="mono">{nativeImportanceData[0].kind}</span></p>
                <div className="chart-box">
                  <ResponsiveContainer width="100%" height={360}>
                    <BarChart data={nativeImportanceData} layout="vertical" margin={{ top: 8, right: 20, left: 24, bottom: 8 }}>
                      <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                      <XAxis type="number" stroke="#94a3b8" fontSize={12} />
                      <YAxis type="category" dataKey="feature" width={170} stroke="#cbd5e1" fontSize={11} />
                      <Tooltip
                        contentStyle={{ background: "#0f172a", border: "1px solid #334155", borderRadius: 8 }}
                        formatter={(val) => Number(val).toFixed(4)}
                      />
                      <Bar dataKey="importance" fill="#38bdf8" radius={[0, 4, 4, 0]} />
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              </>
            ) : (
              <div className="banner banner-info">
                PyTorch MLP does not expose scalar native split/coefficient weights; use the validation
                permutation chart on the left for global attribution and the URL Scanner for exact per-URL
                <code className="mono"> gradient × standardized input</code> contributions.
              </div>
            )}
          </section>
        </main>
      )}
    </div>
  );
}
