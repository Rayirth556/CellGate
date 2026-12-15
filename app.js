const $ = (id) => document.getElementById(id);
const state = { cells: [], result: null, request: 0 };
const settings = {
  clean: [0, 0, 0, ""],
  offset: [-30, 30, 5, "mV"],
  noise: [0, 15, 5, "mV σ"],
  gain: [-5, 5, 1, "%"],
  dropout: [0, 10, 5, "%"],
};
const number = (value) => Math.round(value).toLocaleString();

async function api(route, args = {}) {
  const response = await fetch(
    "/api/" + route + "?" + new URLSearchParams(args),
  );
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Request failed");
  return data;
}
function args() {
  const cell = state.cells.find((c) => c.id === $("cell").value);
  return {
    cell: cell.id,
    dataset: cell.dataset,
    cycles: $("cycles").value,
    fault: $("fault").value,
    value: $("value").value,
    width: $("widthTolerance").value,
  };
}
function magnitude() {
  $("magnitude").textContent =
    $("value").value + " " + settings[$("fault").value][3];
}
function faultChange() {
  $("channel").value = $("fault").value === "gain" ? "I" : "V";
  const [min, max, value] = settings[$("fault").value];
  Object.assign($("value"), { min, max, value, disabled: min === max });
  magnitude();
  update();
}
async function update() {
  const request = ++state.request;
  $("error").hidden = true;
  $("truth").textContent = "";
  $("reveal").disabled = true;
  $("action").textContent = "Computing…";
  $("scores").replaceChildren();
  $("cohort").textContent = "Recalculating for the selected tolerance…";
  $("extra").textContent = "";
  try {
    const selected = args();
    const result = await api("replay", selected);
    if (request !== state.request) return;
    state.result = result;
    $("action").textContent = result.action;
    $("reason").textContent = result.reasons.join(" ");
    $("decisionPanel").className =
      "panel decision " +
      (result.action === "Accept estimate"
        ? "good"
        : result.action === "Full test"
          ? "bad"
          : "");
    $("prediction").textContent = number(result.prediction);
    $("interval").textContent =
      number(result.low) + "–" + number(result.high) + " remaining cycles";
    $("advance").disabled = result.checkpoint === 50;
    $("advance").textContent =
      result.checkpoint === 50
        ? "50 cycles available"
        : "Collect 30 more cycles";
    $("reveal").disabled = false;
    $("signal").textContent = result.quality.bad
      ? "Review readings"
      : "Usable readings";
    $("gap").textContent =
      "Largest sample gap " +
      result.quality.gap.toFixed(1) +
      " s · typical " +
      result.quality.typical.toFixed(1) +
      " s";
    $("familiar").textContent =
      result.distance <= result.distanceLimit
        ? "Within threshold"
        : "Unfamiliar behaviour";
    $("distance").textContent =
      "Feature distance " +
      result.distance.toFixed(2) +
      " · limit " +
      result.distanceLimit.toFixed(2);
    $("width").textContent = number(result.width) + " cycles";
    $("widthLimit").textContent =
      "Shared width tolerance " + number(result.widthLimit) + " cycles";
    $("chartCaption").textContent =
      "Cycle " + result.checkpoint + " · voltage versus elapsed time";
    draw();
    await score(selected, request);
  } catch (error) {
    if (request !== state.request) return;
    $("error").hidden = false;
    $("error").textContent = error.message;
    $("action").textContent = "Replay unavailable";
  }
}
async function score(selected = args(), request = state.request) {
  $("cohort").textContent =
    "Evaluating physical cells under this fault setting…";
  const result = await api("score", selected);
  if (request !== state.request) return;
  $("cohort").textContent =
    result.count +
    " unseen " +
    selected.dataset +
    " cells · " +
    result.observedCount +
    " observed endpoints · " +
    $("fault").selectedOptions[0].text +
    " · " +
    $("magnitude").textContent;
  $("scores").replaceChildren();
  for (const row of result.rows) {
    const tr = document.createElement("tr");
    if (row.strategy === "Selective testing") tr.className = "selected";
    const coverage =
      row.coverage === null
        ? row.accepted
          ? "Endpoint unobserved"
          : "No accepted estimates"
        : (row.coverage * 100).toFixed(1) +
          "% (" +
          row.covered +
          "/" +
          row.labelledAccepted +
          ")";
    const width =
      row.medianWidth === null ? "—" : number(row.medianWidth) + " cycles";
    const values = [
      row.strategy,
      row.meanCycles.toFixed(1),
      row.accepted + " / " + result.count,
      coverage,
      row.allCoverage === null
        ? "Endpoint unobserved"
        : (row.allCoverage * 100).toFixed(1) + "%",
      width,
      row.referred,
    ];
    for (const value of values) {
      const td = document.createElement("td");
      td.textContent = value;
      tr.append(td);
    }
    $("scores").append(tr);
  }
  $("extra").textContent =
    result.extraTested +
    " cells received 30 extra cycles. " +
    result.narrowed +
    " intervals narrowed; " +
    result.coveredAfterExtra +
    " contained the recorded lifetime after extra testing.";
}
function draw() {
  if (!state.result) return;
  $("chartCaption").textContent =
    "Cycle " +
    state.result.checkpoint +
    " · " +
    ($("channel").value === "I" ? "current" : "voltage") +
    " versus elapsed time";
  const canvas = $("chart"),
    rect = canvas.getBoundingClientRect(),
    dpr = devicePixelRatio || 1;
  canvas.width = rect.width * dpr;
  canvas.height = rect.height * dpr;
  const ctx = canvas.getContext("2d");
  ctx.scale(dpr, dpr);
  const w = rect.width,
    h = rect.height,
    pad = { left: 55, right: 18, top: 20, bottom: 40 };
  const traces = [state.result.reference, state.result.trace];
  const points = traces.map((trace) =>
    trace.t
      .map((t, i) => [t / 60, trace[$("channel").value][i], trace.I[i]])
      .filter((p) => !$("zoom").checked || p[2] < -0.1),
  );
  const all = points.flat(),
    xs = all.map((p) => p[0]),
    ys = all.map((p) => p[1]);
  const xmin = Math.min(...xs),
    xmax = Math.max(...xs),
    ymin = Math.min(...ys) - 0.03,
    ymax = Math.max(...ys) + 0.03;
  const x = (v) =>
    pad.left + ((v - xmin) / (xmax - xmin)) * (w - pad.left - pad.right);
  const y = (v) =>
    h - pad.bottom - ((v - ymin) / (ymax - ymin)) * (h - pad.top - pad.bottom);
  ctx.font = "11px system-ui";
  for (let i = 0; i <= 4; i++) {
    const v = ymin + ((ymax - ymin) * i) / 4;
    ctx.strokeStyle = "#e8edef";
    ctx.beginPath();
    ctx.moveTo(pad.left, y(v));
    ctx.lineTo(w - pad.right, y(v));
    ctx.stroke();
    ctx.fillStyle = "#718087";
    ctx.fillText(
      v.toFixed(2) + ($("channel").value === "I" ? " A" : " V"),
      3,
      y(v) + 4,
    );
    const t = xmin + ((xmax - xmin) * i) / 4;
    ctx.fillText(t.toFixed(1), x(t) - 8, h - 18);
  }
  ctx.fillText("Elapsed minutes", Math.max(pad.left, w / 2 - 40), h - 2);
  points.forEach((series, index) => {
    ctx.strokeStyle = index ? "#d16b3c" : "#2a87be";
    ctx.lineWidth = index ? 1.5 : 2.5;
    ctx.beginPath();
    series.forEach((p, i) => {
      if (i === 0 || p[0] - series[i - 1][0] > 0.5)
        ctx.moveTo(x(p[0]), y(p[1]));
      else ctx.lineTo(x(p[0]), y(p[1]));
    });
    ctx.stroke();
  });
}
$("cell").onchange = () => {
  $("cycles").value = "20";
  update();
};
$("cycles").onchange = update;
$("widthTolerance").onchange = update;
$("fault").onchange = faultChange;
let timer;
$("value").oninput = () => {
  magnitude();
  clearTimeout(timer);
  timer = setTimeout(update, 180);
};
$("advance").onclick = () => {
  $("cycles").value = "50";
  update();
};
$("zoom").onchange = draw;
$("channel").onchange = draw;
$("reset").onclick = () => {
  $("cycles").value = "20";
  $("fault").value = "clean";
  faultChange();
};
$("refresh").onclick = () =>
  score().catch((e) => {
    $("error").textContent = e.message;
    $("error").hidden = false;
  });
$("reveal").onclick = async () => {
  const request = state.request;
  try {
    const result = await api("reveal", { cell: $("cell").value });
    if (request !== state.request) return;
    if (result.life === null) {
      $("truth").textContent =
        "Recorded through " +
        result.observedThrough +
        " cycles. End of life is unobserved.";
      return;
    }
    const left = result.life - state.result.checkpoint;
    const covered = left >= state.result.low && left <= state.result.high;
    $("truth").textContent =
      number(left) +
      " remaining cycles · " +
      (covered ? "inside" : "outside") +
      " the interval";
  } catch (error) {
    $("truth").textContent = error.message;
  }
};
window.addEventListener("resize", draw);
(async () => {
  try {
    const catalog = await api("catalog");
    state.cells = catalog.cells;
    for (const cell of catalog.cells) {
      const option = document.createElement("option");
      option.value = cell.id;
      option.textContent = cell.dataset + " · " + cell.id;
      $("cell").append(option);
    }
    $("dataStatus").textContent =
      catalog.cells.length +
      " recorded evaluation cells · Hardware errors simulated";
    const s = catalog.splits;
    $("split").textContent =
      s.train +
      " fitting cells · " +
      s.calibration +
      " calibration cells · " +
      s.tuning +
      " policy-validation cells · " +
      s.test +
      " evaluation cells. Random seed 2026. Model selection uses development batches. Third-batch results are exploratory after the earlier diagnosis.";
    $("hustStatus").textContent = catalog.hust
      ? "A seeded sample of HUST cells provides external replay. Coverage uses only observed endpoints. Censored cells have no scored lifetime label."
      : "HUST external evaluation is pending data preparation. Current results cover the held-out MATR batch.";
    await update();
  } catch (error) {
    $("error").hidden = false;
    $("error").textContent = error.message;
  }
})();
