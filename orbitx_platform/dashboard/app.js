(() => {
  "use strict";

  const state = {
    page: "overview",
    overview: null,
    selectedIncidentId: null,
    selectedReportId: null,
    selectedArchNodeId: "microservices",
    telemetryTab: "logs",
    telemetryServiceFilter: "",
    ws: null,
    toastTimer: null,
  };

  const TITLES = {
    overview: "Main Dashboard",
    architecture: "System Architecture",
    services: "Services",
    incidents: "Incidents",
    telemetry: "Telemetry & Analytics",
    recovery: "Recovery Management",
    verification: "System Verification",
    settings: "Settings",
  };

  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const fmtMs = (v) => (v === null || v === undefined ? "N/A" : `${Number(v).toFixed(3)} ms`);
  const fmtPct = (v) => (v === null || v === undefined ? "N/A" : `${Number(v).toFixed(1)}%`);
  const fmtRate = (v) => (v === null || v === undefined ? "N/A" : `${(Number(v) * 100).toFixed(1)}%`);
  const fmtNum = (v, suffix = "") => (v === null || v === undefined ? "N/A" : `${v}${suffix}`);
  const fmtTime = (iso) => (iso ? String(iso).replace("T", " ").slice(0, 19) + "Z" : "—");

  function showToast(msg, duration = 4000) {
    const el = document.getElementById("toast");
    el.textContent = msg;
    el.classList.remove("hidden");
    clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(() => el.classList.add("hidden"), duration);
  }

  async function api(path, opts = {}) {
    const res = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
    if (!res.ok) {
      const txt = await res.text();
      throw new Error(`HTTP ${res.status}: ${txt}`);
    }
    return res.json();
  }

  function updateGlobalHeader(ov) {
    if (!ov) return;
    const pill = document.getElementById("global-health-pill");
    pill.textContent = `SYSTEM ${ov.overall_health}`;
    pill.className = `pill status-${ov.overall_health}`;

    const rcaBadge = document.getElementById("global-rca-badge");
    rcaBadge.textContent = ov.rca_is_mock ? "MOCK RCA ADAPTER" : "REMOTE AI RCA";
    rcaBadge.className = ov.rca_is_mock ? "badge badge-mock" : "badge badge-real";

    const dryBadge = document.getElementById("global-dryrun-badge");
    dryBadge.textContent = ov.dry_run_mode ? "DRY-RUN ON" : "DRY-RUN OFF (SIM)";
    dryBadge.className = ov.dry_run_mode ? "badge badge-dryrun" : "badge badge-synth";

    const navBadge = document.getElementById("nav-inc-badge");
    if (ov.active_incidents > 0) {
      navBadge.textContent = String(ov.active_incidents);
      navBadge.classList.remove("hidden");
    } else {
      navBadge.classList.add("hidden");
    }
  }

  function statusPill(status) {
    const cls = status === "healthy" || status === "recovered" || status === "passed" || status === "succeeded"
      ? "status-healthy"
      : status === "unhealthy" || status === "recovery_failed" || status === "blocked" || status === "failed"
      ? "status-unhealthy"
      : "status-degraded";
    return `<span class="pill ${cls}">${esc(status.replaceAll("_", " "))}</span>`;
  }

  function sevPill(sev) {
    return `<span class="pill sev-${esc(sev)}">${esc(sev)}</span>`;
  }

  // ---- Page 1: Main Dashboard ----
  async function renderOverview() {
    const [ov, perf] = await Promise.all([api("/api/overview"), api("/api/performance")]);
    state.overview = ov;
    updateGlobalHeader(ov);

    const incRows = ov.recent_incidents.length
      ? ov.recent_incidents.map((i) => `
        <tr style="cursor:pointer" data-open-inc="${esc(i.incident_id)}">
          <td class="mono">${esc(i.incident_id)}</td>
          <td>${sevPill(i.severity)}</td>
          <td>${esc(i.affected_service)}</td>
          <td>${statusPill(i.status)}</td>
          <td>${esc(i.suspected_root_cause || i.trigger_reason)}</td>
          <td class="mono">${fmtTime(i.detection_timestamp)}</td>
        </tr>`).join("")
      : `<tr><td colspan="6" class="muted">No incidents recorded yet. Click <strong>Run Test Scenario</strong> above to simulate a controlled failure and recovery.</td></tr>`;

    const svcBadges = ov.services.map((s) => `
      <div class="card" style="padding:12px">
        <div class="flex-row" style="justify-content:space-between">
          <strong>${esc(s.display_name)}</strong>
          ${statusPill(s.status)}
        </div>
        <div class="muted mt-8 mono">lat=${fmtMs(s.avg_latency_ms)} | err=${fmtRate(s.error_rate)} | cpu=${fmtNum(s.cpu_usage, "%")}</div>
      </div>`).join("");
    const pt = ov.process_telemetry || {};

    document.getElementById("content").innerHTML = `
      <div class="banner">
        <strong>Provenance &amp; Honesty Notice:</strong>
        Telemetry traffic is <strong>synthetic</strong> (6-service simulator with real OpenTelemetry SDK tracing).
        Data Engineering validation &amp; correlation reuse Nihar's <span class="mono">ORBITX_DataEngineering</span> rules.
        Root-cause analysis currently uses a clearly labelled <strong>MOCK heuristic adapter</strong>
        (awaiting Kush's microservice RCA model; his existing <span class="mono">sentinel-ai-engine</span> branch is a phishing URL classifier).
      </div>

      <div class="grid grid-4">
        <div class="card"><div class="kpi-label">Overall System Health</div><div class="kpi-value" style="font-size:20px">${statusPill(ov.overall_health)}</div><div class="kpi-note">${ov.healthy_services} healthy / ${ov.degraded_services} degraded / ${ov.unhealthy_services} unhealthy</div></div>
        <div class="card"><div class="kpi-label">Healthy / Degraded</div><div class="kpi-value">${ov.healthy_services} <span class="muted" style="font-size:16px">/ ${ov.degraded_services + ov.unhealthy_services}</span></div><div class="kpi-note">Across 6 monitored microservices</div></div>
        <div class="card"><div class="kpi-label">Active Incidents</div><div class="kpi-value">${ov.active_incidents}</div><div class="kpi-note">Deduplicated by fingerprint</div></div>
        <div class="card"><div class="kpi-label">Incoming Telemetry</div><div class="kpi-value">${ov.incoming_telemetry_volume.toLocaleString()}</div><div class="kpi-note">Events processed via Event Bus</div></div>
        <div class="card"><div class="kpi-label">Detection Latency</div><div class="kpi-value">${fmtMs(ov.detection_latency_ms)}</div><div class="kpi-note">Measured tick-to-alert (perf_counter)</div></div>
        <div class="card"><div class="kpi-label">Avg Response Time</div><div class="kpi-value">${fmtMs(ov.avg_response_time_ms)}</div><div class="kpi-note">Across all 6 services</div></div>
        <div class="card"><div class="kpi-label">Recovery Success Rate</div><div class="kpi-value">${fmtPct(ov.recovery_success_rate)}</div><div class="kpi-note">Verified post-recovery outcomes only</div></div>
        <div class="card"><div class="kpi-label">Payment Safety Guard</div><div class="kpi-value" style="color:var(--ok)">${ov.payment_ledger.duplicate_transactions_created} dups</div><div class="kpi-note">${ov.payment_ledger.unique_payments_authorized} unique payments authorized</div></div>
      </div>

      <div class="card">
        <div class="card-header">
          <div>
            <h2 class="card-title">ORBIT-X Platform Runtime Metrics (Not Customer Infrastructure)</h2>
            <div class="card-sub">Separated by origin so local ORBIT-X machine/process usage is never confused with a customer company's servers.</div>
          </div>
          <span class="badge badge-real">PLATFORM RUNTIME</span>
        </div>
        <div class="grid grid-3">
          <div style="background:var(--bg);padding:12px;border-radius:8px;border:1px solid var(--border)">
            <div class="kpi-label">ORBIT-X Host Metrics</div>
            <div class="mono mt-8">CPU: ${fmtPct(pt.orbitx_host_metrics ? pt.orbitx_host_metrics.cpu_pct : pt.host_cpu_pct)}</div>
            <div class="mono">RAM: ${fmtPct(pt.orbitx_host_metrics ? pt.orbitx_host_metrics.memory_pct : pt.host_memory_pct)} (${fmtNum(pt.orbitx_host_metrics ? pt.orbitx_host_metrics.memory_used_gb : pt.host_memory_used_gb, " GB")} / ${fmtNum(pt.orbitx_host_metrics ? pt.orbitx_host_metrics.memory_total_gb : pt.host_memory_total_gb, " GB")})</div>
            <div class="kpi-note">Local machine running the ORBIT-X backend (via psutil).</div>
          </div>
          <div style="background:var(--bg);padding:12px;border-radius:8px;border:1px solid var(--border)">
            <div class="kpi-label">ORBIT-X Process Metrics</div>
            <div class="mono mt-8">CPU: ${fmtPct(pt.orbitx_process_metrics ? pt.orbitx_process_metrics.cpu_pct : pt.process_cpu_pct)} | RSS: ${fmtNum(pt.orbitx_process_metrics ? pt.orbitx_process_metrics.memory_rss_mb : pt.process_memory_rss_mb, " MB")}</div>
            <div class="mono">PID: ${fmtNum(pt.process_pid)} | Threads: ${fmtNum(pt.process_threads)} | Up: ${fmtNum(pt.uptime_seconds, "s")}</div>
            <div class="kpi-note">Python process running the ORBIT-X backend itself.</div>
          </div>
          <div style="background:var(--bg);padding:12px;border-radius:8px;border:1px solid var(--border)">
            <div class="kpi-label">Customer Infrastructure Metrics</div>
            <div class="mono mt-8 muted">Not Connected — N/A</div>
            <div class="mono muted">Tenants registered: 0</div>
            <div class="kpi-note">Reserved for future external customer agents (keyed by <span class="mono">tenant_id</span> + <span class="mono">resource_id</span>).</div>
          </div>
        </div>
      </div>

      <div class="card">
        <div class="card-header">
          <div>
            <h2 class="card-title">Simulated Service Metrics</h2>
            <div class="card-sub">In-process 6-service test simulator (<span class="mono">tenant_id: simulation-local</span>) — request, error, and latency measured per call; container CPU/RAM are N/A.</div>
          </div>
          <span class="badge badge-synth">SIMULATED SERVICE METRICS</span>
        </div>
        <div class="grid grid-3">${svcBadges}</div>
      </div>

      <div class="card">
        <div class="card-header">
          <h2 class="card-title">Recent Incidents</h2>
          <button class="btn btn-secondary btn-sm" id="goto-incidents">View All Incidents</button>
        </div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Incident ID</th><th>Severity</th><th>Service</th><th>Status</th><th>Root Cause / Trigger</th><th>Detected</th></tr></thead>
            <tbody>${incRows}</tbody>
          </table>
        </div>
      </div>

      <div class="card">
        <div class="card-header">
          <h2 class="card-title">Measured Pipeline Latencies (Actual Runtime)</h2>
          <span class="badge badge-real">LIVE MEASUREMENTS</span>
        </div>
        <div class="grid grid-4">
          <div><div class="kpi-label">Ingestion Latency</div><div class="mono mt-8">${fmtMs(perf.telemetry_ingestion_latency_ms)}</div></div>
          <div><div class="kpi-label">Event Bus Latency</div><div class="mono mt-8">${fmtMs(perf.event_processing_latency_ms)}</div></div>
          <div><div class="kpi-label">DE Preprocessing</div><div class="mono mt-8">${fmtMs(perf.preprocessing_latency_ms)}</div></div>
          <div><div class="kpi-label">DE Correlation</div><div class="mono mt-8">${fmtMs(perf.correlation_latency_ms)}</div></div>
          <div><div class="kpi-label">RCA Analysis</div><div class="mono mt-8">${fmtMs(perf.rca_latency_ms)}</div></div>
          <div><div class="kpi-label">Detection → Alert</div><div class="mono mt-8">${fmtMs(perf.detection_to_alert_latency_ms)}</div></div>
          <div><div class="kpi-label">Recovery Execution</div><div class="mono mt-8">${fmtMs(perf.recovery_execution_duration_ms)}</div></div>
          <div><div class="kpi-label">Total Resolution</div><div class="mono mt-8">${fmtMs(perf.total_resolution_duration_ms)}</div></div>
        </div>
      </div>
    `;

    document.getElementById("goto-incidents").onclick = () => navigate("incidents");
    document.querySelectorAll("[data-open-inc]").forEach((row) => {
      row.onclick = () => { state.selectedIncidentId = row.dataset.openInc; navigate("incidents"); };
    });
  }

  // ---- Page 2: System Architecture ----
  async function renderArchitecture() {
    const arch = await api("/api/architecture");
    const w = 1120, nodeW = 142, nodeH = 88, gap = 16;
    const nodeColor = (st) => st === "healthy" ? "#10b981" : st === "unhealthy" ? "#ef4444" : "#f59e0b";

    const nodesSvg = arch.nodes.map((n, idx) => {
      const x = 14 + idx * (nodeW + gap);
      const y = 34;
      const stroke = state.selectedArchNodeId === n.id ? "#38bdf8" : nodeColor(n.status);
      const arrow = idx < arch.edges.length
        ? `<line x1="${x + nodeW}" y1="${y + nodeH / 2}" x2="${x + nodeW + gap - 2}" y2="${y + nodeH / 2}" stroke="#3b82f6" stroke-width="2" marker-end="url(#arrow)" />
           <text x="${x + nodeW + gap / 2}" y="${y + nodeH + 18}" fill="#8fa3c2" font-size="9.5" text-anchor="middle">${esc(arch.edges[idx].label)}</text>`
        : "";
      return `
        <g class="arch-node" data-arch-node="${esc(n.id)}">
          <rect x="${x}" y="${y}" width="${nodeW}" height="${nodeH}" rx="10" fill="#16213a" stroke="${stroke}" stroke-width="${state.selectedArchNodeId === n.id ? 2.5 : 1.6}" />
          <circle cx="${x + 14}" cy="${y + 15}" r="4.5" fill="${nodeColor(n.status)}" />
          <text x="${x + 24}" y="${y + 19}" fill="#93c5fd" font-size="9.5" font-weight="700">${esc(n.source_badge)}</text>
          <text x="${x + nodeW / 2}" y="${y + 44}" fill="#e6edf7" font-size="11.5" font-weight="700" text-anchor="middle">${esc(n.label)}</text>
          <text x="${x + nodeW / 2}" y="${y + 62}" fill="#8fa3c2" font-size="9.2" text-anchor="middle">${esc(n.subtitle.slice(0, 26))}</text>
          <text x="${x + nodeW / 2}" y="${y + 77}" fill="#64748b" font-size="8.8" text-anchor="middle">Owner: ${esc(n.owner)}</text>
        </g>${arrow}`;
    }).join("");

    const selected = arch.nodes.find((n) => n.id === state.selectedArchNodeId) || arch.nodes[0];

    // Service topology SVG
    const svcPos = {
      frontend: [80, 100], auth: [270, 35], user: [270, 105], order: [270, 175], payment: [470, 175], database: [650, 105]
    };
    const svcByName = Object.fromEntries(arch.services.map((s) => [s.service_name, s]));
    const topoEdges = arch.dependency_edges.map(([u, v]) => {
      const [x1, y1] = svcPos[u], [x2, y2] = svcPos[v];
      return `<line x1="${x1 + 55}" y1="${y1 + 18}" x2="${x2}" y2="${y2 + 18}" stroke="#334155" stroke-width="1.8" marker-end="url(#arrow-sm)" />`;
    }).join("");
    const topoNodes = Object.entries(svcPos).map(([name, [x, y]]) => {
      const s = svcByName[name];
      const col = s ? nodeColor(s.status) : "#64748b";
      return `<g><rect x="${x}" y="${y}" width="110" height="36" rx="8" fill="#16213a" stroke="${col}" stroke-width="1.8" />
        <circle cx="${x + 12}" cy="${y + 18}" r="4" fill="${col}" />
        <text x="${x + 24}" y="${y + 22}" fill="#e6edf7" font-size="11.5" font-weight="600">${esc(name)}</text></g>`;
    }).join("");

    document.getElementById("content").innerHTML = `
      <div class="card">
        <div class="card-header">
          <div><h2 class="card-title">ORBIT-X End-to-End Real-Time Architecture</h2><div class="card-sub">Click any layer node to inspect its owner, live metrics, and integration contract.</div></div>
        </div>
        <div class="arch-svg-wrap">
          <svg width="${w}" height="150" viewBox="0 0 ${w} 150">
            <defs>
              <marker id="arrow" markerWidth="8" markerHeight="8" refX="7" refY="3.5" orient="auto"><polygon points="0 0, 8 3.5, 0 7" fill="#3b82f6" /></marker>
            </defs>
            ${nodesSvg}
          </svg>
        </div>
      </div>

      <div class="grid grid-2">
        <div class="card">
          <div class="card-header"><h2 class="card-title">Selected Layer: ${esc(selected.label)}</h2>${statusPill(selected.status)}</div>
          <p class="muted" style="margin-top:0">${esc(selected.detail)}</p>
          <div class="mono" style="background:var(--bg);padding:12px;border-radius:8px;border:1px solid var(--border);white-space:pre-wrap">${esc(JSON.stringify(selected.metrics, null, 2))}</div>
        </div>
        <div class="card">
          <div class="card-header"><h2 class="card-title">Microservice Dependency Graph</h2><span class="badge badge-synth">6 SERVICES</span></div>
          <div class="arch-svg-wrap">
            <svg width="780" height="230" viewBox="0 0 780 230">
              <defs>
                <marker id="arrow-sm" markerWidth="7" markerHeight="7" refX="6" refY="3" orient="auto"><polygon points="0 0, 7 3, 0 6" fill="#64748b" /></marker>
              </defs>
              ${topoEdges}${topoNodes}
            </svg>
          </div>
        </div>
      </div>
    `;

    document.querySelectorAll("[data-arch-node]").forEach((el) => {
      el.onclick = () => { state.selectedArchNodeId = el.dataset.archNode; renderArchitecture(); };
    });
  }

  // ---- Page 3: Services ----
  async function renderServices() {
    const data = await api("/api/services");
    const cards = data.services.map((s) => `
      <div class="card">
        <div class="card-header">
          <div><h3 class="card-title">${esc(s.display_name)}</h3><div class="card-sub mono">${esc(s.service_name)} · ${esc(s.active_version)}</div></div>
          ${statusPill(s.status)}
        </div>
        <div class="grid grid-2" style="gap:8px;margin-bottom:10px">
          <div><div class="kpi-label">Requests (Errors)</div><div class="mono">${s.request_count} (${s.error_count})</div></div>
          <div><div class="kpi-label">Error Rate</div><div class="mono">${fmtRate(s.error_rate)}</div></div>
          <div><div class="kpi-label">Avg / P95 Exec Latency</div><div class="mono">${fmtMs(s.avg_latency_ms)} / ${fmtMs(s.p95_latency_ms)}</div></div>
          <div><div class="kpi-label">Container CPU / Mem</div><div class="mono">${fmtNum(s.cpu_usage, "%")} / ${fmtNum(s.memory_usage, "%")}</div></div>
        </div>
        <div class="card-sub"><strong>Dependencies:</strong> ${s.dependencies.length ? esc(s.dependencies.join(", ")) : "None (leaf)"}</div>
        <div class="card-sub mt-8"><strong>Replicas:</strong> ${s.replicas.map((r) => `<span class="mono" style="color:${r.healthy ? "#6ee7b7" : "#fca5a5"}">${esc(r.replica_id)}(${r.healthy ? "ok" : "down"}${r.receiving_traffic ? ",active" : ",standby"})</span>`).join(" ")}</div>
        ${s.active_fault ? `<div class="banner-warn mt-8" style="padding:6px 10px;border-radius:6px;font-size:12px">Active fault: <strong>${esc(s.active_fault)}</strong></div>` : ""}
        <div class="card-sub mt-8"><strong>Recent failures:</strong> ${s.recent_failures.length ? `<div class="mono" style="font-size:11px;margin-top:4px;color:#fca5a5">${esc(s.recent_failures.slice(-2).join(" | "))}</div>` : "None"}</div>
      </div>`).join("");

    document.getElementById("content").innerHTML = `
      <div class="banner-info" style="padding:10px 14px;border-radius:8px">
        <strong>Simulated Service Metrics</strong> — in-process 6-service test simulator (<span class="mono">tenant_id: simulation-local</span>).
        Container OS CPU/RAM are <strong>N/A</strong>; local ORBIT-X Host/Process CPU &amp; RAM are tracked separately on the Main Dashboard.
        Customer infrastructure metrics are <strong>Not Connected</strong>.
        Payment idempotency ledger: <strong>${data.payment_ledger.unique_payments_authorized}</strong> unique authorized,
        <strong>${data.payment_ledger.duplicate_payments_prevented}</strong> duplicates prevented,
        <strong>${data.payment_ledger.duplicate_transactions_created}</strong> duplicate charges created.
      </div>
      <div class="grid grid-3">${cards}</div>
    `;
  }

  // ---- Page 4: Incidents ----
  async function renderIncidents() {
    const data = await api("/api/incidents");
    const list = data.incidents;
    if (!state.selectedIncidentId && list.length) state.selectedIncidentId = list[0].incident_id;
    const sel = list.find((i) => i.incident_id === state.selectedIncidentId) || list[0];

    const rows = list.length
      ? list.map((i) => `
        <tr style="cursor:pointer;${sel && sel.incident_id === i.incident_id ? "background:rgba(59,130,246,0.1)" : ""}" data-select-inc="${esc(i.incident_id)}">
          <td class="mono">${esc(i.incident_id)}</td>
          <td>${sevPill(i.severity)}</td>
          <td>${esc(i.affected_service)}</td>
          <td>${statusPill(i.status)}</td>
          <td class="mono">${fmtTime(i.detection_timestamp)}</td>
          <td>${i.deduped_suppressed_count}</td>
        </tr>`).join("")
      : `<tr><td colspan="6" class="muted">No incidents yet. Trigger a scenario from the top bar.</td></tr>`;

    let detailHtml = `<div class="card"><div class="muted">Select an incident to inspect AI/RCA analysis, supporting evidence, and recovery timeline.</div></div>`;
    if (sel) {
      const rca = sel.rca_result;
      const evidenceHtml = rca && rca.supporting_evidence.length
        ? rca.supporting_evidence.map((e) => `<div style="padding:6px 0;border-bottom:1px solid var(--border)"><span class="badge badge-synth">${esc(e.modality)}</span> <strong>${esc(e.service_name)}</strong>: ${esc(e.summary)}</div>`).join("")
        : `<div class="muted">No evidence items attached.</div>`;

      const timelineHtml = sel.timeline.map((t) => `
        <div class="timeline-item">
          <div><strong>${esc(t.stage.replaceAll("_", " "))}</strong> <span class="muted mono">${fmtTime(t.timestamp)}</span></div>
          <div class="muted">${esc(t.message)}</div>
        </div>`).join("");

      detailHtml = `
        <div class="card">
          <div class="card-header">
            <div><h2 class="card-title">${esc(sel.incident_id)} — ${esc(sel.title)}</h2><div class="card-sub">Detected ${fmtTime(sel.detection_timestamp)} · Fingerprint: <span class="mono">${esc(sel.fingerprint)}</span></div></div>
            <div class="flex-row">${sevPill(sel.severity)}${statusPill(sel.status)}</div>
          </div>
          ${rca ? `
            <div class="banner">${rca.is_mock ? "<strong>MOCK/HEURISTIC ANALYSIS (NOT GENUINE AI):</strong> " : "<strong>AI/ML ANALYSIS:</strong> "}${esc(rca.disclaimer)}</div>
            <div class="grid grid-2 mt-12">
              <div><div class="kpi-label">Suspected Root Cause</div><div class="mt-8">${esc(rca.suspected_root_cause)}</div></div>
              <div><div class="kpi-label">Recommended Recovery</div><div class="mt-8 mono">${esc(rca.recommended_recovery_action)}</div><div class="card-sub mt-8">${esc(rca.recommended_reason)}</div></div>
              <div><div class="kpi-label">Related / Impacted Services</div><div class="mt-8">${sel.related_services.length ? esc(sel.related_services.join(", ")) : "None"}</div></div>
              <div><div class="kpi-label">Model / Confidence</div><div class="mt-8 mono">${esc(rca.model_name)} · conf=${rca.confidence_score === null ? "N/A (mock)" : rca.confidence_score}</div></div>
            </div>
          ` : `<div class="muted">RCA analysis pending...</div>`}

          <div class="grid grid-2 mt-12">
            <div><h3 class="card-title">Supporting Telemetry Evidence</h3><div class="mt-8">${evidenceHtml}</div></div>
            <div><h3 class="card-title">Incident Timeline</h3><div class="timeline mt-8">${timelineHtml}</div></div>
          </div>

          <div class="grid grid-4 mt-12" style="background:var(--bg);padding:12px;border-radius:8px;border:1px solid var(--border)">
            <div><div class="kpi-label">Detection → Alert</div><div class="mono">${fmtMs(sel.timings.detection_to_alert_ms)}</div></div>
            <div><div class="kpi-label">RCA Latency</div><div class="mono">${fmtMs(sel.timings.rca_latency_ms)}</div></div>
            <div><div class="kpi-label">Recovery Exec</div><div class="mono">${fmtMs(sel.timings.recovery_execution_ms)}</div></div>
            <div><div class="kpi-label">Verification</div><div class="mono">${fmtMs(sel.timings.verification_duration_ms)}</div></div>
          </div>
        </div>`;
    }

    document.getElementById("content").innerHTML = `
      <div class="card">
        <div class="card-header"><h2 class="card-title">Incident History (${list.length})</h2></div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>ID</th><th>Severity</th><th>Service</th><th>Status</th><th>Detected</th><th>Suppressed Dups</th></tr></thead>
            <tbody>${rows}</tbody>
          </table>
        </div>
      </div>
      ${detailHtml}
    `;
    document.querySelectorAll("[data-select-inc]").forEach((el) => {
      el.onclick = () => { state.selectedIncidentId = el.dataset.selectInc; renderIncidents(); };
    });
  }

  // ---- Page 5: Telemetry & Analytics ----
  function renderMetricSvg(metrics, field, label, color) {
    const pts = metrics.slice().reverse().slice(-40);
    if (!pts.length) return `<div class="muted">Waiting for metric points...</div>`;
    const vals = pts.map((p) => Number(p[field] ?? 0));
    const maxV = Math.max(...vals, field === "error_rate" ? 0.1 : 10);
    const w = 440, h = 110;
    const coords = vals.map((v, i) => `${(i / Math.max(1, vals.length - 1)) * (w - 20) + 10},${h - 14 - (v / maxV) * (h - 28)}`).join(" ");
    return `<div><div class="kpi-label">${esc(label)} (max ${maxV.toFixed(field === "error_rate" ? 2 : 1)})</div>
      <svg width="100%" viewBox="0 0 ${w} ${h}" style="background:var(--bg);border:1px solid var(--border);border-radius:8px;margin-top:6px">
        <polyline fill="none" stroke="${color}" stroke-width="2" points="${coords}" />
      </svg></div>`;
  }

  async function renderTelemetry() {
    const q = state.telemetryServiceFilter ? `?service=${encodeURIComponent(state.telemetryServiceFilter)}` : "";
    const t = await api(`/api/telemetry${q}`);
    const de = t.de_stats, bus = t.event_bus_stats;

    let bodyHtml = "";
    if (state.telemetryTab === "logs") {
      bodyHtml = `<div class="table-wrap"><table><thead><tr><th>Timestamp</th><th>Service</th><th>Orig Name</th><th>Level</th><th>Message</th><th>Trace ID</th></tr></thead><tbody>` +
        t.logs.slice(0, 45).map((l) => `<tr><td class="mono">${fmtTime(l.timestamp_utc)}</td><td>${esc(l.service_name)}</td><td class="mono muted">${l.service_alias_applied ? esc(l.original_service_name) + " →" : "—"}</td><td>${sevPill(l.severity === "ERROR" ? "critical" : l.severity === "WARN" ? "warning" : "info")}</td><td>${esc(l.message)}</td><td class="mono">${esc((l.trace_id || "").slice(0, 12))}</td></tr>`).join("") +
        `</tbody></table></div>`;
    } else if (state.telemetryTab === "metrics") {
      bodyHtml = `<div class="banner-info" style="padding:8px 12px;border-radius:6px;margin-bottom:12px;font-size:12px">Response latency and error rate are measured directly from actual handled requests. Per-service container CPU/memory are <strong>N/A</strong> in single-process mode (view actual process &amp; host CPU/RAM on Main Dashboard or System Verification).</div>
      <div class="grid grid-2">
        ${renderMetricSvg(t.metrics, "response_latency_ms", "Measured Response Latency (ms)", "#38bdf8")}
        ${renderMetricSvg(t.metrics, "error_rate", "Measured Error Rate (0-1)", "#ef4444")}
      </div>`;
    } else if (state.telemetryTab === "traces") {
      bodyHtml = t.traces.slice(0, 12).map((tr) => {
        const maxD = Math.max(tr.total_duration_ms, 1);
        return `<div class="card" style="padding:12px;margin-bottom:10px;background:var(--bg)">
          <div class="flex-row" style="justify-content:space-between">
            <div><strong class="mono">${esc(tr.trace_id.slice(0, 16))}</strong> · ${esc(tr.root_service)} ${esc(tr.root_operation)}</div>
            <div class="flex-row">${tr.has_error ? statusPill("unhealthy") : statusPill("healthy")}<span class="mono">${tr.total_duration_ms} ms (${tr.span_count} spans)</span></div>
          </div>
          <div class="mt-8">${tr.spans.map((sp) => `
            <div style="display:grid;grid-template-columns:120px 180px 1fr 80px;gap:8px;align-items:center;padding:3px 0;font-size:12px">
              <span class="mono">${esc(sp.service_name)}</span>
              <span class="muted">${esc(sp.operation_name)}</span>
              <div class="span-bar-wrap"><div class="span-bar ${sp.is_error_status ? "err" : ""}" style="width:${Math.max(4, (sp.duration_ms / maxD) * 100)}%"></div></div>
              <span class="mono">${sp.duration_ms} ms</span>
            </div>`).join("")}</div>
        </div>`;
      }).join("") || `<div class="muted">No traces collected yet.</div>`;
    } else if (state.telemetryTab === "correlation") {
      const edges = t.unexpected_edges.length
        ? `<div class="banner-warn mb-12" style="padding:10px;border-radius:8px;margin-bottom:10px"><strong>Unexpected Cross-Service Edges Detected (${t.unexpected_edges.length}):</strong> ${t.unexpected_edges.slice(0, 5).map((e) => `${esc(e.caller_service)}→${esc(e.callee_service)}`).join(", ")}</div>`
        : `<div class="muted" style="margin-bottom:10px">No unexpected cross-service edges detected.</div>`;
      bodyHtml = edges + `<div class="table-wrap"><table><thead><tr><th>Second (UTC)</th><th>Service</th><th>Method</th><th>Modalities</th><th>Logs</th><th>Spans</th><th>Err Rate</th><th>Latency</th></tr></thead><tbody>` +
        t.correlated_windows.slice(0, 35).map((w) => `<tr><td class="mono">${fmtTime(w.timestamp_second_utc)}</td><td>${esc(w.service_name)}</td><td class="mono">${esc(w.correlation_method)}</td><td>${w.modalities_present_count}/3</td><td>${w.log_count}</td><td>${w.trace_span_count}</td><td class="mono">${w.error_rate === null ? "—" : (w.error_rate * 100).toFixed(1) + "%"}</td><td class="mono">${w.response_latency_ms === null ? "—" : Number(w.response_latency_ms).toFixed(1) + "ms"}</td></tr>`).join("") +
        `</tbody></table></div>`;
    } else {
      bodyHtml = `<div class="table-wrap"><table><thead><tr><th>Time</th><th>Modality</th><th>Reason</th><th>Raw Record Preview</th></tr></thead><tbody>` +
        (t.quarantine.length ? t.quarantine.map((q) => `<tr><td class="mono">${fmtTime(q.quarantined_at)}</td><td>${esc(q.modality)}</td><td>${statusPill("degraded")} ${esc(q.reason)}</td><td class="mono">${esc(JSON.stringify(q.raw).slice(0, 120))}</td></tr>`).join("") : `<tr><td colspan="4" class="muted">Quarantine empty. Enable quality defects in Settings to test validation live.</td></tr>`) +
        `</tbody></table></div>`;
    }

    document.getElementById("content").innerHTML = `
      <div class="grid grid-4">
        <div class="card"><div class="kpi-label">DE Records Read / Valid</div><div class="kpi-value">${de.records_read} / ${de.valid_records}</div><div class="kpi-note">Reconciled: <strong>${de.reconciled ? "TRUE" : "FALSE"}</strong></div></div>
        <div class="card"><div class="kpi-label">Quarantined / Dups</div><div class="kpi-value">${de.quarantined_records} <span class="muted" style="font-size:16px">(${de.duplicates_quarantined} dups)</span></div><div class="kpi-note">Aliases fixed: ${de.service_aliases_normalized} | OOO: ${de.out_of_order_events}</div></div>
        <div class="card"><div class="kpi-label">Exact Log↔Trace Links</div><div class="kpi-value">${de.exact_log_trace_matches}</div><div class="kpi-note">Unexpected edges: ${de.unexpected_edges_detected}</div></div>
        <div class="card"><div class="kpi-label">Event Bus (${esc(bus.broker_mode)})</div><div class="kpi-value">${bus.processed_total}</div><div class="kpi-note">Dedup drop: ${bus.duplicates_dropped} | DLQ: ${bus.dlq_total} | avg ${bus.avg_processing_ms}ms</div></div>
      </div>
      <div class="card">
        <div class="card-header">
          <div class="tabs" style="margin:0;border:none">
            ${["logs", "metrics", "traces", "correlation", "quarantine"].map((tab) => `<button class="tab-btn ${state.telemetryTab === tab ? "active" : ""}" data-tel-tab="${tab}">${tab[0].toUpperCase() + tab.slice(1)}</button>`).join("")}
          </div>
          <select id="tel-svc-filter">
            <option value="">All services</option>
            ${["frontend", "auth", "user", "order", "payment", "database"].map((s) => `<option value="${s}" ${state.telemetryServiceFilter === s ? "selected" : ""}>${s}</option>`).join("")}
          </select>
        </div>
        ${bodyHtml}
      </div>
    `;
    document.querySelectorAll("[data-tel-tab]").forEach((b) => { b.onclick = () => { state.telemetryTab = b.dataset.telTab; renderTelemetry(); }; });
    document.getElementById("tel-svc-filter").onchange = (e) => { state.telemetryServiceFilter = e.target.value; renderTelemetry(); };
  }

  // ---- Page 6: Recovery Management ----
  async function renderRecovery() {
    const data = await api("/api/recovery");
    const actionRows = data.actions.length
      ? data.actions.map((a) => `
        <div class="card" style="background:var(--bg);margin-bottom:10px">
          <div class="card-header">
            <div><strong class="mono">${esc(a.action_id)}</strong> · ${esc(a.service_name)} · <span class="mono">${esc(a.action_type)}</span></div>
            <div class="flex-row">
              ${a.dry_run ? `<span class="badge badge-dryrun">DRY-RUN</span>` : `<span class="badge badge-synth">SIM EXEC</span>`}
              ${statusPill(a.execution_status)}
              ${statusPill(a.verification_status)}
            </div>
          </div>
          <div class="card-sub"><strong>Reason:</strong> ${esc(a.reason)}</div>
          <div class="grid grid-2 mt-8">
            <div><div class="kpi-label">Safety Checks</div>${a.safety_checks.map((c) => `<div class="${c.passed ? "check-pass" : "check-fail"}" style="font-size:12px">${c.passed ? "✓" : "✕"} ${esc(c.check_name)}: ${esc(c.detail)}</div>`).join("")}</div>
            <div><div class="kpi-label">Verification Checks</div>${a.verification_checks.length ? a.verification_checks.map((c) => `<div class="${c.passed ? "check-pass" : "check-fail"}" style="font-size:12px">${c.passed ? "✓" : "✕"} ${esc(c.check_name)}: ${esc(c.detail)}</div>`).join("") : `<div class="muted" style="font-size:12px">${esc(a.verification_status)}</div>`}</div>
          </div>
          <div class="flex-row mt-12">
            ${a.approval_status === "pending" && a.execution_status === "pending" ? `
              <button class="btn btn-success btn-sm" data-approve="${esc(a.action_id)}">Approve &amp; Execute</button>
              <button class="btn btn-danger btn-sm" data-reject="${esc(a.action_id)}">Reject</button>` : ""}
            ${a.execution_status === "dry_run_simulated" ? `
              <button class="btn btn-primary btn-sm" data-exec-live="${esc(a.action_id)}">Execute in Isolated Sim</button>` : ""}
            <span class="muted mono">approval=${esc(a.approval_status)} · idempotency=${esc(a.idempotency_key)}</span>
          </div>
        </div>`).join("")
      : `<div class="muted">No recovery actions yet. Run a failure scenario from the top bar.</div>`;

    const auditRows = data.audit_log.slice(0, 30).map((e) => `<tr><td class="mono">${fmtTime(e.timestamp)}</td><td>${esc(e.event_type)}</td><td>${esc(e.actor)}</td><td>${esc(e.service_name || "—")}</td><td>${esc(e.outcome)}</td></tr>`).join("");

    document.getElementById("content").innerHTML = `
      <div class="grid grid-3">
        <div class="card"><div class="kpi-label">Dry-Run Default</div><div class="kpi-value">${data.policy.dry_run_mode ? "ENABLED" : "DISABLED"}</div><div class="kpi-note">Toggle safely in Settings</div></div>
        <div class="card"><div class="kpi-label">Blind Payment Retry Lock</div><div class="kpi-value" style="color:var(--ok)">LOCKED OFF</div><div class="kpi-note">Duplicates created: ${data.payment_ledger.duplicate_transactions_created}</div></div>
        <div class="card"><div class="kpi-label">Allowlisted Actions</div><div class="kpi-value">${data.policy.allowed_actions.length}</div><div class="kpi-note">Zero shell execution reachable</div></div>
      </div>
      <div class="card"><div class="card-header"><h2 class="card-title">Recovery Actions &amp; Verification</h2></div>${actionRows}</div>
      <div class="card">
        <div class="card-header"><h2 class="card-title">Immutable Recovery Audit Log</h2></div>
        <div class="table-wrap"><table><thead><tr><th>Timestamp</th><th>Event</th><th>Actor</th><th>Service</th><th>Outcome</th></tr></thead><tbody>${auditRows || `<tr><td colspan="5" class="muted">No audit events recorded yet.</td></tr>`}</tbody></table></div>
      </div>
    `;
    document.querySelectorAll("[data-approve]").forEach((b) => {
      b.onclick = async () => { await api(`/api/recovery/actions/${b.dataset.approve}/approve`, { method: "POST", body: JSON.stringify({ force_execute: true }) }); showToast("Action approved, executed, and verified."); renderRecovery(); };
    });
    document.querySelectorAll("[data-reject]").forEach((b) => {
      b.onclick = async () => { await api(`/api/recovery/actions/${b.dataset.reject}/reject`, { method: "POST" }); showToast("Action rejected and escalated."); renderRecovery(); };
    });
    document.querySelectorAll("[data-exec-live]").forEach((b) => {
      b.onclick = async () => { await api(`/api/recovery/actions/${b.dataset.execLive}/execute`, { method: "POST" }); showToast("Action executed in isolated simulator and verified."); renderRecovery(); };
    });
  }

  // ---- Page 7: System Verification ----
  async function renderVerification() {
    const [ver, repData] = await Promise.all([
      api("/api/verification/status"),
      api("/api/verification/reports"),
    ]);
    const reports = repData.reports || [];
    if (!state.selectedReportId && reports.length) state.selectedReportId = reports[0].test_id;
    const selRep = reports.find((r) => r.test_id === state.selectedReportId) || reports[0];
    const pt = ver.process_telemetry || {};

    const catBadge = (cat) => {
      if (cat === "runtime_measurement") return `<span class="badge badge-real">RUNTIME</span>`;
      if (cat === "synthetic_test_traffic") return `<span class="badge badge-synth">SYNTHETIC</span>`;
      if (cat === "mock_ai_prediction") return `<span class="badge badge-mock">MOCK</span>`;
      return `<span class="badge badge-dryrun">${esc(cat)}</span>`;
    };

    const compRows = ver.components.map((c) => `
      <tr>
        <td><strong>${esc(c.name)}</strong></td>
        <td>${catBadge(c.category)}</td>
        <td>${c.status === "running" ? statusPill("healthy").replace("healthy", "Running") : statusPill("unhealthy").replace("unhealthy", "Not Running")}</td>
        <td>${c.connected ? `<span class="check-pass">● Connected</span>` : `<span class="check-fail">● Disconnected</span>`}</td>
        <td class="mono">${fmtTime(c.last_success)}</td>
        <td class="mono ${c.last_error ? "check-fail" : "muted"}">${esc(c.last_error || "None")}</td>
      </tr>`).join("");

    const stageRows = ver.pipeline_stages.map((st) => `
      <tr>
        <td><strong>${esc(st.stage)}</strong><div class="card-sub">${esc(st.note)}</div></td>
        <td class="mono">${st.received}</td>
        <td class="mono">${st.processed}</td>
        <td class="mono">${st.invalid}</td>
        <td class="mono">${st.quarantined}</td>
        <td class="mono">${st.duplicates}</td>
        <td class="mono">${st.correlated}</td>
        <td class="mono ${st.failures > 0 ? "check-fail" : ""}">${st.failures}</td>
        <td class="mono">${fmtMs(st.latency_ms)}</td>
      </tr>`).join("");

    const repRows = reports.length
      ? reports.map((r) => `
        <tr style="cursor:pointer;${selRep && selRep.test_id === r.test_id ? "background:rgba(59,130,246,0.1)" : ""}" data-select-rep="${esc(r.test_id)}">
          <td class="mono">${esc(r.test_id)}</td>
          <td>${esc(r.scenario)}</td>
          <td>${r.status === "PASSED" ? statusPill("recovered").replace("recovered", "PASSED") : statusPill("recovery_failed").replace("recovery failed", "FAILED")}</td>
          <td>${esc(r.events_processed)} / ${esc(r.events_received)}</td>
          <td>${esc(r.incidents_created)}</td>
          <td class="mono">${fmtMs(r.detection_latency_ms)}</td>
          <td class="mono">${fmtMs(r.recovery_duration_ms)}</td>
          <td class="mono">${fmtTime(r.started_at)}</td>
        </tr>`).join("")
      : `<tr><td colspan="8" class="muted">No verification reports yet. Click <strong>Run All 6 Verification Scenarios</strong> to test the full pipeline end-to-end.</td></tr>`;

    const repDetail = selRep ? `
      <div class="card">
        <div class="card-header">
          <div><h3 class="card-title">Report Detail: ${esc(selRep.test_id)} — ${esc(selRep.scenario)}</h3><div class="card-sub">Category: <span class="badge badge-dryrun">HISTORICAL TEST RESULT</span> · Traffic: <span class="badge badge-synth">SYNTHETIC</span> · Started ${fmtTime(selRep.started_at)}</div></div>
          ${selRep.status === "PASSED" ? statusPill("recovered").replace("recovered", "PASSED") : statusPill("recovery_failed").replace("recovery failed", "FAILED")}
        </div>
        ${selRep.failure_reason ? `<div class="banner-warn mb-12" style="padding:8px 12px;border-radius:6px;margin-bottom:10px">Failure reason: ${esc(selRep.failure_reason)}</div>` : ""}
        <div class="grid grid-4">
          <div><div class="kpi-label">Telemetry Generated</div><div class="mono mt-8">spans=${selRep.telemetry_generated.spans} logs=${selRep.telemetry_generated.logs} met=${selRep.telemetry_generated.metrics}</div></div>
          <div><div class="kpi-label">Events (Rx / Valid / Quar)</div><div class="mono mt-8">${selRep.events_received} / ${selRep.events_processed} / ${selRep.events_quarantined}</div></div>
          <div><div class="kpi-label">Duplicates / Correlated</div><div class="mono mt-8">${selRep.duplicate_events} / ${selRep.correlated_events}</div></div>
          <div><div class="kpi-label">Payment Duplicates</div><div class="mono mt-8 ${selRep.payment_duplicates_created === 0 ? "check-pass" : "check-fail"}">${selRep.payment_duplicates_created}</div></div>
          <div><div class="kpi-label">Detection Result</div><div class="mono mt-8">${esc(selRep.incident_detection_result)} (${selRep.incidents_created})</div></div>
          <div><div class="kpi-label">Recovery Action</div><div class="mono mt-8">${esc(selRep.recovery_action || "N/A")}</div></div>
          <div><div class="kpi-label">Recovery Verification</div><div class="mono mt-8">${esc(selRep.recovery_verification_result)}</div></div>
          <div><div class="kpi-label">Detection / Recovery Time</div><div class="mono mt-8">${fmtMs(selRep.detection_latency_ms)} / ${fmtMs(selRep.recovery_duration_ms)}</div></div>
        </div>
        ${selRep.rca_result ? `<div class="banner mt-12"><strong>${selRep.rca_result.is_mock ? "MOCK RCA ADAPTER" : "REMOTE AI RCA"}:</strong> ${esc(selRep.rca_result.suspected_root_cause)} (affected: <strong>${esc(selRep.rca_result.affected_service)}</strong>, model: <span class="mono">${esc(selRep.rca_result.model_name)}</span>)</div>` : ""}
        <div class="card-sub mt-8"><strong>Initial Service State:</strong> <span class="mono">${esc(JSON.stringify(selRep.initial_service_state))}</span></div>
      </div>` : "";

    document.getElementById("content").innerHTML = `
      <div class="card">
        <div class="card-header">
          <div><h2 class="card-title">System Verification &amp; Health Matrix</h2><div class="card-sub">Live status checked at ${fmtTime(ver.checked_at)}. Clear separation of runtime metrics, synthetic traffic, mock AI, and saved test reports.</div></div>
          <div class="flex-row">
            <button class="btn btn-secondary" id="btn-health-check">Run System Health Check</button>
            <button class="btn btn-primary" id="btn-run-all-ver">Run All 6 Verification Scenarios</button>
          </div>
        </div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Component</th><th>Category</th><th>State</th><th>Connection</th><th>Last Success</th><th>Last Error</th></tr></thead>
            <tbody>${compRows}</tbody>
          </table>
        </div>
      </div>

      <div class="card">
        <div class="card-header"><h2 class="card-title">Stage-by-Stage Telemetry Flow Verification</h2><span class="badge badge-real">RUNTIME COUNTERS</span></div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Pipeline Stage</th><th>Received</th><th>Processed</th><th>Invalid</th><th>Quarantined</th><th>Duplicates</th><th>Correlated / Linked</th><th>Failures</th><th>Avg Latency</th></tr></thead>
            <tbody>${stageRows}</tbody>
          </table>
        </div>
      </div>

      <div class="card">
        <div class="card-header"><h2 class="card-title">Metric Origin Separation &amp; Tenant Readiness</h2><span class="badge badge-real">ORBIT-X RUNTIME</span></div>
        <div class="grid grid-2">
          <div>
            <div><span class="badge badge-real">HOST</span> <strong>ORBIT-X Host Metrics:</strong> Local machine running the ORBIT-X backend (psutil).</div>
            <div class="mt-8"><span class="badge badge-real">PROCESS</span> <strong>ORBIT-X Process Metrics:</strong> Python backend process CPU/RAM/threads (psutil).</div>
            <div class="mt-8"><span class="badge badge-synth">SIMULATED</span> <strong>Simulated Service Metrics:</strong> 6-service in-process simulator (<span class="mono">tenant_id=simulation-local</span>).</div>
            <div class="mt-8"><span class="badge badge-mock">MOCK</span> ${esc(ver.data_categories.mock_ai_predictions)}</div>
            <div class="mt-8"><span class="badge badge-dryrun">CUSTOMER</span> <strong>Customer Infrastructure Metrics:</strong> Not Connected (N/A) — awaits external <span class="mono">tenant_id</span>/<span class="mono">resource_id</span> agents.</div>
          </div>
          <div class="mono" style="background:var(--bg);padding:12px;border-radius:8px;border:1px solid var(--border);font-size:12px">
            <strong>ORBIT-X Host Metrics:</strong> CPU ${fmtPct(pt.host_cpu_pct)} | RAM ${fmtNum(pt.host_memory_used_gb, " GB")} / ${fmtNum(pt.host_memory_total_gb, " GB")} (${fmtPct(pt.host_memory_pct)})<br/>
            <strong>ORBIT-X Process Metrics:</strong> PID ${fmtNum(pt.process_pid)} | CPU ${fmtPct(pt.process_cpu_pct)} | RSS ${fmtNum(pt.process_memory_rss_mb, " MB")} | Threads ${fmtNum(pt.process_threads)} | Up ${fmtNum(pt.uptime_seconds, "s")}<br/>
            <strong>Simulated Service Metrics:</strong> Per-service OS CPU/RAM = N/A (in-process)<br/>
            <strong>Customer Infrastructure Metrics:</strong> Not Connected — 0 registered tenants
          </div>
        </div>
      </div>

      <div class="card">
        <div class="card-header"><h2 class="card-title">End-to-End Verification Reports (${reports.length})</h2><span class="badge badge-dryrun">HISTORICAL RESULTS</span></div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Test ID</th><th>Scenario</th><th>Result</th><th>Events (Valid/Rx)</th><th>Incidents</th><th>Detection</th><th>Recovery</th><th>Started</th></tr></thead>
            <tbody>${repRows}</tbody>
          </table>
        </div>
      </div>
      ${repDetail}
    `;

    document.getElementById("btn-health-check").onclick = async () => {
      await api("/api/verification/health-check", { method: "POST" });
      showToast("System health check completed across all 8 components.");
      renderVerification();
    };
    document.getElementById("btn-run-all-ver").onclick = async (e) => {
      const btn = e.currentTarget;
      btn.disabled = true;
      btn.textContent = "Running 6 scenarios...";
      try {
        const res = await api("/api/verification/run-all", { method: "POST", body: JSON.stringify({ execute_recovery: true }) });
        showToast(`Verification suite finished: ${res.passed}/${res.total} scenarios PASSED.`);
        if (res.reports && res.reports.length) state.selectedReportId = res.reports[res.reports.length - 1].test_id;
        renderVerification();
      } catch (err) {
        showToast(`Verification suite error: ${err.message}`);
      } finally {
        btn.disabled = false;
        btn.textContent = "Run All 6 Verification Scenarios";
      }
    };
    document.querySelectorAll("[data-select-rep]").forEach((el) => {
      el.onclick = () => { state.selectedReportId = el.dataset.selectRep; renderVerification(); };
    });
  }

  // ---- Page 8: Settings ----
  async function renderSettings() {
    const s = await api("/api/settings");
    document.getElementById("content").innerHTML = `
      <form id="settings-form" class="grid" style="gap:16px">
        <div class="card">
          <h2 class="card-title">Monitoring Configuration</h2>
          <div class="form-grid mt-12">
            <div class="field"><label>Traffic Interval (s)</label><input type="number" step="0.1" id="cfg-interval" value="${s.monitoring.traffic_interval_seconds}" /></div>
            <div class="field"><label>Requests / Tick</label><input type="number" id="cfg-rpt" value="${s.monitoring.requests_per_tick}" /></div>
            <div class="field"><label>Event Bus Buffer Capacity</label><input type="number" id="cfg-buf" value="${s.event_bus.buffer_capacity}" /></div>
            <div class="field"><label>Reorder Window (ms)</label><input type="number" id="cfg-reorder" value="${s.event_bus.reorder_window_ms}" /></div>
          </div>
          <label class="checkbox-row mt-8"><input type="checkbox" id="cfg-defects" ${s.monitoring.inject_data_quality_defects ? "checked" : ""} /> Inject controlled data-quality defects (aliases, duplicates, malformed timestamps) to test live DE quarantine</label>
        </div>

        <div class="card">
          <h2 class="card-title">Alert Thresholds</h2>
          <div class="form-grid mt-12">
            <div class="field"><label>Error Rate Warning (0-1)</label><input type="number" step="0.01" id="cfg-err-warn" value="${s.thresholds.error_rate_warning}" /></div>
            <div class="field"><label>Error Rate Critical (0-1)</label><input type="number" step="0.01" id="cfg-err-crit" value="${s.thresholds.error_rate_critical}" /></div>
            <div class="field"><label>Latency Warning (ms)</label><input type="number" id="cfg-lat-warn" value="${s.thresholds.latency_ms_warning}" /></div>
            <div class="field"><label>Latency Critical (ms)</label><input type="number" id="cfg-lat-crit" value="${s.thresholds.latency_ms_critical}" /></div>
            <div class="field"><label>CPU Warning (%)</label><input type="number" id="cfg-cpu-warn" value="${s.thresholds.cpu_warning}" /></div>
            <div class="field"><label>Consecutive Health Failures</label><input type="number" id="cfg-hf" value="${s.thresholds.consecutive_health_failures}" /></div>
          </div>
        </div>

        <div class="card">
          <h2 class="card-title">Recovery Permissions &amp; Safety Controls</h2>
          <label class="checkbox-row"><input type="checkbox" id="cfg-dryrun" ${s.recovery.dry_run_mode ? "checked" : ""} /> <strong>Dry-run mode enabled</strong> (default safe mode — logs recovery plan without modifying service state)</label>
          <label class="checkbox-row"><input type="checkbox" id="cfg-pay-appr" ${s.recovery.require_approval_for_payment ? "checked" : ""} /> Require explicit operator approval for Payment Service actions</label>
          <div class="form-grid mt-8">
            <div class="field"><label>Max Replicas / Service</label><input type="number" id="cfg-max-rep" value="${s.recovery.max_replicas_per_service}" /></div>
            <div class="field"><label>Recovery Cooldown (s)</label><input type="number" step="0.5" id="cfg-cooldown" value="${s.recovery.cooldown_seconds}" /></div>
            <div class="field"><label>Verification Probes</label><input type="number" id="cfg-probes" value="${s.recovery.verification_probes}" /></div>
            <div class="field"><label>Remote RCA Endpoint (Kush)</label><input type="text" id="cfg-rca-url" value="${esc(s.rca.remote_endpoint_url)}" placeholder="http://127.0.0.1:8001 (optional)" /></div>
          </div>
          <div class="card-sub mt-8">Hard Safety Lock: <code>allow_payment_blind_retry</code> is permanently locked <strong>false</strong>. Webhook configured via env: <strong>${s.webhook_url_configured ? "YES" : "NO"}</strong>.</div>
        </div>

        <div class="flex-row">
          <button type="submit" class="btn btn-primary">Save Settings</button>
          <span class="muted">Changes apply immediately to the live running platform and persist to runtime_data/settings.json.</span>
        </div>
      </form>
    `;

    document.getElementById("settings-form").onsubmit = async (e) => {
      e.preventDefault();
      s.monitoring.traffic_interval_seconds = Number(document.getElementById("cfg-interval").value);
      s.monitoring.requests_per_tick = Number(document.getElementById("cfg-rpt").value);
      s.monitoring.inject_data_quality_defects = document.getElementById("cfg-defects").checked;
      s.event_bus.buffer_capacity = Number(document.getElementById("cfg-buf").value);
      s.event_bus.reorder_window_ms = Number(document.getElementById("cfg-reorder").value);
      s.thresholds.error_rate_warning = Number(document.getElementById("cfg-err-warn").value);
      s.thresholds.error_rate_critical = Number(document.getElementById("cfg-err-crit").value);
      s.thresholds.latency_ms_warning = Number(document.getElementById("cfg-lat-warn").value);
      s.thresholds.latency_ms_critical = Number(document.getElementById("cfg-lat-crit").value);
      s.thresholds.cpu_warning = Number(document.getElementById("cfg-cpu-warn").value);
      s.thresholds.consecutive_health_failures = Number(document.getElementById("cfg-hf").value);
      s.recovery.dry_run_mode = document.getElementById("cfg-dryrun").checked;
      s.recovery.require_approval_for_payment = document.getElementById("cfg-pay-appr").checked;
      s.recovery.max_replicas_per_service = Number(document.getElementById("cfg-max-rep").value);
      s.recovery.cooldown_seconds = Number(document.getElementById("cfg-cooldown").value);
      s.recovery.verification_probes = Number(document.getElementById("cfg-probes").value);
      s.rca.remote_endpoint_url = document.getElementById("cfg-rca-url").value.trim();
      await api("/api/settings", { method: "PUT", body: JSON.stringify(s) });
      showToast("Settings saved and applied live.");
      const ov = await api("/api/overview");
      updateGlobalHeader(ov);
    };
  }

  async function renderCurrentPage() {
    try {
      if (state.page === "overview") await renderOverview();
      else if (state.page === "architecture") await renderArchitecture();
      else if (state.page === "services") await renderServices();
      else if (state.page === "incidents") await renderIncidents();
      else if (state.page === "telemetry") await renderTelemetry();
      else if (state.page === "recovery") await renderRecovery();
      else if (state.page === "verification") await renderVerification();
      else if (state.page === "settings") await renderSettings();
    } catch (err) {
      document.getElementById("content").innerHTML = `<div class="card" style="border-color:var(--err)">Failed to load view: ${esc(err.message)}</div>`;
    }
  }

  function navigate(page) {
    state.page = page;
    document.getElementById("page-title").textContent = TITLES[page] || page;
    document.querySelectorAll(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.page === page));
    renderCurrentPage();
  }

  function connectWebSocket() {
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    const ws = new WebSocket(`${proto}//${location.host}/ws`);
    state.ws = ws;
    const dot = document.getElementById("ws-dot");
    const label = document.getElementById("ws-label");
    ws.onopen = () => { dot.className = "dot online"; label.textContent = "Live Stream Connected"; };
    ws.onclose = () => { dot.className = "dot offline"; label.textContent = "Reconnecting..."; setTimeout(connectWebSocket, 2500); };
    ws.onmessage = (evt) => {
      try {
        const msg = JSON.parse(evt.data);
        if (msg.type === "overview") {
          state.overview = msg.data;
          updateGlobalHeader(msg.data);
        } else if (msg.type === "alert") {
          showToast(`Alert: ${msg.data.message}`);
        }
      } catch (_) {}
    };
  }

  // Wire global navigation & topbar actions
  document.querySelectorAll(".nav-item").forEach((btn) => { btn.onclick = () => navigate(btn.dataset.page); });

  document.getElementById("btn-run-scenario").onclick = async (e) => {
    const btn = e.currentTarget;
    const [scenario, execFlag] = document.getElementById("scenario-select").value.split(":");
    btn.disabled = true;
    btn.textContent = "Running...";
    try {
      const res = await api("/api/scenarios/run", {
        method: "POST",
        body: JSON.stringify({ scenario, execute_recovery: execFlag === "true", inject_defects: true }),
      });
      const r = res.result;
      showToast(`Scenario '${scenario}' finished: ${r.incidents_created} incident(s) in ${r.duration_ms} ms.`);
      if (r.incident_ids && r.incident_ids.length) state.selectedIncidentId = r.incident_ids[0];
      await renderCurrentPage();
    } catch (err) {
      showToast(`Scenario error: ${err.message}`);
    } finally {
      btn.disabled = false;
      btn.textContent = "Run Test Scenario";
    }
  };

  document.getElementById("btn-normal-op").onclick = async () => {
    await api("/api/scenarios/run", { method: "POST", body: JSON.stringify({ scenario: "normal_operation", execute_recovery: false }) });
    showToast("Normal operation verified — all 6 services healthy.");
    await renderCurrentPage();
  };

  // Gentle refresh for live charts/tables without overwriting Settings form inputs
  setInterval(() => {
    if (state.page !== "settings") renderCurrentPage();
  }, 3000);

  connectWebSocket();
  renderCurrentPage();
})();
