const params = new URLSearchParams(window.location.search);
const API_BASE = (params.get("api") || "").replace(/\/$/, "");
const MAX_POINTS = 140;
const GRAVITY = 9.80665;

const el = (id) => document.getElementById(id);

const ui = {
  connPill: el("connPill"),
  connLabel: el("connLabel"),
  enginePill: el("enginePill"),
  llmPill: el("llmPill"),
  scenarioSelect: el("scenarioSelect"),
  hzSelect: el("hzSelect"),
  durationSelect: el("durationSelect"),
  windowSelect: el("windowSelect"),
  realtimeToggle: el("realtimeToggle"),
  startBtn: el("startBtn"),
  stopBtn: el("stopBtn"),
  clearBtn: el("clearBtn"),
  scenarioDesc: el("scenarioDesc"),
  progressBar: el("progressBar"),
  kpiHr: el("kpiHr"),
  kpiHrSub: el("kpiHrSub"),
  kpiHrZ: el("kpiHrZ"),
  kpiHrZSub: el("kpiHrZSub"),
  kpiJerk: el("kpiJerk"),
  kpiMotZSub: el("kpiMotZSub"),
  kpiRpy: el("kpiRpy"),
  kpiSwaySub: el("kpiSwaySub"),
  kpiCadence: el("kpiCadence"),
  kpiCadenceSub: el("kpiCadenceSub"),
  kpiSamples: el("kpiSamples"),
  kpiIntegritySub: el("kpiIntegritySub"),
  quatReadout: el("quatReadout"),
  insightCount: el("insightCount"),
  insightsList: el("insightsList"),
  sumWindows: el("sumWindows"),
  sumSamples: el("sumSamples"),
  sumDrops: el("sumDrops"),
  sumDrift: el("sumDrift"),
  sumBaseHr: el("sumBaseHr"),
  sumBaseSway: el("sumBaseSway"),
  ingestOkBtn: el("ingestOkBtn"),
  ingestBadBtn: el("ingestBadBtn"),
  ingestOutput: el("ingestOutput"),
  hrCanvas: el("hrCanvas"),
  motionCanvas: el("motionCanvas"),
  anomalyCanvas: el("anomalyCanvas"),
  orientationCanvas: el("orientationCanvas"),
};

let scenariosMap = {
  fatigue: "Progressive cardiac drift, elevated head sway, and jerky transitions.",
  steady: "Steady aerobic zone with smooth head/torso alignment.",
  hr_spike: "Baseline aerobic pace interrupted by sudden acute heart-rate spikes.",
  form_drift: "Stable heart rate with increasing roll/pitch instability and jerk bursts.",
  intervals: "Alternating moderate recovery and high-intensity burst intervals.",
  packet_drop: "Simulated Bluetooth sequence gaps and transient jitter.",
};

let eventSource = null;
let rafId = null;
let dirty = true;

const state = {
  samples: [],
  windows: [],
  insights: [],
  totalPackets: 0,
  totalDrops: 0,
  totalAlerts: 0,
  durationS: 24,
  t0Us: null,
  lastRpy: [0, 0, 0],
};

function apiUrl(path) {
  return `${API_BASE}${path}`;
}

function setConnStatus(mode, label) {
  ui.connPill.className = `pill pill-${mode}`;
  ui.connLabel.textContent = label;
}

function hrZoneLabel(bpm) {
  if (bpm < 110) return "Recovery";
  if (bpm < 135) return "Aerobic Base";
  if (bpm < 155) return "Tempo";
  if (bpm < 172) return "Threshold";
  return "VO2 Peak";
}

function clearSession() {
  state.samples = [];
  state.windows = [];
  state.insights = [];
  state.totalPackets = 0;
  state.totalDrops = 0;
  state.totalAlerts = 0;
  state.t0Us = null;
  state.lastRpy = [0, 0, 0];

  ui.progressBar.style.width = "0%";
  ui.kpiHr.textContent = "--";
  ui.kpiHrSub.textContent = "Zone: --";
  ui.kpiHrZ.textContent = "--";
  ui.kpiJerk.textContent = "--";
  ui.kpiMotZSub.textContent = "Motion z: --";
  ui.kpiRpy.textContent = "-- / -- / --";
  ui.kpiSwaySub.textContent = "Roll / Pitch / Yaw (deg)";
  ui.kpiCadence.textContent = "--";
  ui.kpiCadenceSub.textContent = "~-- steps/min";
  ui.kpiSamples.textContent = "0";
  ui.kpiIntegritySub.textContent = "Drops: 0 · Alerts: 0";
  ui.quatReadout.textContent = "rpy = [0.0, 0.0, 0.0] deg";
  ui.insightCount.textContent = "0 windows analyzed";
  ui.sumWindows.textContent = "0";
  ui.sumSamples.textContent = "0";
  ui.sumDrops.textContent = "0";
  ui.sumDrift.textContent = "--";
  ui.sumBaseHr.textContent = "--";
  ui.sumBaseSway.textContent = "--";

  ui.insightsList.replaceChildren();
  const empty = document.createElement("div");
  empty.className = "empty-state";
  empty.append("Click ");
  const strong = document.createElement("strong");
  strong.textContent = "Start Live Stream";
  empty.append(strong, " to receive live SSE telemetry and grounded AI coaching insights from ");
  const code = document.createElement("code");
  code.textContent = "/api/stream";
  empty.append(code, ".");
  ui.insightsList.appendChild(empty);
  dirty = true;
}

function stopStream(nextStatus = "idle", nextLabel = "STOPPED") {
  if (eventSource) {
    eventSource.close();
    eventSource = null;
  }
  ui.startBtn.disabled = false;
  ui.stopBtn.disabled = true;
  if (nextStatus) setConnStatus(nextStatus, nextLabel);
}

function startStream() {
  stopStream(null, "");
  clearSession();

  const scenario = ui.scenarioSelect.value;
  const hz = Number(ui.hzSelect.value);
  const duration = Number(ui.durationSelect.value);
  const windowSeconds = Number(ui.windowSelect.value);
  const realtime = ui.realtimeToggle.checked;
  const stride = hz >= 50 ? 3 : hz >= 20 ? 2 : 1;

  state.durationS = duration;
  ui.startBtn.disabled = true;
  ui.stopBtn.disabled = false;
  setConnStatus("live", "CONNECTING");

  const qs = new URLSearchParams({
    scenario,
    hz: String(hz),
    duration: String(duration),
    window_seconds: String(windowSeconds),
    realtime: realtime ? "true" : "false",
    stride: String(stride),
  });

  eventSource = new EventSource(apiUrl(`/api/stream?${qs.toString()}`));

  eventSource.addEventListener("meta", (ev) => {
    const data = JSON.parse(ev.data);
    ui.enginePill.textContent = `Engine: ${data.engine}`;
    setConnStatus("live", "LIVE SSE");
  });

  eventSource.addEventListener("telemetry", (ev) => {
    const d = JSON.parse(ev.data);
    handleTelemetry(d);
  });

  eventSource.addEventListener("window", (ev) => {
    const w = JSON.parse(ev.data);
    state.windows.push(w);
    ui.sumWindows.textContent = String(state.windows.length);
    if (state.windows.length === 1) {
      const sway = Math.hypot(w.roll_std_deg, w.pitch_std_deg);
      ui.sumBaseHr.textContent = `${w.heart_rate_mean.toFixed(1)} BPM`;
      ui.sumBaseSway.textContent = `${sway.toFixed(2)} deg`;
    }
    if (w.cadence_hz > 0) {
      ui.kpiCadence.textContent = w.cadence_hz.toFixed(2);
      ui.kpiCadenceSub.textContent = `~${Math.round(w.cadence_hz * 120)} steps/min`;
    }
  });

  eventSource.addEventListener("insight", (ev) => {
    const insight = JSON.parse(ev.data);
    state.insights.push(insight);
    renderInsightCard(insight);
    ui.insightCount.textContent = `${state.insights.length} window${state.insights.length === 1 ? "" : "s"} analyzed`;
  });

  eventSource.addEventListener("done", (ev) => {
    const summary = JSON.parse(ev.data);
    ui.sumSamples.textContent = String(summary.total_samples ?? state.totalPackets);
    ui.sumDrops.textContent = String(summary.total_dropped_packets ?? state.totalDrops);
    if (summary.cardiac_drift_bpm_per_min !== null && summary.cardiac_drift_bpm_per_min !== undefined) {
      const d = summary.cardiac_drift_bpm_per_min;
      ui.sumDrift.textContent = `${d >= 0 ? "+" : ""}${d.toFixed(1)} BPM/min`;
    }
    ui.progressBar.style.width = "100%";
    stopStream("done", "COMPLETE");
  });

  eventSource.onerror = () => {
    if (eventSource && eventSource.readyState === EventSource.CLOSED) {
      stopStream("done", "COMPLETE");
    } else {
      stopStream("error", "STREAM ERROR");
    }
  };
}

function handleTelemetry(d) {
  if (state.t0Us === null) state.t0Us = d.timestamp_us;
  const elapsedS = Math.max(0, (d.timestamp_us - state.t0Us) * 1e-6);
  const pct = Math.min(100, (elapsedS / Math.max(1, state.durationS)) * 100);
  ui.progressBar.style.width = `${pct.toFixed(1)}%`;

  const [ax, ay, az] = d.accel_global;
  const dynAccel = Math.hypot(ax, ay, az) - GRAVITY;
  const flags = Array.isArray(d.flags) ? d.flags : [];
  const hrAnomaly = flags.includes("hr_anomaly");
  const motAnomaly = flags.includes("motion_anomaly");

  state.samples.push({
    hr: d.heart_rate_bpm,
    hrZ: d.hr_z_score,
    motZ: d.motion_z_score,
    jerk: d.jerk_norm,
    dynAccel,
    macd: d.macd_histogram,
    rpy: d.euler_rpy_deg,
    hrAnomaly,
    motAnomaly,
  });
  if (state.samples.length > MAX_POINTS) {
    state.samples.shift();
  }

  state.totalPackets += 1;
  state.totalDrops += d.dropped_since_last || 0;
  if (hrAnomaly || motAnomaly) state.totalAlerts += 1;
  state.lastRpy = d.euler_rpy_deg || [0, 0, 0];

  ui.kpiHr.textContent = d.heart_rate_bpm.toFixed(0);
  ui.kpiHrSub.textContent = `Zone: ${hrZoneLabel(d.heart_rate_bpm)}`;
  ui.kpiHrZ.textContent = `${d.hr_z_score >= 0 ? "+" : ""}${d.hr_z_score.toFixed(2)}`;
  ui.kpiHrZ.style.color = Math.abs(d.hr_z_score) >= 2.5 ? "var(--red)" : "var(--text)";
  ui.kpiJerk.textContent = d.jerk_norm.toFixed(1);
  ui.kpiMotZSub.textContent = `Motion z: ${d.motion_z_score >= 0 ? "+" : ""}${d.motion_z_score.toFixed(2)}`;
  ui.kpiRpy.textContent = state.lastRpy.map((v) => v.toFixed(1)).join(" / ");
  ui.quatReadout.textContent = `rpy = [${state.lastRpy.map((v) => v.toFixed(1)).join(", ")}] deg`;
  ui.kpiSamples.textContent = String(state.totalPackets);
  ui.kpiIntegritySub.textContent = `Drops: ${state.totalDrops} · Alerts: ${state.totalAlerts}`;
  ui.sumSamples.textContent = String(state.totalPackets);
  ui.sumDrops.textContent = String(state.totalDrops);

  dirty = true;
}

function renderInsightCard(insight) {
  if (state.insights.length === 1) {
    ui.insightsList.replaceChildren();
  }

  const card = document.createElement("article");
  card.className = `insight-card insight-${insight.status}`;

  const top = document.createElement("div");
  top.className = "insight-top";

  const badges = document.createElement("div");
  badges.className = "insight-badges";

  const winTag = document.createElement("span");
  winTag.className = "chip";
  winTag.textContent = `W${insight.window_index}`;

  const statusTag = document.createElement("span");
  statusTag.className = `status-tag tag-${insight.status}`;
  statusTag.textContent = insight.status;

  badges.append(winTag, statusTag);

  const src = document.createElement("span");
  src.className = "source-tag mono";
  src.style.fontSize = "0.72rem";
  src.textContent = `source: ${insight.source}`;

  top.append(badges, src);

  const summary = document.createElement("p");
  summary.className = "insight-summary";
  summary.textContent = insight.summary;

  const action = document.createElement("div");
  action.className = "insight-action";
  const actionLabel = document.createElement("strong");
  actionLabel.textContent = "Action: ";
  action.append(actionLabel, insight.recommended_action);

  const meta = document.createElement("div");
  meta.className = "insight-meta-row";
  const snap = insight.metrics_snapshot || {};
  const entries = [
    snap.hr_mean !== undefined ? `HR ${snap.hr_mean} BPM` : null,
    snap.sway_rms_deg !== undefined ? `Sway ${snap.sway_rms_deg}°` : null,
    snap.jerk_p95 !== undefined ? `Jerk p95 ${snap.jerk_p95}` : null,
    snap.cadence_hz ? `Cad ${snap.cadence_hz} Hz` : null,
    snap.dropped_packets ? `Drops ${snap.dropped_packets}` : null,
  ].filter(Boolean);
  for (const label of entries) {
    const chip = document.createElement("span");
    chip.className = "chip";
    chip.textContent = label;
    meta.appendChild(chip);
  }

  const details = document.createElement("details");
  details.className = "tool-drawer";
  const sum = document.createElement("summary");
  sum.textContent = `Inspect ${(insight.tool_trace || []).length}-Tool Trace`;
  const pre = document.createElement("pre");
  pre.textContent = JSON.stringify(insight.tool_trace || [], null, 2);
  details.append(sum, pre);

  card.append(top, summary, action, meta, details);
  ui.insightsList.prepend(card);
}

function sizeCanvas(canvas) {
  const rect = canvas.getBoundingClientRect();
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const w = Math.max(10, Math.round(rect.width));
  const h = Math.max(10, Math.round(rect.height));
  if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
  }
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  return { ctx, w, h };
}

function drawGrid(ctx, w, h, minVal, maxVal, unit = "") {
  ctx.clearRect(0, 0, w, h);
  const padL = 44;
  const padR = 12;
  const padT = 14;
  const padB = 18;
  const plotW = w - padL - padR;
  const plotH = h - padT - padB;

  ctx.strokeStyle = "rgba(148, 163, 184, 0.12)";
  ctx.lineWidth = 1;
  ctx.fillStyle = "rgba(139, 155, 176, 0.8)";
  ctx.font = "11px ui-monospace, SFMono-Regular, monospace";
  ctx.textAlign = "right";
  ctx.textBaseline = "middle";

  const rows = 4;
  for (let i = 0; i <= rows; i++) {
    const frac = i / rows;
    const y = padT + frac * plotH;
    ctx.beginPath();
    ctx.moveTo(padL, y);
    ctx.lineTo(w - padR, y);
    ctx.stroke();

    const val = maxVal - frac * (maxVal - minVal);
    ctx.fillText(`${val.toFixed(maxVal - minVal < 10 ? 1 : 0)}${unit}`, padL - 6, y);
  }

  return { padL, padR, padT, padB, plotW, plotH };
}

function plotLine(ctx, box, values, minVal, maxVal, color, lineWidth = 2, fillAlpha = 0) {
  if (values.length < 2) return;
  const span = Math.max(1e-6, maxVal - minVal);
  const stepX = box.plotW / Math.max(1, MAX_POINTS - 1);
  const startIdx = MAX_POINTS - values.length;

  ctx.beginPath();
  values.forEach((v, idx) => {
    const x = box.padL + (startIdx + idx) * stepX;
    const y = box.padT + (1 - Math.min(1, Math.max(0, (v - minVal) / span))) * box.plotH;
    if (idx === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  });
  ctx.strokeStyle = color;
  ctx.lineWidth = lineWidth;
  ctx.lineJoin = "round";
  ctx.stroke();

  if (fillAlpha > 0) {
    const lastX = box.padL + (MAX_POINTS - 1) * stepX;
    const firstX = box.padL + startIdx * stepX;
    ctx.lineTo(lastX, box.padT + box.plotH);
    ctx.lineTo(firstX, box.padT + box.plotH);
    ctx.closePath();
    const grad = ctx.createLinearGradient(0, box.padT, 0, box.padT + box.plotH);
    grad.addColorStop(0, `rgba(251, 113, 133, ${fillAlpha})`);
    grad.addColorStop(1, "rgba(251, 113, 133, 0.0)");
    ctx.fillStyle = grad;
    ctx.fill();
  }
}

function drawHrChart() {
  const { ctx, w, h } = sizeCanvas(ui.hrCanvas);
  const vals = state.samples.map((s) => s.hr);
  const minVal = vals.length ? Math.floor(Math.min(100, ...vals) / 10) * 10 : 100;
  const maxVal = vals.length ? Math.ceil(Math.max(175, ...vals) / 10) * 10 : 190;
  const box = drawGrid(ctx, w, h, minVal, maxVal);
  plotLine(ctx, box, vals, minVal, maxVal, "#fb7185", 2.2, 0.28);

  const stepX = box.plotW / Math.max(1, MAX_POINTS - 1);
  const startIdx = MAX_POINTS - state.samples.length;
  const span = Math.max(1e-6, maxVal - minVal);
  state.samples.forEach((s, idx) => {
    if (!s.hrAnomaly) return;
    const x = box.padL + (startIdx + idx) * stepX;
    const y = box.padT + (1 - Math.min(1, Math.max(0, (s.hr - minVal) / span))) * box.plotH;
    ctx.beginPath();
    ctx.arc(x, y, 4, 0, Math.PI * 2);
    ctx.fillStyle = "#f43f5e";
    ctx.fill();
    ctx.strokeStyle = "#fff1f2";
    ctx.lineWidth = 1;
    ctx.stroke();
  });
}

function drawMotionChart() {
  const { ctx, w, h } = sizeCanvas(ui.motionCanvas);
  const dyn = state.samples.map((s) => s.dynAccel);
  const jerkScaled = state.samples.map((s) => s.jerk / 15.0);
  const maxAbs = Math.max(4, ...dyn.map(Math.abs), ...jerkScaled);
  const minVal = -2;
  const maxVal = Math.ceil(maxAbs);
  const box = drawGrid(ctx, w, h, minVal, maxVal);

  plotLine(ctx, box, dyn, minVal, maxVal, "#22d3ee", 2, 0);
  plotLine(ctx, box, jerkScaled, minVal, maxVal, "#f59e0b", 1.8, 0);
}

function drawAnomalyChart() {
  const { ctx, w, h } = sizeCanvas(ui.anomalyCanvas);
  const hrZ = state.samples.map((s) => Math.max(-6, Math.min(6, s.hrZ)));
  const motZ = state.samples.map((s) => Math.max(-6, Math.min(6, s.motZ)));
  const macd = state.samples.map((s) => Math.max(-6, Math.min(6, s.macd * 2.5)));
  const minVal = -5;
  const maxVal = 6;
  const box = drawGrid(ctx, w, h, minVal, maxVal);
  const span = maxVal - minVal;

  // Threshold dashed lines at +/-2.5
  ctx.save();
  ctx.setLineDash([4, 4]);
  ctx.strokeStyle = "rgba(244, 63, 94, 0.45)";
  for (const thr of [-2.5, 2.5]) {
    const y = box.padT + (1 - (thr - minVal) / span) * box.plotH;
    ctx.beginPath();
    ctx.moveTo(box.padL, y);
    ctx.lineTo(w - box.padR, y);
    ctx.stroke();
  }
  ctx.restore();

  // MACD histogram bars
  const zeroY = box.padT + (1 - (0 - minVal) / span) * box.plotH;
  const stepX = box.plotW / Math.max(1, MAX_POINTS - 1);
  const startIdx = MAX_POINTS - macd.length;
  ctx.fillStyle = "rgba(167, 139, 250, 0.45)";
  macd.forEach((v, idx) => {
    const x = box.padL + (startIdx + idx) * stepX;
    const y = box.padT + (1 - (v - minVal) / span) * box.plotH;
    ctx.fillRect(x - 1.5, Math.min(y, zeroY), 3, Math.abs(zeroY - y));
  });

  plotLine(ctx, box, hrZ, minVal, maxVal, "#fb7185", 1.9, 0);
  plotLine(ctx, box, motZ, minVal, maxVal, "#22d3ee", 1.9, 0);
}

function drawOrientation3D() {
  const { ctx, w, h } = sizeCanvas(ui.orientationCanvas);
  ctx.clearRect(0, 0, w, h);

  const [rollDeg, pitchDeg, yawDeg] = state.lastRpy;
  const r = (rollDeg * Math.PI) / 180;
  const p = (pitchDeg * Math.PI) / 180;
  const y = (yawDeg * Math.PI) / 180;

  const cr = Math.cos(r), sr = Math.sin(r);
  const cp = Math.cos(p), sp = Math.sin(p);
  const cy = Math.cos(y), sy = Math.sin(y);

  // R = Rz(yaw) * Ry(pitch) * Rx(roll)
  const rot = ([vx, vy, vz]) => {
    const x1 = vx;
    const y1 = cr * vy - sr * vz;
    const z1 = sr * vy + cr * vz;

    const x2 = cp * x1 + sp * z1;
    const y2 = y1;
    const z2 = -sp * x1 + cp * z1;

    return [
      cy * x2 - sy * y2,
      sy * x2 + cy * y2,
      z2,
    ];
  };

  const cx = w * 0.5;
  const cyScreen = h * 0.52;
  const scale = Math.min(w, h) * 0.34;

  const proj = (pt) => {
    const [wx, wy, wz] = rot(pt);
    // Subtle isometric camera perspective
    const depth = 4.2 / (4.2 + wy * 0.55);
    return [cx + wx * scale * depth, cyScreen - (wz * 0.88 - wy * 0.28) * scale * depth];
  };

  // Reference horizon ring
  ctx.strokeStyle = "rgba(148, 163, 184, 0.14)";
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.ellipse(cx, cyScreen + 18, scale * 0.95, scale * 0.26, 0, 0, Math.PI * 2);
  ctx.stroke();

  // Oriented headset / sensor box
  const sx = 0.72, syBox = 0.48, sz = 0.38;
  const verts = [
    [-sx, -syBox, -sz], [sx, -syBox, -sz], [sx, syBox, -sz], [-sx, syBox, -sz],
    [-sx, -syBox, sz],  [sx, -syBox, sz],  [sx, syBox, sz],  [-sx, syBox, sz],
  ].map(proj);

  const edges = [
    [0, 1], [1, 2], [2, 3], [3, 0],
    [4, 5], [5, 6], [6, 7], [7, 4],
    [0, 4], [1, 5], [2, 6], [3, 7],
  ];

  // Top face highlight
  ctx.fillStyle = "rgba(34, 211, 238, 0.12)";
  ctx.beginPath();
  ctx.moveTo(verts[4][0], verts[4][1]);
  ctx.lineTo(verts[5][0], verts[5][1]);
  ctx.lineTo(verts[6][0], verts[6][1]);
  ctx.lineTo(verts[7][0], verts[7][1]);
  ctx.closePath();
  ctx.fill();

  ctx.strokeStyle = "rgba(34, 211, 238, 0.72)";
  ctx.lineWidth = 1.6;
  for (const [a, b] of edges) {
    ctx.beginPath();
    ctx.moveTo(verts[a][0], verts[a][1]);
    ctx.lineTo(verts[b][0], verts[b][1]);
    ctx.stroke();
  }

  // Body axes
  const axes = [
    { vec: [1.15, 0, 0], color: "#fb7185", label: "X" },
    { vec: [0, 1.15, 0], color: "#10b981", label: "Y" },
    { vec: [0, 0, 1.15], color: "#a78bfa", label: "Z" },
  ];
  const origin = proj([0, 0, 0]);
  ctx.font = "bold 11px ui-monospace, SFMono-Regular, monospace";
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  for (const axis of axes) {
    const tip = proj(axis.vec);
    ctx.strokeStyle = axis.color;
    ctx.lineWidth = 2.4;
    ctx.beginPath();
    ctx.moveTo(origin[0], origin[1]);
    ctx.lineTo(tip[0], tip[1]);
    ctx.stroke();
    ctx.fillStyle = axis.color;
    ctx.fillText(axis.label, tip[0] + (tip[0] - origin[0]) * 0.12, tip[1] + (tip[1] - origin[1]) * 0.12);
  }
}

function renderLoop() {
  if (dirty) {
    drawHrChart();
    drawMotionChart();
    drawAnomalyChart();
    drawOrientation3D();
    dirty = false;
  }
  rafId = requestAnimationFrame(renderLoop);
}

async function loadHealth() {
  try {
    const res = await fetch(apiUrl("/api/health"));
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    ui.enginePill.textContent = `Engine: ${data.engine_configured}`;
    ui.llmPill.textContent = `Coach: ${data.llm?.active_provider || "heuristic"}`;
  } catch (err) {
    ui.enginePill.textContent = "Engine: unreachable";
    ui.llmPill.textContent = "Coach: offline";
  }

  try {
    const res = await fetch(apiUrl("/api/scenarios"));
    if (res.ok) {
      const data = await res.json();
      if (data.scenarios) {
        scenariosMap = data.scenarios;
        ui.scenarioDesc.textContent = scenariosMap[ui.scenarioSelect.value] || "";
      }
    }
  } catch {
    // keep default descriptions
  }
}

async function testIngest(corrupted) {
  ui.ingestOutput.textContent = "Sending packet...";
  const packet = corrupted
    ? {
        timestamp_us: Date.now() * 1000,
        sequence: 10,
        accel_local: [0.0, 0.2, 9.81],
        gyro_local: [0.01, -0.02, 0.0],
        quat_wxyz: [0.0, 0.0, 0.0, 0.0],
        heart_rate_bpm: 340.0,
      }
    : {
        timestamp_us: Date.now() * 1000,
        sequence: 1,
        accel_local: [0.18, -0.12, 9.81],
        gyro_local: [0.05, 0.03, -0.01],
        quat_wxyz: [0.999, 0.02, -0.015, 0.0],
        heart_rate_bpm: 138.4,
      };

  try {
    const res = await fetch(apiUrl("/api/ingest"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ packet }),
    });
    const data = await res.json();
    ui.ingestOutput.textContent = JSON.stringify(data, null, 2);
  } catch (err) {
    ui.ingestOutput.textContent = `Error: ${err.message}`;
  }
}

ui.scenarioSelect.addEventListener("change", () => {
  ui.scenarioDesc.textContent = scenariosMap[ui.scenarioSelect.value] || "";
});
ui.startBtn.addEventListener("click", startStream);
ui.stopBtn.addEventListener("click", () => stopStream("idle", "STOPPED"));
ui.clearBtn.addEventListener("click", () => {
  stopStream("idle", "IDLE");
  clearSession();
});
ui.ingestOkBtn.addEventListener("click", () => testIngest(false));
ui.ingestBadBtn.addEventListener("click", () => testIngest(true));

window.addEventListener("resize", () => {
  dirty = true;
});
window.addEventListener("beforeunload", () => {
  if (eventSource) eventSource.close();
  if (rafId) cancelAnimationFrame(rafId);
});

loadHealth();
clearSession();
rafId = requestAnimationFrame(renderLoop);
