const state = {
  topology: null,
  metrics: null,
  agents: [],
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
  toast.timer = setTimeout(() => element.classList.remove("show"), 2200);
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
      const page = document.getElementById(button.dataset.page);
      page.classList.add("active");
      $("#page-title").textContent = button.textContent.trim();
      $("#breadcrumb").textContent = `Operations / ${button.textContent.trim()}`;
      if (button.dataset.page === "topology") drawTopology();
      if (button.dataset.page === "comparison") drawComparison();
    });
  });
}

function setupCanvas(canvasId) {
  const canvas = document.getElementById(canvasId);
  const context = canvas.getContext("2d");
  const ratio = window.devicePixelRatio || 1;
  const rect = canvas.getBoundingClientRect();
  canvas.width = rect.width * ratio;
  canvas.height = rect.height * ratio;
  context.setTransform(ratio, 0, 0, ratio, 0, 0);
  return { canvas, context, width: rect.width, height: rect.height };
}

function drawLineChart(canvasId, series, options = {}) {
  const { context: ctx, width, height } = setupCanvas(canvasId);
  ctx.clearRect(0, 0, width, height);
  const padding = { left: 38, right: 10, top: 12, bottom: 24 };
  const chartWidth = width - padding.left - padding.right;
  const chartHeight = height - padding.top - padding.bottom;
  ctx.strokeStyle = "rgba(148,163,184,.10)";
  ctx.lineWidth = 1;
  ctx.font = "8px Inter";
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
      const y = padding.top + chartHeight - ((value - minValue) / (maxValue - minValue)) * chartHeight;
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
  ctx.fillText(String(Math.round(maxValue)), padding.left - 7, padding.top + 3);
  ctx.fillText(String(Math.round((maxValue + minValue) / 2)), padding.left - 7, padding.top + chartHeight / 2);
  ctx.fillText(String(minValue), padding.left - 7, height - padding.bottom);
}

function drawBarChart(canvasId, labels, series) {
  const { context: ctx, width, height } = setupCanvas(canvasId);
  ctx.clearRect(0, 0, width, height);
  const padding = { left: 38, right: 12, top: 18, bottom: 30 };
  const chartWidth = width - padding.left - padding.right;
  const chartHeight = height - padding.top - padding.bottom;
  const maxValue = Math.max(10, ...series.flatMap((item) => item.values));
  ctx.strokeStyle = "rgba(148,163,184,.10)";
  for (let index = 0; index < 5; index++) {
    const y = padding.top + chartHeight * (index / 4);
    ctx.beginPath(); ctx.moveTo(padding.left, y); ctx.lineTo(width - padding.right, y); ctx.stroke();
  }
  const groupWidth = chartWidth / labels.length;
  labels.forEach((label, labelIndex) => {
    series.forEach((item, seriesIndex) => {
      const barWidth = Math.min(24, groupWidth / (series.length + 1));
      const value = item.values[labelIndex] || 0;
      const barHeight = value / maxValue * chartHeight;
      const x = padding.left + groupWidth * labelIndex + groupWidth / 2 - (series.length * barWidth) / 2 + seriesIndex * barWidth;
      const y = padding.top + chartHeight - barHeight;
      ctx.fillStyle = item.color;
      ctx.beginPath();
      ctx.roundRect(x, y, barWidth - 3, barHeight, 3);
      ctx.fill();
    });
    ctx.fillStyle = "#8290a6";
    ctx.font = "8px Inter";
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
    if (state.history[key].length > 36) state.history[key].shift();
  });
  drawLineChart("traffic-chart", [{ values: state.history.traffic, color: "#35d3ff" }]);
  drawLineChart("latency-chart", [{ values: state.history.latency, color: "#9c79ff" }]);
  drawLineChart("delivery-chart", [
    { values: state.history.delivered, color: "#42d6a4" },
    { values: state.history.dropped, color: "#ff667d" },
  ]);
  drawLineChart("analytics-chart", [
    { values: state.history.delivered, color: "#42d6a4" },
    { values: state.history.latency, color: "#9c79ff" },
  ]);
}

function updateDashboard(data) {
  const metrics = data.metrics || data;
  const topology = data.topology || state.topology;
  state.metrics = metrics;
  if (topology) state.topology = topology;
  if (data.agents) state.agents = data.agents;
  const nodes = topology ? topology.nodes.length : 0;
  const edges = topology ? topology.edges.length : 0;
  $("#kpi-nodes").textContent = nodes;
  $("#kpi-links").textContent = edges;
  $("#kpi-packets").textContent = data.generated ?? metrics.generated ?? 0;
  $("#kpi-delivered").textContent = `${data.delivered ?? 0} delivered`;
  $("#kpi-pdr").textContent = `${metrics.pdr?.toFixed ? metrics.pdr.toFixed(1) : (metrics.pdr || 0)}%`;
  $("#kpi-loss").textContent = `${(metrics.loss_rate || 0).toFixed ? (metrics.loss_rate).toFixed(1) : metrics.loss_rate}% packet loss`;
  $("#kpi-latency").textContent = `${(metrics.latency || 0).toFixed ? (metrics.latency).toFixed(1) : metrics.latency} ms`;
  $("#kpi-throughput").textContent = `${metrics.throughput || 0} pkt/s`;
  $("#kpi-loss-big").textContent = `${(metrics.loss_rate || 0).toFixed ? (metrics.loss_rate).toFixed(1) : metrics.loss_rate}%`;
  $("#kpi-congestion").textContent = `${(metrics.congestion || 0).toFixed ? (metrics.congestion).toFixed(1) : metrics.congestion}%`;
  $("#kpi-congestion-label").textContent = (metrics.congestion || 0) > 70 ? "Critical" : (metrics.congestion || 0) > 40 ? "Elevated" : "Nominal";
  $("#active-agents").textContent = nodes;
  $("#dashboard-tick").textContent = data.tick || 0;
  $("#latency-status").textContent = (metrics.latency || 0) > 250 ? "Elevated" : "Stable";
  if (data.running !== undefined) {
    $("#simulation-status").textContent = data.paused ? "Paused" : data.running ? "Running" : "Ready";
    $("#control-status").textContent = data.paused ? "Paused" : data.running ? "Running" : "Ready";
    $("#system-status").textContent = data.paused ? "Paused" : data.running ? "Running" : "Idle";
  }
  if (data.events) updateEvents(data.events);
  appendHistory(metrics);
  updateAnalytics(metrics);
  updateAgents(data.agents || state.agents);
  if (document.querySelector("#topology.active")) drawTopology();
}

function updateEvents(events) {
  $("#events-list").innerHTML = events.map((event) => {
    const date = new Date(event.time * 1000);
    return `<div class="event-row"><i></i><div><b>${escapeHtml(event.message)}</b><small>${event.type} · ${date.toLocaleTimeString()}</small></div></div>`;
  }).join("");
}

function escapeHtml(value) {
  const element = document.createElement("div");
  element.textContent = String(value);
  return element.innerHTML;
}

function drawTopology() {
  if (!state.topology) return;
  const svg = $("#network-svg");
  const rect = svg.parentElement.getBoundingClientRect();
  const width = rect.width;
  const height = rect.height;
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
  const nodes = state.topology.nodes;
  const positions = {};
  const centerX = width / 2;
  const centerY = height / 2;
  const radius = Math.min(width, height) * 0.36;
  nodes.forEach((node, index) => {
    const angle = (Math.PI * 2 * index) / nodes.length - Math.PI / 2;
    positions[node.id] = {
      x: nodes.length === 1 ? centerX : centerX + Math.cos(angle) * radius,
      y: nodes.length === 1 ? centerY : centerY + Math.sin(angle) * radius,
    };
  });
  let markup = "";
  state.topology.edges.forEach((edge) => {
    const source = positions[edge.source];
    const target = positions[edge.target];
    if (!source || !target) return;
    markup += `<line class="network-edge ${edge.status.replace("_", "-")}" data-edge="${edge.source}-${edge.target}" x1="${source.x}" y1="${source.y}" x2="${target.x}" y2="${target.y}">
      <title>${edge.source}-${edge.target}: ${edge.latency} ms, ${Math.round(edge.load * 100)}% load</title>
    </line>`;
  });
  nodes.forEach((node) => {
    const position = positions[node.id];
    const selected = state.selectedNode === node.id ? " selected" : "";
    markup += `<g class="router-node" data-node="${node.id}">
      <circle class="network-node${selected}" cx="${position.x}" cy="${position.y}" r="20"></circle>
      <text class="node-label" x="${position.x}" y="${position.y + 3}">${escapeHtml(node.id)}</text>
    </g>`;
  });
  svg.innerHTML = markup;
  $$(".router-node").forEach((element) => {
    element.addEventListener("click", () => selectNode(element.dataset.node));
  });
}

function selectNode(nodeId) {
  state.selectedNode = nodeId;
  drawTopology();
  const node = state.topology.nodes.find((item) => item.id === nodeId);
  const agent = state.agents.find((item) => item.node === nodeId);
  if (!node) return;
  $("#inspector-subtitle").textContent = `${nodeId} Router Details`;
  const pheromones = agent ? agent.pheromones : {};
  const qValues = agent ? agent.q_values : {};
  const pheromoneHtml = Object.entries(pheromones).map(([key, value]) => `<div><span>${escapeHtml(key)}</span><b>${value}</b></div>`).join("") || "<small>No routing values yet</small>";
  const qHtml = Object.entries(qValues).map(([key, value]) => `<div><span>${escapeHtml(key)}</span><b>${value}</b></div>`).join("") || "<small>No Q values yet</small>";
  $("#router-details").innerHTML = `
    <div class="detail-grid">
      <div><small>Router ID</small><strong>${node.id}</strong></div>
      <div><small>Status</small><strong>${node.status}</strong></div>
      <div><small>Queue Occupancy</small><strong>${node.queue}/${node.queue_capacity}</strong></div>
      <div><small>Processing Load</small><strong>${Math.round(node.processing_load * 100)}%</strong></div>
      <div><small>Packets Forwarded</small><strong>${node.packets_forwarded}</strong></div>
      <div><small>Neighbors</small><strong>${node.neighbors.length}</strong></div>
    </div>
    <div class="detail-block"><small>Neighbor Nodes</small><div class="mini-table">${node.neighbors.map((neighbor) => `<div><span>${neighbor}</span><b>Connected</b></div>`).join("")}</div></div>
    <div class="detail-block"><small>Pheromone Table</small><div class="mini-table">${pheromoneHtml}</div></div>
    <div class="detail-block"><small>Q-Routing Values</small><div class="mini-table">${qHtml}</div></div>`;
}

function updateAgents(agents) {
  if (!agents) return;
  state.agents = agents;
  $("#agents-table").innerHTML = agents.map((agent) => `
    <tr>
      <td>${escapeHtml(agent.id)}</td><td>${escapeHtml(agent.node)}</td>
      <td><span class="agents-state"><i></i>${escapeHtml(agent.state)}</span></td>
      <td>${agent.next_hop || "-"}</td><td>${agent.utility}</td><td>${agent.queue}</td>
      <td>${agent.packets_processed}</td><td>${Object.keys(agent.pheromones).length}</td>
    </tr>`).join("");
  if (agents.length) {
    $("#decision-log").innerHTML = agents.slice(0, 12).map((agent, index) => `
      <div class="decision-row"><div><b>${escapeHtml(agent.id)}</b><small>Utility ${agent.utility}</small></div>
      <div>Selected <b>${agent.next_hop || "no viable hop"}</b><small>Queue occupancy ${agent.queue}; learned cost ${agent.q_values[agent.next_hop] ?? "-"}</small></div>
      <div><small>${index % 2 ? "ACO + Q-routing" : "Utility-based"}</small></div></div>`).join("");
  }
}

function updateAnalytics(metrics) {
  $("#analytics-latency").textContent = `${(metrics.latency || 0).toFixed(1)} ms`;
  $("#analytics-throughput").textContent = `${metrics.throughput || 0} pkt/s`;
  $("#analytics-pdr").textContent = `${(metrics.pdr || 0).toFixed(1)}%`;
  $("#analytics-loss").textContent = `${(metrics.loss_rate || 0).toFixed(1)}%`;
  $("#analytics-jitter").textContent = `${(metrics.jitter || 0).toFixed(1)} ms`;
  $("#analytics-congestion").textContent = `${(metrics.congestion || 0).toFixed(1)}%`;
  $("#analytics-convergence").textContent = metrics.convergence ? `${metrics.convergence} ticks` : "Pending";
  $("#analytics-overhead").textContent = `${metrics.control_overhead || 0}%`;
}

function drawComparison() {
  fetch("/api/algorithms/comparison")
    .then((response) => response.json())
    .then((comparison) => {
      const smart = comparison.smart || {};
      const staticRouting = comparison.static || {};
      const labels = ["Latency", "Throughput", "PDR", "Loss", "Congestion"];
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
      $("#comparison-table").innerHTML = labels.map((label, index) => `
        <tr><td>${label}</td><td>${smartValues[index].toFixed ? smartValues[index].toFixed(2) : smartValues[index]}</td><td>${staticValues[index].toFixed ? staticValues[index].toFixed(2) : staticValues[index]}</td></tr>`).join("");
    })
    .catch(() => toast("Unable to load comparison"));
}

function fillNodeSelects(topology) {
  const nodeIds = topology.nodes.map((node) => node.id);
  ["#source-node", "#destination-node", "#link-source", "#link-target"].forEach((selector) => {
    const select = $(selector);
    const current = select.value;
    select.innerHTML = nodeIds.map((id) => `<option value="${id}">${id}</option>`).join("");
    if (nodeIds.includes(current)) select.value = current;
  });
  if ($("#source-node").options.length && !$("#destination-node").options.length === false) {
    $("#destination-node").value = nodeIds[nodeIds.length - 1] || nodeIds[0];
  }
}

function setupControls() {
  const config = () => ({
    speed: Number($("#speed").value),
    traffic_intensity: Number($("#traffic").value),
    congestion_level: Number($("#congestion").value),
    packets: Number($("#packets").value),
    nodes: Number($("#node-count").value),
    scenario: $("#scenario").value,
  });
  $("#speed").addEventListener("input", (event) => $("#speed-output").textContent = `${Number(event.target.value).toFixed(2)}x`);
  $("#traffic").addEventListener("input", (event) => $("#traffic-output").textContent = `${Math.round(Number(event.target.value) * 100)}%`);
  $("#congestion").addEventListener("input", (event) => $("#congestion-output").textContent = `${Math.round(Number(event.target.value) * 100)}%`);
  $("#start-sim").addEventListener("click", () => api("/api/simulation/start", { method: "POST", body: JSON.stringify(config()) }).then(() => toast("Simulation started")).catch((error) => toast(error.message)));
  $("#pause-sim").addEventListener("click", () => api("/api/simulation/pause", { method: "POST" }).then(() => toast("Simulation paused")));
  $("#resume-sim").addEventListener("click", () => api("/api/simulation/resume", { method: "POST" }).then(() => toast("Simulation resumed")));
  $("#stop-sim").addEventListener("click", () => api("/api/simulation/stop", { method: "POST" }).then(() => toast("Simulation stopped")));
  $("#reset-sim").addEventListener("click", () => api("/api/simulation/reset", { method: "POST", body: JSON.stringify(config()) }).then((result) => {
    state.topology = result.topology;
    drawTopology();
    toast("Simulation reset");
  }));
  $("#apply-endpoints").addEventListener("click", () => api("/api/network/endpoints", {
    method: "POST",
    body: JSON.stringify({ source: $("#source-node").value, destination: $("#destination-node").value }),
  }).then(() => toast("Routing endpoints updated")).catch((error) => toast(error.message)));
  $("#add-node").addEventListener("click", () => api("/api/network/nodes", {
    method: "POST",
    body: JSON.stringify({}),
  }).then((result) => refreshTopology().then(() => toast(`Router ${result.node} added`))).catch((error) => toast(error.message)));
  $("#add-link").addEventListener("click", () => {
    $("#link-modal").classList.add("open");
  });
  $(".modal-close").addEventListener("click", () => $("#link-modal").classList.remove("open"));
  $("#link-modal").addEventListener("click", (event) => {
    if (event.target.id === "link-modal") event.target.classList.remove("open");
  });
  $("#create-link-submit").addEventListener("click", () => api("/api/network/links", {
    method: "POST",
    body: JSON.stringify({
      source: $("#link-source").value,
      target: $("#link-target").value,
      bandwidth: Number($("#link-bandwidth").value),
      latency: Number($("#link-latency").value),
      loss: Number($("#link-loss").value),
    }),
  }).then(() => {
    $("#link-modal").classList.remove("open");
    refreshTopology();
    toast("Network link created");
  }).catch((error) => toast(error.message)));
  $("#refresh-agents").addEventListener("click", refreshAgents);
  $("#export-csv").addEventListener("click", () => window.location.assign("/api/export/csv"));
  $("#export-json").addEventListener("click", () => window.location.assign("/api/export/json"));
  $("#save-experiment").addEventListener("click", () => api("/api/experiments", {
    method: "POST",
    body: JSON.stringify(config()),
  }).then((result) => {
    refreshExperiments();
    toast(`Experiment ${result.id} saved`);
  }).catch((error) => toast(error.message)));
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
  return topology;
}

async function refreshAgents() {
  const agents = await api("/api/agents");
  state.agents = agents;
  updateAgents(agents);
  toast("Agent data refreshed");
}

async function refreshExperiments() {
  const experiments = await api("/api/experiments");
  $("#experiments-table").innerHTML = experiments.map((experiment) => `
    <tr><td>${experiment.id}</td><td>${escapeHtml(experiment.name)}</td><td>${escapeHtml(experiment.scenario)}</td>
    <td>${escapeHtml(experiment.created_at || "-")}</td><td>${experiment.metrics?.pdr?.toFixed?.(1) ?? "-"}%</td>
    <td>${experiment.metrics?.latency?.toFixed?.(1) ?? "-"} ms</td>
    <td><button class="secondary-button" data-experiment="${experiment.id}">View</button></td></tr>`).join("");
  $$("[data-experiment]").forEach((button) => {
    button.addEventListener("click", () => api(`/api/experiments/${button.dataset.experiment}`).then((experiment) => {
      if (experiment.metrics) updateAnalytics(experiment.metrics);
      toast(`Loaded experiment ${experiment.id}`);
    }));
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
      updateDashboard({ metrics: payload.metrics, topology: payload.topology, agents: payload.agents });
    }
  };
  state.ws.onclose = () => setTimeout(connectWebSocket, 2500);
}

async function initialize() {
  setupNavigation();
  setupControls();
  await refreshTopology();
  await refreshAgents();
  await refreshExperiments();
  const status = await api("/api/simulation/status");
  $("#current-scenario").textContent = status.scenario.replaceAll("_", " ").replace(/\b\w/g, (letter) => letter.toUpperCase());
  $("#simulation-status").textContent = status.paused ? "Paused" : status.running ? "Running" : "Ready";
  updateDashboard({ metrics: status.metrics, topology: state.topology, agents: state.agents, running: status.running, paused: status.paused });
  connectWebSocket();
  drawTopology();
  drawComparison();
  window.addEventListener("resize", () => {
    drawTopology();
    if (state.metrics) appendHistory(state.metrics);
  });
}

initialize();
