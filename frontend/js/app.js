const state = {
  topology: null,
  metrics: null,
  agents: [],
  iosConfigs: {},
  nodePositions: {},
  activeParticles: [],
  animFrameId: null,
  history: { traffic: [], latency: [], delivered: [], dropped: [] },
  selectedNode: null,
  ws: null,
};

const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => [...document.querySelectorAll(selector)];

function toast(message) {
  const element = $("#toast");
  element.textContent = message;
  element.classList.add("show");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => element.classList.remove("show"), 2500);
}

function escapeHtml(value) {
  const element = document.createElement("div");
  element.textContent = String(value ?? "");
  return element.innerHTML;
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
  });
  if (!response.ok) {
    const body = await response.json().catch(() => ({ detail: "Request failed" }));
    throw new Error(body.detail || "Request failed");
  }
  return response.json();
}

function setupNavigation() {
  $$("#main-nav .nav-item").forEach((button) => {
    button.addEventListener("click", () => {
      $$("#main-nav .nav-item").forEach((item) => item.classList.remove("active"));
      $$(".page").forEach((page) => page.classList.remove("active"));
      button.classList.add("active");
      const pageId = button.dataset.page;
      const page = document.getElementById(pageId);
      if (page) page.classList.add("active");
      const label = button.querySelector("span:last-child").textContent.trim();
      $("#page-title").textContent = label;
      $("#breadcrumb").textContent = `Operations / ${label}`;
      if (pageId === "topology") drawTopology();
      if (pageId === "comparison") drawComparison();
      if (pageId === "bridge") refreshIosConfigs();
    });
  });
}

function setupCanvas(canvasId) {
  const canvas = document.getElementById(canvasId);
  if (!canvas) return null;
  const context = canvas.getContext("2d");
  const ratio = window.devicePixelRatio || 1;
  const rect = canvas.getBoundingClientRect();
  if (rect.width <= 0 || rect.height <= 0) return null;
  canvas.width = rect.width * ratio;
  canvas.height = rect.height * ratio;
  context.setTransform(ratio, 0, 0, ratio, 0, 0);
  return { canvas, context, width: rect.width, height: rect.height };
}

function drawLineChart(canvasId, series, options = {}) {
  const surface = setupCanvas(canvasId);
  if (!surface) return;
  const { context: ctx, width, height } = surface;
  ctx.clearRect(0, 0, width, height);
  const padding = { left: 40, right: 12, top: 12, bottom: 24 };
  const chartWidth = width - padding.left - padding.right;
  const chartHeight = height - padding.top - padding.bottom;
  ctx.strokeStyle = "rgba(148,163,184,.10)";
  ctx.lineWidth = 1;
  ctx.font = "9px Inter, sans-serif";
  ctx.fillStyle = "#8290a6";
  for (let index = 0; index < 5; index++) {
    const y = padding.top + (chartHeight / 4) * index;
    ctx.beginPath();
    ctx.moveTo(padding.left, y);
    ctx.lineTo(width - padding.right, y);
    ctx.stroke();
  }
  const allValues = series.flatMap((item) => item.values);
  const maxValue = Math.max(options.max || 10, ...allValues);
  const minValue = options.min || 0;
  series.forEach((item) => {
    if (!item.values.length) return;
    ctx.beginPath();
    item.values.forEach((value, index) => {
      const x = padding.left + (index / Math.max(1, item.values.length - 1)) * chartWidth;
      const y = padding.top + chartHeight - ((value - minValue) / Math.max(0.001, maxValue - minValue)) * chartHeight;
      if (index === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.strokeStyle = item.color;
    ctx.lineWidth = 2;
    ctx.shadowColor = item.color;
    ctx.shadowBlur = 6;
    ctx.stroke();
    ctx.shadowBlur = 0;
  });
  ctx.textAlign = "right";
  ctx.fillText(String(Math.round(maxValue)), padding.left - 7, padding.top + 4);
  ctx.fillText(String(Math.round((maxValue + minValue) / 2)), padding.left - 7, padding.top + chartHeight / 2);
  ctx.fillText(String(minValue), padding.left - 7, height - padding.bottom);
}

function drawBarChart(canvasId, labels, series) {
  const surface = setupCanvas(canvasId);
  if (!surface) return;
  const { context: ctx, width, height } = surface;
  ctx.clearRect(0, 0, width, height);
  const padding = { left: 40, right: 14, top: 18, bottom: 30 };
  const chartWidth = width - padding.left - padding.right;
  const chartHeight = height - padding.top - padding.bottom;
  const maxValue = Math.max(10, ...series.flatMap((item) => item.values));
  ctx.strokeStyle = "rgba(148,163,184,.10)";
  for (let index = 0; index < 5; index++) {
    const y = padding.top + chartHeight * (index / 4);
    ctx.beginPath();
    ctx.moveTo(padding.left, y);
    ctx.lineTo(width - padding.right, y);
    ctx.stroke();
  }
  const groupWidth = chartWidth / labels.length;
  labels.forEach((label, labelIndex) => {
    series.forEach((item, seriesIndex) => {
      const barWidth = Math.min(28, groupWidth / (series.length + 1));
      const value = item.values[labelIndex] || 0;
      const barHeight = (value / maxValue) * chartHeight;
      const x =
        padding.left +
        groupWidth * labelIndex +
        groupWidth / 2 -
        (series.length * barWidth) / 2 +
        seriesIndex * barWidth;
      const y = padding.top + chartHeight - barHeight;
      ctx.fillStyle = item.color;
      ctx.beginPath();
      ctx.roundRect(x, y, barWidth - 4, Math.max(2, barHeight), 3);
      ctx.fill();
    });
    ctx.fillStyle = "#8290a6";
    ctx.font = "10px Inter, sans-serif";
    ctx.textAlign = "center";
    ctx.fillText(label, padding.left + groupWidth * labelIndex + groupWidth / 2, height - 9);
  });
}

function appendHistory(metrics) {
  state.history.traffic.push(metrics.throughput || 0);
  state.history.latency.push(metrics.latency || 0);
  state.history.delivered.push(metrics.pdr || 0);
  state.history.dropped.push(metrics.loss_rate || 0);
  Object.keys(state.history).forEach((key) => {
    if (state.history[key].length > 40) state.history[key].shift();
  });
  drawLineChart("traffic-chart", [{ values: state.history.traffic, color: "#35d3ff" }]);
  drawLineChart("latency-chart", [{ values: state.history.latency, color: "#9c79ff" }]);
  drawLineChart(
    "delivery-chart",
    [
      { values: state.history.delivered, color: "#42d6a4" },
      { values: state.history.dropped, color: "#ff667d" },
    ],
    { max: 100 }
  );
  drawLineChart("analytics-chart", [
    { values: state.history.delivered, color: "#42d6a4" },
    { values: state.history.latency, color: "#9c79ff" },
  ]);
}

function updateBridgeBadges(bridge) {
  if (!bridge || !bridge.channels) return;
  const ptOnline = bridge.channels.packet_tracer_probe?.online;
  const agentOnline = bridge.channels.bridge_agent?.online;
  const anyOnline = Boolean(ptOnline || agentOnline);

  const dot = $("#bridge-dot");
  const label = $("#bridge-label");
  if (anyOnline) {
    dot.classList.add("connected");
    label.textContent = ptOnline && agentOnline
      ? "PT + Agent: Live"
      : ptOnline
      ? "Packet Tracer: Live"
      : "Bridge Agent: Live";
  } else {
    dot.classList.remove("connected");
    label.textContent = `Origin: ${bridge.origin || "SimPy"}`;
  }

  const daemonPill = $("#agent-daemon-pill");
  if (daemonPill) {
    daemonPill.textContent = agentOnline
      ? `Connected (${bridge.channels.bridge_agent.heartbeats} syncs)`
      : "Standby";
    daemonPill.classList.toggle("muted-pill", !agentOnline);
  }
  const ptPill = $("#pt-probe-pill");
  if (ptPill) {
    ptPill.textContent = ptOnline
      ? `Live (${bridge.channels.packet_tracer_probe.heartbeats} heartbeats)`
      : "Standby";
    ptPill.classList.toggle("muted-pill", !ptOnline);
  }
}

function spawnMovements(movements) {
  if (!movements || !movements.length) return;
  const now = performance.now();
  movements.forEach((m, idx) => {
    state.activeParticles.push({
      from: m.from,
      to: m.to,
      kind: m.kind || "data",
      startTime: now + idx * 18,
      duration: m.kind === "ant" ? 480 : 390,
    });
  });
  if (state.activeParticles.length > 90) {
    state.activeParticles = state.activeParticles.slice(-90);
  }
  if (!state.animFrameId) {
    state.animFrameId = requestAnimationFrame(renderParticleFrame);
  }
}

function renderParticleFrame(now) {
  const layer = document.getElementById("packets-layer");
  state.activeParticles = state.activeParticles.filter(
    (p) => now - p.startTime < p.duration
  );
  if (layer && document.querySelector("#topology.active")) {
    let circles = "";
    for (const p of state.activeParticles) {
      if (now < p.startTime) continue;
      const src = state.nodePositions[p.from];
      const dst = state.nodePositions[p.to];
      if (!src || !dst) continue;
      const progress = Math.min(1, (now - p.startTime) / p.duration);
      const x = src.x + (dst.x - src.x) * progress;
      const y = src.y + (dst.y - src.y) * progress;
      const cls = p.kind === "ant" ? "ant-dot" : "packet-dot";
      const radius = p.kind === "ant" ? 4.2 : 5.2;
      circles += `<circle class="${cls}" cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="${radius}"></circle>`;
    }
    layer.innerHTML = circles;
  }
  if (state.activeParticles.length > 0) {
    state.animFrameId = requestAnimationFrame(renderParticleFrame);
  } else {
    if (layer) layer.innerHTML = "";
    state.animFrameId = null;
  }
}

function updateDashboard(data) {
  const metrics = data.metrics || data;
  const topology = data.topology || state.topology;
  state.metrics = metrics;
  if (topology) {
    const prevNodeCount = state.topology ? state.topology.nodes.length : 0;
    state.topology = topology;
    if (topology.nodes.length !== prevNodeCount) {
      fillNodeSelects(topology);
    }
  }
  if (data.agents) state.agents = data.agents;
  if (data.bridge) updateBridgeBadges(data.bridge);

  const nodes = topology ? topology.nodes : [];
  const edges = topology ? topology.edges : [];
  const activeNodes = nodes.filter((n) => n.status !== "failed").length;
  const activeLinks = edges.filter((e) => e.status !== "failed").length;

  $("#kpi-nodes").textContent = nodes.length;
  $("#kpi-node-health").textContent =
    activeNodes === nodes.length
      ? "All routers online"
      : `${nodes.length - activeNodes} router(s) offline`;
  $("#kpi-links").textContent = `${activeLinks}/${edges.length}`;
  $("#kpi-link-status").textContent =
    activeLinks === edges.length
      ? "All links operational"
      : `${edges.length - activeLinks} link(s) failed`;

  $("#kpi-packets").textContent = data.generated ?? metrics.generated ?? 0;
  $("#kpi-delivered").textContent = `${data.delivered ?? 0} delivered`;
  $("#kpi-pdr").textContent = `${Number(metrics.pdr || 0).toFixed(1)}%`;
  $("#kpi-loss").textContent = `${Number(metrics.loss_rate || 0).toFixed(1)}% packet loss`;
  $("#kpi-latency").textContent = `${Number(metrics.latency || 0).toFixed(1)} ms`;
  $("#kpi-throughput").textContent = `${metrics.throughput || 0} pkt/tick`;
  $("#kpi-loss-big").textContent = `${Number(metrics.loss_rate || 0).toFixed(1)}%`;
  $("#kpi-congestion").textContent = `${Number(metrics.congestion || 0).toFixed(1)}%`;
  $("#kpi-congestion-label").textContent =
    (metrics.congestion || 0) > 70
      ? "Critical"
      : (metrics.congestion || 0) > 40
      ? "Elevated"
      : "Nominal";

  const recPath = data.recommended_path || metrics.recommended_path || topology?.recommended_path || [];
  const pathText = recPath.length ? recPath.join(" \u2192 ") : "No viable route";
  const pathUtil = data.path_utility ?? metrics.path_utility ?? 0;
  $("#active-route-banner").textContent = pathText;
  $("#topology-route-summary").textContent = `Active AI Route: ${pathText}  |  Path Utility: ${Number(pathUtil).toFixed(2)}`;

  const simMs = data.sim_time_ms ?? 0;
  $("#dashboard-tick").textContent = `${data.tick || 0} (${simMs} ms)`;
  $("#latency-status").textContent = (metrics.latency || 0) > 45 ? "Elevated" : "Optimal";

  if (data.running !== undefined) {
    const label = data.paused ? "Paused" : data.running ? "SimPy Running" : "SimPy Ready";
    $("#simulation-status").textContent = label;
    $("#control-status").textContent = label;
    $("#system-status").textContent = label;
  }

  if (data.events) updateEvents(data.events);
  if (data.movements) spawnMovements(data.movements);
  appendHistory(metrics);
  updateAnalytics(metrics);
  updateAgents(data.agents || state.agents, metrics.decision_history);

  if (document.querySelector("#topology.active")) {
    drawTopology();
    if (state.selectedNode) renderSelectedNodeDetails(state.selectedNode);
  }
  if (document.querySelector("#comparison.active") && (data.comparison || metrics.comparison)) {
    renderComparisonData(data.comparison || metrics.comparison);
  }
}

function updateEvents(events) {
  $("#events-list").innerHTML = events
    .map((event) => {
      const date = new Date(event.time * 1000);
      const cls = event.type === "failure" ? "failure" : event.type === "bridge" ? "bridge" : "";
      return `<div class="event-row"><i class="${cls}"></i><div><b>${escapeHtml(event.message)}</b><small>${escapeHtml(event.type)} &middot; SimPy ${event.sim_time_ms ?? 0} ms &middot; ${date.toLocaleTimeString()}</small></div></div>`;
    })
    .join("");
}

function drawTopology() {
  if (!state.topology) return;
  const svg = $("#network-svg");
  if (!svg || !svg.parentElement) return;
  const rect = svg.parentElement.getBoundingClientRect();
  const width = Math.max(360, rect.width);
  const height = Math.max(320, rect.height);
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);

  const nodes = state.topology.nodes;
  const padX = 64;
  const padY = 58;
  const positions = {};

  nodes.forEach((node, index) => {
    const nxVal = typeof node.x === "number" ? node.x : 0.5;
    const nyVal = typeof node.y === "number" ? node.y : 0.5;
    positions[node.id] = {
      x: nodes.length === 1 ? width / 2 : padX + nxVal * (width - padX * 2),
      y: nodes.length === 1 ? height / 2 : padY + nyVal * (height - padY * 2),
    };
  });
  state.nodePositions = positions;

  let edgesMarkup = "";
  state.topology.edges.forEach((edge) => {
    const source = positions[edge.source];
    const target = positions[edge.target];
    if (!source || !target) return;
    const statusCls = edge.status.replace("_", "-");
    const optCls = edge.optimal ? " optimal-edge" : "";
    const midX = (source.x + target.x) / 2;
    const midY = (source.y + target.y) / 2;
    edgesMarkup += `
      <g class="edge-group" data-source="${escapeHtml(edge.source)}" data-target="${escapeHtml(edge.target)}" data-failed="${edge.failed}">
        <line class="network-edge ${statusCls}${optCls}" x1="${source.x}" y1="${source.y}" x2="${target.x}" y2="${target.y}">
          <title>${edge.source} (${edge.source_iface}) <-> ${edge.target} (${edge.target_iface}) | ${edge.bandwidth} Mbps | ${edge.latency} ms | Subnet ${edge.subnet} | Click to fail/restore link</title>
        </line>
        <text class="edge-bw-label" x="${midX}" y="${midY - 5}">${edge.bandwidth >= 1000 ? (edge.bandwidth / 1000) + "G" : edge.bandwidth + "M"} &middot; ${edge.latency}ms</text>
      </g>`;
  });

  let nodesMarkup = "";
  nodes.forEach((node) => {
    const pos = positions[node.id];
    const selected = state.selectedNode === node.id ? " selected" : "";
    const failedCls = node.status === "failed" ? " failed-node" : "";
    const endpointCls = node.is_source || node.is_destination ? " endpoint-node" : "";
    const roleBadge = node.is_source
      ? `<text class="endpoint-badge" x="${pos.x}" y="${pos.y - 27}">SOURCE</text>`
      : node.is_destination
      ? `<text class="endpoint-badge" x="${pos.x}" y="${pos.y - 27}">DEST</text>`
      : "";
    nodesMarkup += `
      <g class="router-node" data-node="${escapeHtml(node.id)}">
        ${roleBadge}
        <circle class="network-node${selected}${failedCls}${endpointCls}" cx="${pos.x}" cy="${pos.y}" r="21"></circle>
        <text class="node-label" x="${pos.x}" y="${pos.y + 3}">${escapeHtml(node.id)}</text>
        <text class="node-sub" x="${pos.x}" y="${pos.y + 34}">Q:${node.queue} ${node.status === "failed" ? "[DOWN]" : ""}</text>
      </g>`;
  });

  svg.innerHTML = `<g id="edges-layer">${edgesMarkup}</g><g id="packets-layer"></g><g id="nodes-layer">${nodesMarkup}</g>`;

  $$(".router-node").forEach((element) => {
    element.addEventListener("click", () => selectNode(element.dataset.node));
  });
  $$(".edge-group").forEach((element) => {
    element.addEventListener("click", () => {
      const src = element.dataset.source;
      const dst = element.dataset.target;
      const currentlyFailed = element.dataset.failed === "true";
      api(`/api/network/links/${encodeURIComponent(src)}/${encodeURIComponent(dst)}`, {
        method: "PATCH",
        body: JSON.stringify({ failed: !currentlyFailed }),
      })
        .then(() => {
          refreshTopology();
          toast(`Link ${src}-${dst} ${!currentlyFailed ? "disconnected" : "restored"}`);
        })
        .catch((err) => toast(err.message));
    });
  });
}

function selectNode(nodeId) {
  state.selectedNode = nodeId;
  drawTopology();
  renderSelectedNodeDetails(nodeId);
}

function renderSelectedNodeDetails(nodeId) {
  if (!state.topology) return;
  const node = state.topology.nodes.find((item) => item.id === nodeId);
  const agent = state.agents.find((item) => item.node === nodeId);
  if (!node) return;
  $("#inspector-subtitle").textContent = `${nodeId} (${node.label || nodeId})`;
  const pheromones = agent ? agent.pheromones : {};
  const qValues = agent ? agent.q_values : {};

  const isFailed = node.status === "failed";
  const toggleBtnText = isFailed ? "Restore Router Online" : "Crash Router (Simulate Failure)";
  const toggleBtnCls = isFailed ? "primary-button" : "danger-button";

  const neighborEdges = state.topology.edges.filter(
    (e) => e.source === nodeId || e.target === nodeId
  );
  const linksHtml =
    neighborEdges
      .map((e) => {
        const peer = e.source === nodeId ? e.target : e.source;
        const localIface = e.source === nodeId ? e.source_iface : e.target_iface;
        const btnCls = e.failed ? "mini-btn ok" : "mini-btn fail";
        const btnLabel = e.failed ? "Restore" : "Cut Link";
        return `<div>
          <span><b>${escapeHtml(peer)}</b> <small>(${escapeHtml(localIface)} &middot; ${e.bandwidth}M)</small></span>
          <button class="${btnCls}" data-link-src="${escapeHtml(e.source)}" data-link-dst="${escapeHtml(e.target)}" data-link-fail="${!e.failed}">${btnLabel}</button>
        </div>`;
      })
      .join("") || "<small>No connected links</small>";

  const pheromoneHtml =
    Object.entries(pheromones)
      .map(([key, value]) => `<div><span>Via ${escapeHtml(key)}</span><b>&tau; = ${value}</b></div>`)
      .join("") || "<small>No pheromone entries</small>";

  const qHtml =
    Object.entries(qValues)
      .map(([key, value]) => `<div><span>Via ${escapeHtml(key)}</span><b>Q = ${value} ms</b></div>`)
      .join("") || "<small>No Q-values</small>";

  $("#router-details").innerHTML = `
    <div class="detail-grid">
      <div><small>Router / Loopback</small><strong>${escapeHtml(node.id)} (${escapeHtml(node.loopback)})</strong></div>
      <div><small>Operational State</small><strong style="color:${isFailed ? "var(--red)" : "var(--green)"}">${node.status.toUpperCase()}</strong></div>
      <div><small>RED Buffer Queue</small><strong>${node.queue} / ${node.queue_capacity}</strong></div>
      <div><small>Hop Utility</small><strong>${agent ? agent.utility : 0}</strong></div>
    </div>
    <div class="toolbar" style="margin-bottom:10px">
      <button class="${toggleBtnCls}" id="toggle-router-fail" style="flex:1">${toggleBtnText}</button>
    </div>
    <div class="detail-block"><small>Interfaces &amp; Link Fault Injection</small><div class="mini-table">${linksHtml}</div></div>
    <div class="detail-block"><small>ACO Pheromone Table (to Destination)</small><div class="mini-table">${pheromoneHtml}</div></div>
    <div class="detail-block"><small>Q-Routing Learned Cost Table</small><div class="mini-table">${qHtml}</div></div>`;

  $("#toggle-router-fail")?.addEventListener("click", () => {
    const nextStatus = isFailed ? "active" : "failed";
    api(`/api/network/nodes/${encodeURIComponent(nodeId)}`, {
      method: "PATCH",
      body: JSON.stringify({ status: nextStatus }),
    })
      .then(() => {
        refreshTopology();
        toast(`Router ${nodeId} ${nextStatus === "failed" ? "crashed" : "restored"}`);
      })
      .catch((err) => toast(err.message));
  });

  $$("[data-link-src]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const s = btn.dataset.linkSrc;
      const t = btn.dataset.linkDst;
      const failFlag = btn.dataset.linkFail === "true";
      api(`/api/network/links/${encodeURIComponent(s)}/${encodeURIComponent(t)}`, {
        method: "PATCH",
        body: JSON.stringify({ failed: failFlag }),
      })
        .then(() => {
          refreshTopology();
          toast(`Link ${s}-${t} ${failFlag ? "cut" : "restored"}`);
        })
        .catch((err) => toast(err.message));
    });
  });
}

function updateAgents(agents, decisionHistory) {
  if (!agents) return;
  state.agents = agents;
  $("#agents-table").innerHTML = agents
    .map(
      (agent) => `
    <tr>
      <td>${escapeHtml(agent.id)}</td>
      <td><b>${escapeHtml(agent.node)}</b></td>
      <td><code>${escapeHtml(agent.loopback)}</code></td>
      <td><span class="agents-state"><i class="${agent.state === "failed" ? "failed" : ""}"></i>${escapeHtml(agent.state)}</span></td>
      <td>${escapeHtml(agent.next_hop || "-")}</td>
      <td>${agent.utility}</td>
      <td>${agent.queue}</td>
      <td>${agent.packets_processed}</td>
    </tr>`
    )
    .join("");

  const history = decisionHistory || state.metrics?.decision_history || [];
  if (history.length) {
    $("#decision-log").innerHTML = history
      .map(
        (item) => `
      <div class="decision-row">
        <div><b>Tick #${item.tick}</b><small>${escapeHtml(item.agent)}</small></div>
        <div>Active Path: <b>${escapeHtml((item.path || []).join(" \u2192 "))}</b><small>Selected Next Hop: ${escapeHtml(item.next_hop)}</small></div>
        <div><b>Utility: ${item.utility}</b><small>${escapeHtml(item.mechanism)}</small></div>
      </div>`
      )
      .join("");
  }
}

function updateAnalytics(metrics) {
  $("#analytics-latency").textContent = `${Number(metrics.latency || 0).toFixed(1)} ms`;
  $("#analytics-throughput").textContent = `${metrics.throughput || 0} pkt/tick`;
  $("#analytics-pdr").textContent = `${Number(metrics.pdr || 0).toFixed(1)}%`;
  $("#analytics-loss").textContent = `${Number(metrics.loss_rate || 0).toFixed(1)}%`;
  $("#analytics-jitter").textContent = `${Number(metrics.jitter || 0).toFixed(1)} ms`;
  $("#analytics-congestion").textContent = `${Number(metrics.congestion || 0).toFixed(1)}%`;
  $("#analytics-convergence").textContent = metrics.convergence
    ? `${metrics.convergence} ticks`
    : "Converging...";
  $("#analytics-overhead").textContent = `${metrics.control_overhead || 0}%`;
}

function renderComparisonData(comparison) {
  const smart = comparison.smart || {};
  const staticRouting = comparison.static || {};
  const labels = ["Latency (ms)", "Throughput", "PDR (%)", "Loss (%)", "Congestion (%)"];
  const smartValues = [
    smart.latency || 0,
    smart.throughput || 0,
    smart.pdr || 0,
    smart.loss || 0,
    smart.congestion || 0,
  ];
  const staticValues = [
    staticRouting.latency || 0,
    staticRouting.throughput || 0,
    staticRouting.pdr || 0,
    staticRouting.loss || 0,
    staticRouting.congestion || 0,
  ];
  drawBarChart("comparison-chart", labels, [
    { values: smartValues, color: "#35d3ff" },
    { values: staticValues, color: "#9c79ff" },
  ]);

  const lowerIsBetter = [true, false, false, true, true];
  $("#comparison-table").innerHTML = labels
    .map((label, index) => {
      const sVal = Number(smartValues[index] || 0);
      const oVal = Number(staticValues[index] || 0);
      const diff = lowerIsBetter[index] ? oVal - sVal : sVal - oVal;
      const adv =
        Math.abs(diff) < 0.05
          ? "Equal"
          : diff > 0
          ? `<span class="win-badge">AI +${diff.toFixed(2)} better</span>`
          : `OSPF +${Math.abs(diff).toFixed(2)}`;
      return `<tr>
        <td><b>${label}</b></td>
        <td>${sVal.toFixed(2)}</td>
        <td>${oVal.toFixed(2)}</td>
        <td>${adv}</td>
      </tr>`;
    })
    .join("");
}

function drawComparison() {
  api("/api/algorithms/comparison")
    .then((comparison) => renderComparisonData(comparison))
    .catch(() => toast("Unable to load comparison"));
}

function fillNodeSelects(topology) {
  const nodeIds = topology.nodes.map((node) => node.id);
  ["#source-node", "#destination-node", "#link-source", "#link-target", "#ios-router-select"].forEach(
    (selector) => {
      const select = $(selector);
      if (!select) return;
      const current = select.value;
      select.innerHTML = nodeIds.map((id) => `<option value="${id}">${id}</option>`).join("");
      if (nodeIds.includes(current)) select.value = current;
    }
  );
  if (topology.source && nodeIds.includes(topology.source)) {
    $("#source-node").value = topology.source;
  }
  if (topology.destination && nodeIds.includes(topology.destination)) {
    $("#destination-node").value = topology.destination;
  }
}

async function refreshIosConfigs() {
  try {
    const res = await api("/api/pt/ios-configs");
    state.iosConfigs = res.routers || {};
    renderIosBox();
  } catch (err) {
    $("#ios-cli-output").textContent = "Unable to load Cisco IOS configurations.";
  }
}

function renderIosBox() {
  const routerId = $("#ios-router-select")?.value;
  const mode = $("#ios-config-mode")?.value || "ai_routes";
  const block = state.iosConfigs[routerId]?.[mode];
  $("#ios-cli-output").textContent =
    block || "! Run simulation or select a router to generate Cisco IOS commands.";
}

async function loadPreset(key) {
  try {
    const res = await api(`/api/pt/preset/${key}`, { method: "POST" });
    state.topology = res.topology;
    state.selectedNode = null;
    fillNodeSelects(res.topology);
    drawTopology();
    refreshIosConfigs();
    toast(`Loaded preset topology: ${key}`);
  } catch (err) {
    toast(err.message);
  }
}

function setupBridgeControls() {
  $("#preset-wan")?.addEventListener("click", () => loadPreset("cisco_enterprise_wan"));
  $("#preset-isp")?.addEventListener("click", () => loadPreset("isp_dual_ring"));
  $("#load-cisco-wan-bridge")?.addEventListener("click", () => loadPreset("cisco_enterprise_wan"));

  $("#sync-workspace-btn")?.addEventListener("click", () =>
    api("/api/pt/sync-workspace", { method: "POST" })
      .then((res) => {
        state.topology = res.topology;
        fillNodeSelects(res.topology);
        drawTopology();
        refreshIosConfigs();
        toast(`Synced ${res.files_loaded} Cisco IOS files (${res.routers} routers, ${res.links} links)`);
      })
      .catch((err) => toast(err.message))
  );

  $("#pt-file-input")?.addEventListener("change", async (event) => {
    const fileList = [...(event.target.files || [])];
    if (!fileList.length) return;
    const chunks = [];
    for (const file of fileList) {
      chunks.push(await file.text());
    }
    $("#pt-import-text").value = chunks.join("\n!\n");
    toast(`Loaded ${fileList.length} router config file(s) into editor`);
  });

  $("#pt-fill-sample")?.addEventListener("click", () => {
    $("#pt-import-mode").value = "ios";
    $("#pt-import-text").value = [
      "hostname R1",
      "interface Loopback0",
      " ip address 192.168.1.1 255.255.255.0",
      "interface GigabitEthernet0/0",
      " ip address 10.0.12.1 255.255.255.252",
      " bandwidth 1000000",
      " no shutdown",
      "interface Serial0/0/0",
      " ip address 10.0.13.1 255.255.255.252",
      " bandwidth 154400",
      " no shutdown",
      "!",
      "hostname R2",
      "interface Loopback0",
      " ip address 192.168.2.1 255.255.255.0",
      "interface GigabitEthernet0/0",
      " ip address 10.0.12.2 255.255.255.252",
      " bandwidth 1000000",
      " no shutdown",
      "interface GigabitEthernet0/1",
      " ip address 10.0.24.1 255.255.255.252",
      " bandwidth 1000000",
      " no shutdown",
      "!",
      "hostname R3",
      "interface Loopback0",
      " ip address 192.168.3.1 255.255.255.0",
      "interface Serial0/0/0",
      " ip address 10.0.13.2 255.255.255.252",
      " bandwidth 154400",
      " no shutdown",
      "interface GigabitEthernet0/0",
      " ip address 10.0.34.1 255.255.255.252",
      " bandwidth 500000",
      " no shutdown",
      "!",
      "hostname R4",
      "interface Loopback0",
      " ip address 192.168.4.1 255.255.255.0",
      "interface GigabitEthernet0/1",
      " ip address 10.0.24.2 255.255.255.252",
      " bandwidth 1000000",
      " no shutdown",
      "interface GigabitEthernet0/0",
      " ip address 10.0.34.2 255.255.255.252",
      " bandwidth 500000",
      " no shutdown",
    ].join("\n");
    toast("Sample 4-router Cisco IOS configs populated");
  });

  $("#pt-import-submit")?.addEventListener("click", () => {
    const mode = $("#pt-import-mode").value;
    const content = $("#pt-import-text").value.trim();
    if (!content) {
      toast("Paste Cisco IOS configs or upload .cfg files first");
      return;
    }
    api("/api/pt/import", {
      method: "POST",
      body: JSON.stringify({ mode, content, origin: "packet_tracer_ui" }),
    })
      .then((res) => {
        state.topology = res.topology;
        fillNodeSelects(res.topology);
        drawTopology();
        refreshIosConfigs();
        toast(`Imported ${res.routers} routers & ${res.links} links from Cisco config`);
      })
      .catch((err) => toast(err.message));
  });

  $("#ios-router-select")?.addEventListener("change", renderIosBox);
  $("#ios-config-mode")?.addEventListener("change", renderIosBox);
  $("#refresh-ios-btn")?.addEventListener("click", () =>
    refreshIosConfigs().then(() => toast("Cisco IOS commands refreshed"))
  );

  $("#copy-ios-btn")?.addEventListener("click", () => {
    navigator.clipboard
      .writeText($("#ios-cli-output").textContent)
      .then(() => toast("Cisco IOS CLI commands copied to clipboard"));
  });

  $("#download-ios-btn")?.addEventListener("click", () => window.location.assign("/api/export/ios"));
  $("#export-ios")?.addEventListener("click", () => window.location.assign("/api/export/ios"));

  $("#copy-pt-probe-btn")?.addEventListener("click", async () => {
    const resp = await fetch("/api/pt/probe-script");
    const scriptText = await resp.text();
    await navigator.clipboard.writeText(scriptText);
    toast("Packet Tracer SBC Python script copied! Paste in PT -> Programming");
  });

  $("#download-pt-probe-btn")?.addEventListener("click", async () => {
    const resp = await fetch("/api/pt/probe-script");
    const scriptText = await resp.text();
    const blob = new Blob([scriptText], { type: "text/x-python" });
    const link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = "pt_sbc_agent.py";
    link.click();
  });
}

function setupControls() {
  const config = () => {
    const physMode = $("#fair-physics-mode")?.value || "fair_red";
    return {
      speed: Number($("#speed").value),
      traffic_intensity: Number($("#traffic").value),
      congestion_level: Number($("#congestion").value),
      packets: Number($("#packets").value),
      nodes: Number($("#node-count").value),
      scenario: $("#scenario").value,
      routing_mode: $("#routing-mode")?.value || "hybrid",
      epsilon: Number($("#epsilon-weight")?.value ?? 0.05),
      ospf_reconvergence_ticks: Number($("#ospf-delay")?.value ?? 10),
      fair_physics: physMode !== "legacy",
      use_red: physMode !== "fair_fifo",
      alpha: Number($("#alpha-weight").value),
      beta: Number($("#beta-weight").value),
      gamma: Number($("#gamma-weight").value),
    };
  };

  $("#speed").addEventListener("input", (e) => ($("#speed-output").textContent = `${Number(e.target.value).toFixed(2)}x`));
  $("#traffic").addEventListener("input", (e) => ($("#traffic-output").textContent = `${Math.round(Number(e.target.value) * 100)}%`));
  $("#congestion").addEventListener("input", (e) => ($("#congestion-output").textContent = `${Math.round(Number(e.target.value) * 100)}%`));
  $("#alpha-weight").addEventListener("input", (e) => ($("#alpha-output").textContent = Number(e.target.value).toFixed(2)));
  $("#beta-weight").addEventListener("input", (e) => ($("#beta-output").textContent = Number(e.target.value).toFixed(2)));
  $("#gamma-weight").addEventListener("input", (e) => ($("#gamma-output").textContent = Number(e.target.value).toFixed(2)));
  $("#epsilon-weight")?.addEventListener("input", (e) => ($("#epsilon-output").textContent = Number(e.target.value).toFixed(2)));

  const startFn = () =>
    api("/api/simulation/start", { method: "POST", body: JSON.stringify(config()) })
      .then(() => {
        $("#current-scenario").textContent = $("#scenario").options[$("#scenario").selectedIndex].text;
        toast("SimPy multi-agent simulation started");
      })
      .catch((error) => toast(error.message));

  $("#start-sim").addEventListener("click", startFn);
  $("#quick-start-topology")?.addEventListener("click", startFn);
  $("#pause-sim").addEventListener("click", () => api("/api/simulation/pause", { method: "POST" }).then(() => toast("Simulation paused")));
  $("#resume-sim").addEventListener("click", () => api("/api/simulation/resume", { method: "POST" }).then(() => toast("Simulation resumed")));
  $("#stop-sim").addEventListener("click", () => api("/api/simulation/stop", { method: "POST" }).then(() => toast("Simulation stopped")));
  $("#reset-sim").addEventListener("click", () =>
    api("/api/simulation/reset", { method: "POST", body: JSON.stringify(config()) }).then((result) => {
      state.topology = result.topology;
      state.history = { traffic: [], latency: [], delivered: [], dropped: [] };
      fillNodeSelects(result.topology);
      drawTopology();
      toast("Simulation reset");
    })
  );

  $("#apply-endpoints").addEventListener("click", () =>
    api("/api/network/endpoints", {
      method: "POST",
      body: JSON.stringify({
        source: $("#source-node").value,
        destination: $("#destination-node").value,
      }),
    })
      .then(() => {
        refreshTopology();
        toast("Routing endpoints updated");
      })
      .catch((error) => toast(error.message))
  );

  $("#add-node").addEventListener("click", () =>
    api("/api/network/nodes", { method: "POST", body: JSON.stringify({}) })
      .then((result) => refreshTopology().then(() => toast(`Router ${result.node} added`)))
      .catch((error) => toast(error.message))
  );

  $("#add-link").addEventListener("click", () => $("#link-modal").classList.add("open"));
  $(".modal-close").addEventListener("click", () => $("#link-modal").classList.remove("open"));
  $("#link-modal").addEventListener("click", (event) => {
    if (event.target.id === "link-modal") event.target.classList.remove("open");
  });

  $("#create-link-submit").addEventListener("click", () =>
    api("/api/network/links", {
      method: "POST",
      body: JSON.stringify({
        source: $("#link-source").value,
        target: $("#link-target").value,
        bandwidth: Number($("#link-bandwidth").value),
        latency: Number($("#link-latency").value),
        loss: Number($("#link-loss").value),
      }),
    })
      .then(() => {
        $("#link-modal").classList.remove("open");
        refreshTopology();
        toast("Network link created");
      })
      .catch((error) => toast(error.message))
  );

  $("#refresh-agents").addEventListener("click", refreshAgents);
  $("#export-csv").addEventListener("click", () => window.location.assign("/api/export/csv"));
  $("#export-json").addEventListener("click", () => window.location.assign("/api/export/json"));
  $("#save-experiment").addEventListener("click", () =>
    api("/api/experiments", { method: "POST", body: JSON.stringify(config()) })
      .then((result) => {
        refreshExperiments();
        toast(`Experiment #${result.id} saved to SQLite`);
      })
      .catch((error) => toast(error.message))
  );

  $("#theme-button").addEventListener("click", () => {
    document.body.classList.toggle("light");
    toast(document.body.classList.contains("light") ? "Light appearance enabled" : "Dark appearance enabled");
  });
}

async function refreshTopology() {
  const topology = await api("/api/network/topology");
  state.topology = topology;
  fillNodeSelects(topology);
  drawTopology();
  if (state.selectedNode) renderSelectedNodeDetails(state.selectedNode);
  return topology;
}

async function refreshAgents() {
  const agents = await api("/api/agents");
  state.agents = agents;
  updateAgents(agents);
  toast("Agent tables refreshed");
}

async function refreshExperiments() {
  const experiments = await api("/api/experiments");
  $("#experiments-table").innerHTML = experiments
    .map(
      (experiment) => `
    <tr>
      <td>${experiment.id}</td>
      <td>${escapeHtml(experiment.name)}</td>
      <td>${escapeHtml(experiment.scenario)}</td>
      <td>${escapeHtml(experiment.created_at || "-")}</td>
      <td>${experiment.metrics?.pdr?.toFixed?.(1) ?? "-"}%</td>
      <td>${experiment.metrics?.latency?.toFixed?.(1) ?? "-"} ms</td>
      <td><button class="secondary-button" data-experiment="${experiment.id}">Inspect</button></td>
    </tr>`
    )
    .join("");
  $$("[data-experiment]").forEach((button) => {
    button.addEventListener("click", () =>
      api(`/api/experiments/${button.dataset.experiment}`).then((experiment) => {
        if (experiment.metrics) updateAnalytics(experiment.metrics);
        toast(`Loaded experiment #${experiment.id}`);
      })
    );
  });
}

function connectWebSocket() {
  const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
  state.ws = new WebSocket(`${protocol}//${window.location.host}/ws/simulation`);
  state.ws.onmessage = (event) => {
    const payload = JSON.parse(event.data);
    if (payload.topology) state.topology = payload.topology;
    if (payload.agents) state.agents = payload.agents;
    if (payload.type === "simulation_update") {
      updateDashboard(payload);
    } else {
      updateDashboard({
        metrics: payload.metrics,
        topology: payload.topology,
        agents: payload.agents,
        bridge: payload.bridge,
        events: payload.events,
      });
    }
  };
  state.ws.onclose = () => setTimeout(connectWebSocket, 2500);
}

async function initialize() {
  setupNavigation();
  setupControls();
  setupBridgeControls();
  await refreshTopology();
  await refreshAgents();
  await refreshExperiments();
  await refreshIosConfigs();
  const status = await api("/api/simulation/status");
  $("#current-scenario").textContent = status.scenario
    .replaceAll("_", " ")
    .replace(/\b\w/g, (letter) => letter.toUpperCase());
  updateDashboard({
    metrics: status.metrics,
    topology: state.topology,
    agents: state.agents,
    bridge: status.bridge,
    running: status.running,
    paused: status.paused,
    sim_time_ms: status.sim_time_ms,
  });
  connectWebSocket();
  drawTopology();
  drawComparison();
  window.addEventListener("resize", () => {
    drawTopology();
    if (state.metrics) appendHistory(state.metrics);
  });
}

initialize();
