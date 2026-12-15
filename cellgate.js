const apiRequest = (url, options) => window.cellGatePages
  ? window.cellGatePages.requestResponse(url, options)
  : fetch(url, options);

const $ = (id) => document.getElementById(id);
const STORAGE_KEY = "cellgate.savedDecisions.v1";

const state = {
  catalog: [],
  margin: 404,
  distanceLimit: 4.14,
  demoMode: false,
  step: 1,
  maxUnlockedStep: 1,
  current: null,
  runKey: null,
  savedRunKey: null,
  revealed: null,
  operatorFlagged: false,
  operatorReason: "",
  uploadedCsv: null,
  streamSource: null,
  savedDecisions: [],
};

function fmt(n) {
  return Math.round(Number(n)).toLocaleString();
}

function loadSavedDecisions() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

function persistSavedDecisions() {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(state.savedDecisions));
  } catch {
    // Ignore storage quota errors in restricted browsers
  }
}

function parseFault() {
  const [fault, value] = $("fault-select").value.split(":");
  return { fault, value: Number(value) };
}

function testRunLabel(item) {
  if (!item) return "Uploaded CSV";
  if (item.role === "uploaded") return "Cycle 50 · Uploaded CSV";
  if (item.role === "stress_test") return `Cycle 50 · Batch ${item.batch} replay`;
  if (item.role === "external_replay") return "Cycle 50 · HUST replay";
  return `Cycle 50 · Batch ${item.batch} replay`;
}

function computeRecommendation() {
  const d = state.current;
  if (!d) return null;

  if (state.operatorFlagged) {
    return {
      ok: false,
      code: "OPERATOR_FLAGGED",
      title: "Operator flagged readings",
      subtitle: "Review required before advancing this cell.",
      badge: "Flagged",
      what: "Operator flagged readings during check",
      why: state.operatorReason || "Flagged by technician during Step 2 inspection.",
      next: "Check the log or repeat the measurement.",
    };
  }

  const chk = d.checks;
  if (!chk.signalOk) {
    const issues = [];
    if (!chk.gapOk) {
      issues.push(`Sample gap ${chk.gapSeconds.toFixed(1)} s exceeds ${chk.gapLimitSeconds.toFixed(1)} s limit`);
    }
    if (!chk.voltageOk) {
      issues.push(`Voltage window ${chk.voltageMin.toFixed(2)}–${chk.voltageMax.toFixed(2)} V misses 2.90–3.30 V`);
    }
    return {
      ok: false,
      code: "CHECK_SIGNAL",
      title: "Incomplete or gapped readings",
      subtitle: "Signal check failed; estimate withheld.",
      badge: "Check log",
      what: "Signal quality check failed",
      why: issues.join("; "),
      next: "Check the log or repeat the measurement.",
    };
  }

  if (!chk.familiarOk) {
    return {
      ok: false,
      code: "REVIEW_UNFAMILIAR",
      title: "Readings differ from reference cells",
      subtitle: "Cell behavior sits outside the model's training distribution.",
      badge: "Review needed",
      what: "Unfamiliar charge/discharge profile",
      why: "Readings differ from the model's reference cells.",
      next: "Review readings before relying on the estimate.",
    };
  }

  if (d.low >= d.minLife) {
    return {
      ok: true,
      code: "MEETS_SCREEN",
      title: "Meets the cycle-life screen",
      subtitle: "Cycle-life estimate clears your requirement; proceed to full evaluation checks.",
      badge: "Advances",
      what: `Lower bound ${fmt(d.low)} >= ${fmt(d.minLife)} cycles`,
      why: `Estimated range (${fmt(d.low)}–${fmt(d.high)} cycles) clears target.`,
      next: "Continue to next screening step.",
    };
  }

  return {
    ok: false,
    code: "VERIFY_LIFETIME",
    title: "Verification test needed",
    subtitle: "Lower estimate does not clear the target cycle life.",
    badge: "Verify",
    what: `Lower bound ${fmt(d.low)} < ${fmt(d.minLife)} cycles`,
    why: `Lower estimate is below the ${fmt(d.minLife)}-cycle requirement.`,
    next: "Run a verification test.",
  };
}

function goToStep(step) {
  if (step < 1 || step > state.maxUnlockedStep) return;
  if (step > 1 && !state.current) return;
  state.step = step;

  for (let i = 1; i <= 4; i++) {
    const panel = $(`panel-step-${i}`);
    const tab = $(`step-tab-${i}`);
    const badge = $(`step-badge-${i}`);
    const locked = i > state.maxUnlockedStep;

    panel.hidden = i !== step;
    tab.disabled = locked;
    tab.setAttribute("aria-disabled", String(locked));
    tab.className =
      "step-btn" +
      (i === step ? " active" : i < step ? " done" : "") +
      (locked ? " locked" : "");
    badge.textContent = i < step ? "✓" : String(i);
  }

  if (step === 2 && state.current) renderStep2();
  if (step === 3 && state.current) renderStep3();
  if (step === 4 && state.current) renderStep4();
}

function setDemoMode(enabled) {
  state.demoMode = Boolean(enabled);
  const btn = $("demo-toggle-btn");
  btn.setAttribute("aria-pressed", String(state.demoMode));
  btn.className = `demo-toggle${state.demoMode ? " active" : ""}`;
  $("demo-toggle-label").textContent = `Demo mode: ${state.demoMode ? "ON" : "OFF"}`;
  $("demo-panel").hidden = !state.demoMode;
  $("demo-off-hint").hidden = state.demoMode;

  if (state.demoMode && !state.uploadedCsv) {
    const sampleId = $("sample-battery").value;
    if (sampleId) $("cell-id-input").value = sampleId;
  } else if (!state.demoMode && !state.uploadedCsv) {
    if (state.catalog.some((c) => c.id === $("cell-id-input").value)) {
      $("cell-id-input").value = "";
    }
  }
  updateSourceStatus();
  if (state.step === 4 && state.current) renderStep4();
}

function updateHeaderPill() {
  if (state.current) {
    $("header-cell-id").textContent = state.current.id;
    $("header-cell-meta").textContent = `· ${testRunLabel(state.current)} · LFP 1.1 Ah`;
    return;
  }
  const typed = $("cell-id-input").value.trim();
  if (state.uploadedCsv) {
    $("header-cell-id").textContent = typed || state.uploadedCsv.filename;
    $("header-cell-meta").textContent = "· Uploaded CSV";
  } else if (state.demoMode) {
    const item = state.catalog.find((c) => c.id === $("sample-battery").value);
    $("header-cell-id").textContent = typed || (item ? item.id : "Demo cell");
    $("header-cell-meta").textContent = item ? `· ${testRunLabel(item)}` : "";
  } else {
    $("header-cell-id").textContent = typed || "No cell loaded";
    $("header-cell-meta").textContent = "";
  }
}

function updateSourceStatus() {
  if (state.uploadedCsv) {
    $("source-name").textContent = state.uploadedCsv.filename;
    $("source-detail").textContent = "· CSV loaded for cycles 10 & 50";
    $("source-badge").textContent = "CSV ready";
    $("source-badge").className = "pill pill-good";
    $("inspect-btn-label").textContent = "Load & check readings";
    $("inspect-btn").disabled = false;
  } else if (state.demoMode) {
    const id = $("sample-battery").value;
    const item = state.catalog.find((c) => c.id === id);
    const { fault, value } = parseFault();
    const faultText = fault === "clean" ? "clean readings" : `${fault} (${value})`;
    $("source-name").textContent = id ? `${id} (cycles 10 & 50)` : "Select a sample cell";
    $("source-detail").textContent = item ? `· ${testRunLabel(item)} · ${faultText}` : "";
    $("source-badge").textContent = "Demo ready";
    $("source-badge").className = "pill pill-good";
    $("inspect-btn-label").textContent = "Replay recorded lab test";
    $("inspect-btn").disabled = !id;
  } else {
    $("source-name").textContent = "No CSV uploaded";
    $("source-detail").textContent = "· Drop a 50-cycle CSV above or enable Demo mode";
    $("source-badge").textContent = "Waiting for CSV";
    $("source-badge").className = "pill pill-neutral";
    $("inspect-btn-label").textContent = "Load & check readings";
    $("inspect-btn").disabled = true;
  }
  updateHeaderPill();
}

function showError(msg) {
  const box = $("step1-error");
  box.hidden = !msg;
  box.textContent = msg || "";
}

function stopStream() {
  if (state.streamSource) {
    state.streamSource.close();
    state.streamSource = null;
  }
}

function activateLoadedResult(data, faultInfo) {
  state.current = data;
  state.revealed = null;
  state.operatorFlagged = false;
  state.operatorReason = "";
  state.savedRunKey = null;
  state.runKey = `${data.id}:${data.minLife}:${faultInfo}:${Date.now()}`;
  state.maxUnlockedStep = 2;
  $("stream-box").hidden = true;
  $("inspect-btn").disabled = false;
  updateHeaderPill();
  goToStep(2);
}

async function fetchGateAndAdvance(cellId) {
  const minLife = Number($("min-lifetime").value) || 600;
  const { fault, value } = parseFault();
  const params = new URLSearchParams({
    cell: cellId,
    min_life: String(minLife),
    fault,
    value: String(value),
  });
  const resp = await apiRequest(`/api/gate?${params.toString()}`);
  const data = await resp.json();
  if (!resp.ok) throw new Error(data.error || "Failed to evaluate cell");

  const customId = $("cell-id-input").value.trim();
  data.sourceCellId = cellId;
  if (customId) data.id = customId;
  activateLoadedResult(data, `${fault}:${value}`);
}

async function startInspection() {
  showError("");
  const minLife = Number($("min-lifetime").value);
  if (!Number.isFinite(minLife) || minLife < 100 || minLife > 2000) {
    showError("Required cycle life must be between 100 and 2,000 cycles.");
    return;
  }

  if (state.uploadedCsv) {
    const customId =
      $("cell-id-input").value.trim() ||
      state.uploadedCsv.filename.replace(/\.csv$/i, "") ||
      "Uploaded-Cell";
    $("inspect-btn").disabled = true;
    try {
      const resp = await apiRequest("/api/upload", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          filename: `${customId}.csv`,
          csv: state.uploadedCsv.text,
          min_life: minLife,
          fault: "clean",
          value: 0,
        }),
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || "CSV validation failed");
      data.id = customId;
      activateLoadedResult(data, "csv");
    } catch (err) {
      showError(err.message);
      $("inspect-btn").disabled = false;
    }
    return;
  }

  if (!state.demoMode) {
    showError("Upload a test CSV file or turn on Demo mode to replay a lab test.");
    return;
  }

  const cellId = $("sample-battery").value;
  if (!cellId) return;
  const { fault, value } = parseFault();

  stopStream();
  $("inspect-btn").disabled = true;
  $("stream-box").hidden = false;
  $("stream-fill").style.width = "0%";
  $("stream-label").textContent = `Replaying recorded lab test for ${cellId}…`;
  $("st-cycle").textContent = "—";
  $("st-volt").textContent = "—";
  $("st-ah").textContent = "—";
  $("st-gap").textContent = "—";

  const params = new URLSearchParams({
    cell: cellId,
    fault,
    value: String(value),
    delay: "0.02",
  });
  const streamUrl = `/api/stream?${params.toString()}`;
  const es = window.cellGatePages
    ? window.cellGatePages.stream(streamUrl)
    : new EventSource(streamUrl);
  state.streamSource = es;

  es.onmessage = async (event) => {
    const pkt = JSON.parse(event.data);
    if (pkt.event === "chunk") {
      const pct = Math.min(100, Math.round((100 * pkt.sentTotal) / pkt.totalSamples));
      $("stream-fill").style.width = `${pct}%`;
      $("st-cycle").textContent = `Cycle ${pkt.cycle} (${pkt.samplesInCycle}/${pkt.cycleTotal})`;
      $("st-volt").textContent = `${pkt.latestV.toFixed(3)} V`;
      $("st-ah").textContent = `${pkt.dischargeAh.toFixed(3)} Ah`;
      $("st-gap").textContent = `${pkt.maxGapS.toFixed(1)} s`;
    } else if (pkt.event === "complete") {
      stopStream();
      $("stream-fill").style.width = "100%";
      $("stream-label").textContent = "Replay complete — checking readings…";
      try {
        await fetchGateAndAdvance(cellId);
      } catch (err) {
        showError(err.message);
        $("inspect-btn").disabled = false;
      }
    }
  };

  es.onerror = () => {
    stopStream();
    $("stream-box").hidden = true;
    $("inspect-btn").disabled = false;
    showError("Lab test replay stream interrupted.");
  };
}

function renderStep2() {
  const d = state.current;
  const chk = d.checks;

  $("chart-subtitle").textContent = `${d.id} · ${testRunLabel(d)} · ${d.chemistry}`;
  $("metric-cap10").textContent = `${d.metrics.capacity10.toFixed(3)} Ah`;
  $("metric-cap50").textContent = `${d.metrics.capacity50.toFixed(3)} Ah`;
  $("metric-retention").textContent = `${d.metrics.retentionPct.toFixed(1)}%`;

  $("chk-cycles-detail").textContent = "Cycles 10 and 50 present";
  $("chk-cycles-badge").textContent = "Pass";
  $("chk-cycles-badge").className = "pill pill-good";

  $("chk-gap-detail").textContent = chk.gapOk
    ? `Max sample gap ${chk.gapSeconds.toFixed(1)} s (limit ${chk.gapLimitSeconds.toFixed(1)} s)`
    : `Failed: max sample gap ${chk.gapSeconds.toFixed(1)} s exceeds ${chk.gapLimitSeconds.toFixed(1)} s limit`;
  $("chk-gap-badge").textContent = chk.gapOk ? "Pass" : "Fail";
  $("chk-gap-badge").className = chk.gapOk ? "pill pill-good" : "pill pill-bad";

  $("chk-volt-detail").textContent = chk.voltageOk
    ? `${chk.voltageMin.toFixed(2)} V – ${chk.voltageMax.toFixed(2)} V (covers 2.90–3.30 V)`
    : `Failed: ${chk.voltageMin.toFixed(2)} V – ${chk.voltageMax.toFixed(2)} V misses 2.90–3.30 V in at least one cycle`;
  $("chk-volt-badge").textContent = chk.voltageOk ? "Pass" : "Fail";
  $("chk-volt-badge").className = chk.voltageOk ? "pill pill-good" : "pill pill-bad";

  $("chk-fam-detail").textContent = chk.familiarOk
    ? "Readings match the model's reference cells"
    : "Readings differ from the model's reference cells";
  $("chk-fam-badge").textContent = chk.familiarOk ? "Match" : "Review";
  $("chk-fam-badge").className = chk.familiarOk ? "pill pill-neutral" : "pill pill-warn";

  const pill = $("evidence-status-pill");
  if (!chk.signalOk) {
    pill.textContent = "Signal check failed";
    pill.className = "pill pill-bad";
  } else if (!chk.familiarOk) {
    pill.textContent = "Readings differ from reference cells";
    pill.className = "pill pill-warn";
  } else {
    pill.textContent = "Reading checks passed";
    pill.className = "pill pill-good";
  }

  $("flag-box").hidden = !state.operatorFlagged;
  $("flag-reason-input").value = state.operatorReason;
  $("flag-error").hidden = true;

  renderVQChart(d.curves);
}

function renderVQChart(curves) {
  const svg = $("vq-svg");
  const allPts = [...curves.c10, ...curves.c50];
  const maxQ = Math.max(1.15, ...allPts.map((p) => p.q));
  const qMax = Math.ceil(maxQ * 10) / 10;
  const vMin = 1.9;
  const vMax = 3.7;
  const x0 = 56, x1 = 536, y0 = 20, y1 = 228;
  const sx = (q) => x0 + (q / qMax) * (x1 - x0);
  const sy = (v) => y1 - ((v - vMin) / (vMax - vMin)) * (y1 - y0);

  const pathFor = (pts) =>
    pts.map((p, i) => `${i === 0 ? "M" : "L"}${sx(p.q).toFixed(1)},${sy(p.v).toFixed(1)}`).join(" ");

  const vTicks = [2.0, 2.4, 2.8, 3.2, 3.6];
  const qTicks = [0, 0.3, 0.6, 0.9, qMax];

  svg.innerHTML = `
    ${vTicks
      .map(
        (v) => `
      <line x1="${x0}" y1="${sy(v).toFixed(1)}" x2="${x1}" y2="${sy(v).toFixed(1)}" stroke="#E1E3E3" stroke-width="1"></line>
      <text x="${x0 - 8}" y="${(sy(v) + 4).toFixed(1)}" text-anchor="end" fill="#3F484A" font-family="Source Code Pro, monospace" font-size="11">${v.toFixed(1)} V</text>
    `
      )
      .join("")}
    ${qTicks
      .map(
        (q) => `
      <text x="${sx(q).toFixed(1)}" y="${y1 + 18}" text-anchor="middle" fill="#3F484A" font-family="Source Code Pro, monospace" font-size="11">${q.toFixed(1)}</text>
    `
      )
      .join("")}
    <line x1="${x0}" y1="${y1}" x2="${x1}" y2="${y1}" stroke="#BFC8C9" stroke-width="1.5"></line>
    <line x1="${x0}" y1="${y0}" x2="${x0}" y2="${y1}" stroke="#BFC8C9" stroke-width="1.5"></line>
    <text x="${(x0 + x1) / 2}" y="268" text-anchor="middle" fill="#3F484A" font-family="Commissioner, sans-serif" font-size="12">Discharge Capacity (Ah)</text>
    <path d="${pathFor(curves.c10)}" fill="none" stroke="#6F797A" stroke-width="2" stroke-dasharray="5 3"></path>
    <path d="${pathFor(curves.c50)}" fill="none" stroke="#004349" stroke-width="2.6"></path>
  `;
}

function renderStep3() {
  const d = state.current;
  const rec = computeRecommendation();

  $("decision-subtitle").textContent =
    `${d.id} · compared against your ${fmt(d.minLife)}-cycle requirement.`;

  const banner = $("verdict-banner");
  banner.className = `verdict-banner ${rec.ok ? "accept" : "full-test"}`;
  $("verdict-icon").innerHTML = rec.ok
    ? `<svg width="32" height="32" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><polyline points="8 12 11 15 16 9"/></svg>`
    : `<svg width="32" height="32" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg>`;

  $("verdict-title").textContent = rec.title;
  $("verdict-subtitle-line").textContent = rec.subtitle;
  $("verdict-badge").textContent = rec.badge;
  $("rec-what").textContent = rec.what;
  $("rec-why").textContent = rec.why;
  $("rec-next").textContent = rec.next;

  $("card-predicted").textContent = `${fmt(d.prediction)} cycles`;
  $("card-range").textContent = `${fmt(d.low)} – ${fmt(d.high)}`;
  $("card-range").style.color = rec.ok ? "var(--accept)" : "var(--full-test)";
  $("card-required").textContent = `${fmt(d.minLife)} cycles`;

  $("legend-req").textContent = `Required (${fmt(d.minLife)})`;
  $("legend-rng").textContent = `Estimated range (${fmt(d.low)}–${fmt(d.high)})`;

  const chk = d.checks;
  $("decision-details").innerHTML = `
    <div><strong>Calibration target:</strong> 90% on B1+B2 development cells</div>
    <div><strong>Fixed error margin:</strong> ±${fmt(d.margin)} cycles (B3 measured coverage: 88.4%)</div>
    <div><strong>Feature distance:</strong> ${chk.distance.toFixed(2)} (limit ${chk.distanceLimit.toFixed(2)})</div>
    <div><strong>Max sample gap:</strong> ${chk.gapSeconds.toFixed(1)} s (limit ${chk.gapLimitSeconds.toFixed(1)} s)</div>
    <div><strong>Common voltage span:</strong> ${chk.voltageMin.toFixed(2)} V – ${chk.voltageMax.toFixed(2)} V</div>
    <div><strong>Scope:</strong> MATR LFP/graphite lab cells (1.1 Ah, 30 °C); cycle life only</div>
  `;

  renderRangeBar(d, rec.ok);
}

function renderRangeBar(d, isAccept) {
  const svg = $("range-svg");
  const maxAxis = Math.ceil(Math.max(1600, d.high + 120, d.minLife + 200) / 200) * 200;
  const x0 = 40, x1 = 760;
  const sx = (v) => x0 + (Math.max(0, Math.min(maxAxis, v)) / maxAxis) * (x1 - x0);

  const rx = sx(d.low);
  const rw = Math.max(4, sx(d.high) - rx);
  const px = sx(d.prediction);
  const mx = sx(d.minLife);
  const fill = isAccept ? "#DCFCE7" : "#FEF3C7";
  const stroke = isAccept ? "#15803D" : "#B45309";
  const ink = isAccept ? "#14532D" : "#78350F";

  const ticks = [0, Math.round(maxAxis * 0.25), Math.round(maxAxis * 0.5), Math.round(maxAxis * 0.75), maxAxis];

  svg.innerHTML = `
    <rect x="${x0}" y="38" width="${x1 - x0}" height="16" rx="8" fill="#ECEEEE"></rect>
    <rect x="${rx.toFixed(1)}" y="38" width="${rw.toFixed(1)}" height="16" rx="8" fill="${fill}" stroke="${stroke}" stroke-width="2"></rect>
    <line x1="${mx.toFixed(1)}" y1="20" x2="${mx.toFixed(1)}" y2="70" stroke="#B45309" stroke-width="2.5" stroke-dasharray="4 3"></line>
    <text x="${mx.toFixed(1)}" y="14" text-anchor="middle" fill="#B45309" font-family="Commissioner, sans-serif" font-size="12" font-weight="700">Required: ${fmt(d.minLife)}</text>
    <circle cx="${px.toFixed(1)}" cy="46" r="8" fill="${stroke}" stroke="#FFFFFF" stroke-width="2.5"></circle>
    <text x="${px.toFixed(1)}" y="14" text-anchor="middle" fill="${ink}" font-family="Commissioner, sans-serif" font-size="12" font-weight="600">Estimate: ${fmt(d.prediction)}</text>
    <text x="${rx.toFixed(1)}" y="86" text-anchor="middle" fill="${ink}" font-family="Source Code Pro, monospace" font-size="12" font-weight="600">${fmt(d.low)}</text>
    <text x="${(rx + rw).toFixed(1)}" y="86" text-anchor="middle" fill="${ink}" font-family="Source Code Pro, monospace" font-size="12" font-weight="600">${fmt(d.high)}</text>
    ${ticks
      .map(
        (t, idx) => `<text x="${sx(t).toFixed(1)}" y="102" text-anchor="${idx === 0 ? "start" : idx === ticks.length - 1 ? "end" : "middle"}" fill="#6F797A" font-family="Source Code Pro, monospace" font-size="11">${fmt(t)}</text>`
      )
      .join("")}
  `;
}

function renderStep4() {
  const d = state.current;
  const rec = computeRecommendation();
  const isSaved = state.savedRunKey === state.runKey;

  $("save-cell-id").textContent = d.id;
  $("save-test-run").textContent = testRunLabel(d);
  $("save-required").textContent = `${fmt(d.minLife)} cycles`;
  $("save-recommendation").textContent = rec.title;
  $("save-range").textContent = `${fmt(d.low)} – ${fmt(d.high)} cycles`;
  $("save-next-action").textContent = rec.next;

  if (state.operatorFlagged && $("override-reason-input").value.trim() === "") {
    $("override-reason-input").value = `Flagged in Step 2: ${state.operatorReason}`;
  }

  $("save-error").hidden = true;
  if (isSaved) {
    $("save-state-badge").textContent = "Saved on this device";
    $("save-state-badge").className = "pill pill-good";
    $("save-status-note").textContent = "Recorded in this device's local screening log.";
    $("save-decision-btn").textContent = "Decision saved";
    $("save-decision-btn").disabled = true;
    $("override-select").disabled = true;
    $("override-reason-input").disabled = true;
  } else {
    $("save-state-badge").textContent = "Unsaved";
    $("save-state-badge").className = "pill pill-warn";
    $("save-status-note").textContent = "Click Save decision to record this result on this device.";
    $("save-decision-btn").textContent = "Save decision";
    $("save-decision-btn").disabled = false;
    $("override-select").disabled = false;
    $("override-reason-input").disabled = false;
  }

  // Demo mode outcome audit: only in Demo mode AND after saving
  const showDemoCard = state.demoMode && d.role !== "uploaded";
  $("demo-outcome-card").hidden = !showDemoCard;
  if (showDemoCard) {
    if (!isSaved) {
      $("demo-outcome-hint").textContent =
        "Save the decision above first, then click Show recorded cycle life.";
      $("reveal-btn").disabled = true;
      $("reveal-btn").textContent = "Show recorded cycle life";
    } else if (!state.revealed) {
      $("demo-outcome-hint").textContent =
        "Decision saved. Checking recorded cycle life leaves your saved decision and tally unchanged.";
      $("reveal-btn").disabled = false;
      $("reveal-btn").textContent = "Show recorded cycle life";
    } else {
      $("demo-outcome-hint").textContent =
        "Recorded cycle life shown for demo review (saved decision unchanged).";
      $("reveal-btn").disabled = true;
      $("reveal-btn").textContent = "Recorded cycle life shown";
    }
  }

  if (!state.revealed) {
    $("truth-panel").hidden = true;
  } else {
    renderTruthPanel();
  }
}

function saveCurrentDecision() {
  if (!state.current) return;
  if (state.savedRunKey === state.runKey) return;

  const d = state.current;
  const rec = computeRecommendation();
  const overrideType = $("override-select").value;
  const noteText = $("override-reason-input").value.trim();

  if (overrideType !== "none" && !noteText) {
    $("save-error").hidden = false;
    $("save-error").textContent = "Enter a reason when overriding the recommendation.";
    return;
  }

  let finalDecision = rec.title;
  let meetsScreen = rec.ok;
  if (overrideType === "override_refer") {
    finalDecision = "Operator override: Hold / verify";
    meetsScreen = false;
  } else if (overrideType === "override_advance") {
    finalDecision = "Operator override: Advance to next step";
    meetsScreen = true;
  }

  const entry = {
    runKey: state.runKey,
    cellId: d.id,
    testRun: testRunLabel(d),
    requiredCycles: d.minLife,
    recommendation: finalDecision,
    meetsScreen,
    overrideReason: noteText || (state.operatorFlagged ? state.operatorReason : ""),
    savedAt: new Date().toISOString(),
  };

  state.savedDecisions.unshift(entry);
  state.savedRunKey = state.runKey;
  persistSavedDecisions();
  renderTallyAndLog();
  renderStep4();
}

function renderTruthPanel() {
  const d = state.current;
  const rev = state.revealed;
  const rec = computeRecommendation();
  const panel = $("truth-panel");
  panel.hidden = false;

  if (rev.life === null || rev.life === undefined) {
    panel.className = "truth-panel neutral";
    $("res-true-life").textContent = rev.observedThrough
      ? `Stopped at cycle ${fmt(rev.observedThrough)} (> 0.88 Ah)`
      : "No recorded endpoint";
    $("res-true-error").textContent = "—";
    $("res-verdict-pill").textContent = "Endpoint not reached";
    $("res-verdict-pill").className = "pill pill-neutral";
    $("demo-replay-summary").textContent =
      "Replay summary: endpoint was not reached in the recording.";
    return;
  }

  const err = rev.life - d.prediction;
  const sign = err >= 0 ? "+" : "";
  $("res-true-life").textContent = `${fmt(rev.life)} cycles`;
  $("res-true-error").textContent = `${sign}${fmt(err)} cycles`;

  const meetsReq = rev.life >= d.minLife;
  if (rec.ok && meetsReq) {
    panel.className = "truth-panel good";
    $("res-verdict-pill").textContent = "Recorded life met the requirement.";
    $("res-verdict-pill").className = "pill pill-good";
  } else if (rec.ok && !meetsReq) {
    panel.className = "truth-panel bad";
    $("res-verdict-pill").textContent = "Recorded life was below the requirement.";
    $("res-verdict-pill").className = "pill pill-bad";
  } else if (!rec.ok && !meetsReq) {
    panel.className = "truth-panel good";
    $("res-verdict-pill").textContent = "Recorded life was below the requirement.";
    $("res-verdict-pill").className = "pill pill-good";
  } else {
    panel.className = "truth-panel neutral";
    $("res-verdict-pill").textContent = "Recorded life met the requirement (referred).";
    $("res-verdict-pill").className = "pill pill-neutral";
  }

  $("demo-replay-summary").textContent = rec.ok
    ? `${fmt(d.savedCycles)} fewer cycles in this replay, assuming a ${fmt(d.minLife)}-cycle verification test.`
    : `No cycle reduction in this replay (referred at cycle 50 vs. ${fmt(d.minLife)}-cycle verification test).`;
}

async function showRecordedLife() {
  if (!state.current || state.savedRunKey !== state.runKey) return;
  if (!state.demoMode || state.current.role === "uploaded") return;
  const targetId = state.current.sourceCellId || state.current.id;
  const resp = await apiRequest(`/api/reveal?cell=${encodeURIComponent(targetId)}`);
  const data = await resp.json();
  if (!resp.ok) return;
  state.revealed = data;
  renderStep4();
}

function renderTallyAndLog() {
  const list = state.savedDecisions;
  const total = list.length;
  const meets = list.filter((x) => x.meetsScreen).length;
  const referred = total - meets;

  $("tally-processed").textContent = String(total);
  $("tally-accepted").textContent = total ? `${meets} (${Math.round((100 * meets) / total)}%)` : "0";
  $("tally-referred").textContent = String(referred);

  $("saved-log-summary").textContent = `Saved decisions on this device (${total})`;
  $("saved-log-empty").hidden = total > 0;
  $("saved-log-wrap").hidden = total === 0;

  const tbody = $("saved-log-body");
  tbody.replaceChildren();
  for (const item of list) {
    const tr = document.createElement("tr");
    for (const val of [
      item.cellId,
      item.testRun,
      `${fmt(item.requiredCycles)} cycles`,
      item.recommendation,
      item.overrideReason || "—",
    ]) {
      const td = document.createElement("td");
      td.textContent = val;
      tr.appendChild(td);
    }
    tbody.appendChild(tr);
  }
}

function populateCatalog(cells) {
  const select = $("sample-battery");
  select.replaceChildren();
  const groups = [
    ["MATR Batch 3 · Evaluation (43)", cells.filter((c) => c.dataset === "MATR" && c.batch === 3)],
    ["MATR Batch 4 · Stress test (45)", cells.filter((c) => c.dataset === "MATR" && c.batch === 4)],
    ["HUST · External replay (12)", cells.filter((c) => c.dataset === "HUST")],
  ];
  for (const [label, list] of groups) {
    if (!list.length) continue;
    const og = document.createElement("optgroup");
    og.label = label;
    for (const c of list) {
      const opt = document.createElement("option");
      opt.value = c.id;
      opt.textContent = `${c.id} (${testRunLabel(c)})`;
      og.appendChild(opt);
    }
    select.appendChild(og);
  }
  if ([...select.options].some((o) => o.value === "b3c7")) {
    select.value = "b3c7";
  }
  updateSourceStatus();
}

function handleCsvFile(file) {
  if (!file) return;
  const reader = new FileReader();
  reader.onload = () => {
    state.uploadedCsv = { filename: file.name, text: String(reader.result || "") };
    if (!$("cell-id-input").value.trim()) {
      $("cell-id-input").value = file.name.replace(/\.csv$/i, "");
    }
    updateSourceStatus();
  };
  reader.readAsText(file);
}

function resetToStep1() {
  stopStream();
  state.current = null;
  state.runKey = null;
  state.savedRunKey = null;
  state.revealed = null;
  state.operatorFlagged = false;
  state.operatorReason = "";
  state.maxUnlockedStep = 1;
  $("override-select").value = "none";
  $("override-reason-input").value = "";
  updateSourceStatus();
  goToStep(1);
}

async function init() {
  state.savedDecisions = loadSavedDecisions();
  renderTallyAndLog();

  const inspect = $("inspect-btn");
  if (window.cellGatePages) {
    inspect.disabled = true;
    $("inspect-btn-label").textContent = "Loading model and sample data…";
  }
  const resp = await apiRequest("/api/gate_catalog");
  const data = await resp.json();
  if (!resp.ok) throw new Error(data.error || "Could not load the CellGate model.");
  inspect.disabled = false;
  $("inspect-btn-label").textContent = "Load & check readings";
  state.catalog = data.cells;
  state.margin = data.margin;
  state.distanceLimit = data.distanceLimit;
  populateCatalog(data.cells);
  setDemoMode(false);

  $("demo-toggle-btn").addEventListener("click", () => setDemoMode(!state.demoMode));
  $("enable-demo-inline-btn").addEventListener("click", () => setDemoMode(true));

  $("test-plan-select").addEventListener("change", () => {
    const val = $("test-plan-select").value;
    if (val !== "custom") {
      $("min-lifetime").value = val;
    }
  });
  $("min-lifetime").addEventListener("input", () => {
    const val = $("min-lifetime").value;
    $("test-plan-select").value = ["500", "600", "700"].includes(val) ? val : "custom";
  });

  $("cell-id-input").addEventListener("input", updateHeaderPill);
  $("sample-battery").addEventListener("change", () => {
    state.uploadedCsv = null;
    $("csv-upload").value = "";
    if (state.demoMode) {
      $("cell-id-input").value = $("sample-battery").value;
    }
    updateSourceStatus();
  });
  $("fault-select").addEventListener("change", updateSourceStatus);
  $("csv-upload").addEventListener("change", (e) => handleCsvFile(e.target.files[0]));

  const dz = $("dropzone");
  dz.addEventListener("dragover", (e) => {
    e.preventDefault();
    dz.classList.add("dragover");
  });
  dz.addEventListener("dragleave", () => dz.classList.remove("dragover"));
  dz.addEventListener("drop", (e) => {
    e.preventDefault();
    dz.classList.remove("dragover");
    if (e.dataTransfer.files.length) handleCsvFile(e.dataTransfer.files[0]);
  });

  $("download-csv-btn").addEventListener("click", () => {
    const cellId = $("sample-battery").value;
    if (!cellId) return;
    const { fault, value } = parseFault();
    const q = new URLSearchParams({ cell: cellId, fault, value: String(value) });
    const url = `/api/sample-csv?${q.toString()}`;
    if (window.cellGatePages) {
      window.cellGatePages.download(url, `${cellId}_cycles_10_50.csv`)
        .catch((error) => showError(error.message));
    } else {
      window.location.href = url;
    }
  });

  $("inspect-btn").addEventListener("click", startInspection);
  $("skip-stream-btn").addEventListener("click", async () => {
    stopStream();
    const cellId = $("sample-battery").value;
    if (!cellId) return;
    try {
      await fetchGateAndAdvance(cellId);
    } catch (err) {
      showError(err.message);
      $("inspect-btn").disabled = false;
    }
  });

  // Step 2: Flag a problem & record why, or Review recommendation
  $("flag-problem-btn").addEventListener("click", () => {
    $("flag-box").hidden = false;
    $("flag-error").hidden = true;
    $("flag-reason-input").focus();
  });
  $("cancel-flag-btn").addEventListener("click", () => {
    $("flag-box").hidden = true;
    $("flag-error").hidden = true;
  });
  $("confirm-flag-btn").addEventListener("click", () => {
    const reason = $("flag-reason-input").value.trim();
    if (!reason) {
      $("flag-error").hidden = false;
      return;
    }
    state.operatorFlagged = true;
    state.operatorReason = reason;
    state.maxUnlockedStep = Math.max(state.maxUnlockedStep, 3);
    goToStep(3);
  });
  $("continue-decision-btn").addEventListener("click", () => {
    state.operatorFlagged = false;
    state.operatorReason = "";
    state.maxUnlockedStep = Math.max(state.maxUnlockedStep, 3);
    goToStep(3);
  });

  // Step 3 -> Step 4
  $("decision-next-btn").addEventListener("click", () => {
    state.maxUnlockedStep = Math.max(state.maxUnlockedStep, 4);
    goToStep(4);
  });

  // Step 4: Save decision, Demo show recorded life, Next cell
  $("save-decision-btn").addEventListener("click", saveCurrentDecision);
  $("reveal-btn").addEventListener("click", showRecordedLife);
  $("next-battery-btn").addEventListener("click", resetToStep1);

  $("reset-tally-btn").addEventListener("click", () => {
    state.savedDecisions = [];
    state.savedRunKey = null;
    persistSavedDecisions();
    renderTallyAndLog();
    if (state.step === 4 && state.current) renderStep4();
  });
}

init().catch((error) => showError(error.message));
