from __future__ import annotations

import asyncio
import csv
import io
import json
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend.database import create_session, get_experiments, initialize, save_result
from backend.pt_bridge import (
    CONFIGS_DIR,
    GENERATED_IOS_DIR,
    PRESET_TOPOLOGIES,
    generate_pt_sbc_python_script,
    parse_cdp_output,
    parse_cisco_ios_configs,
)
from backend.simulation import NetworkRoutingSimulator


ROOT = Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend"

simulator = NetworkRoutingSimulator()
connected_clients: set[WebSocket] = set()


async def broadcast(payload: dict[str, Any]) -> None:
    dead: list[WebSocket] = []
    for websocket in connected_clients:
        try:
            await websocket.send_json(payload)
        except Exception:
            dead.append(websocket)
    for websocket in dead:
        connected_clients.discard(websocket)


async def broadcast_state_refresh() -> None:
    await broadcast(
        {
            "type": "topology_refresh",
            "topology": simulator.topology(),
            "agents": simulator.agents(),
            "metrics": simulator.metrics(),
            "bridge": simulator.bridge_status(),
            "events": list(simulator.events)[:18],
        }
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    initialize()
    simulator.set_callback(broadcast)
    task = asyncio.create_task(simulator.run_loop())
    yield
    task.cancel()


app = FastAPI(
    title="Network Routing Agent",
    description="SimPy Adaptive Multi-Agent Swarm Routing & Cisco Packet Tracer Bridge Platform",
    version="2.0.0",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class SimulationConfig(BaseModel):
    speed: float = Field(default=1.0, ge=0.25, le=5.0)
    traffic_intensity: float = Field(default=0.6, ge=0.0, le=1.0)
    congestion_level: float = Field(default=0.35, ge=0.0, le=1.0)
    packets: int = Field(default=500, ge=1, le=10000)
    nodes: int | None = Field(default=None, ge=2, le=40)
    scenario: str = "normal"
    routing_mode: str = Field(default="hybrid", pattern="^(hybrid|aco|qrouting)$")
    fair_physics: bool = True
    use_red: bool = True
    epsilon: float = Field(default=0.05, ge=0.0, le=1.0)
    seed: int | None = None
    ospf_reconvergence_ticks: int = Field(default=10, ge=0, le=50)
    enable_backtracking: bool = True
    multi_pair_ants: bool = True
    alpha: float = Field(default=1.2, ge=0.0, le=5.0)
    beta: float = Field(default=1.0, ge=0.0, le=5.0)
    gamma: float = Field(default=1.6, ge=0.0, le=5.0)


class NodeCreate(BaseModel):
    node_id: str | None = None


class NodeStatusUpdate(BaseModel):
    status: str = Field(pattern="^(active|failed)$")


class LinkCreate(BaseModel):
    source: str
    target: str
    bandwidth: int = Field(default=500, ge=1)
    latency: float = Field(default=10.0, ge=0.1)
    loss: float = Field(default=0.02, ge=0.0, le=1.0)


class LinkUpdate(BaseModel):
    bandwidth: int | None = None
    latency: float | None = None
    loss: float | None = None
    failed: bool | None = None
    load: float | None = None


class EndpointsCreate(BaseModel):
    source: str
    destination: str


class TopologyImportPayload(BaseModel):
    mode: str = Field(default="ios", pattern="^(ios|cdp|json)$")
    content: str | None = None
    files: list[dict[str, str]] | None = None
    origin: str = "packet_tracer"


@app.get("/", response_class=HTMLResponse)
async def index() -> HTMLResponse:
    html = (FRONTEND / "index.html").read_text(encoding="utf-8")
    return HTMLResponse(html)


@app.post("/api/simulation/start")
async def start(config: SimulationConfig | None = None) -> dict[str, Any]:
    if config:
        simulator.configure(config.model_dump(exclude_none=True))
    simulator.start()
    await broadcast_state_refresh()
    return {"status": "running", "metrics": simulator.metrics()}


@app.post("/api/simulation/pause")
async def pause() -> dict[str, str]:
    simulator.pause()
    return {"status": "paused"}


@app.post("/api/simulation/resume")
async def resume() -> dict[str, str]:
    simulator.resume()
    return {"status": "running"}


@app.post("/api/simulation/stop")
async def stop() -> dict[str, str]:
    simulator.stop()
    return {"status": "stopped"}


@app.post("/api/simulation/reset")
async def reset(config: SimulationConfig | None = None) -> dict[str, Any]:
    if config:
        simulator.configure(config.model_dump(exclude_none=True))
    simulator.reset()
    await broadcast_state_refresh()
    return {"status": "reset", "topology": simulator.topology(), "metrics": simulator.metrics()}


@app.get("/api/simulation/status")
async def status() -> dict[str, Any]:
    return {
        "running": simulator.running,
        "paused": simulator.paused,
        "scenario": simulator.scenario,
        "speed": simulator.speed,
        "tick": simulator.tick,
        "sim_time_ms": round(simulator.sim_env.now, 1),
        "alpha": simulator.alpha,
        "beta": simulator.beta,
        "gamma": simulator.gamma,
        "bridge": simulator.bridge_status(),
        "metrics": simulator.metrics(),
    }


@app.get("/api/network/topology")
async def topology() -> dict[str, Any]:
    return simulator.topology()


@app.post("/api/network/nodes")
async def create_node(payload: NodeCreate) -> dict[str, Any]:
    if payload.node_id:
        node_id = payload.node_id.strip()
        if not node_id:
            raise HTTPException(400, "Node ID cannot be empty")
        if node_id in simulator.graph:
            raise HTTPException(409, "Node already exists")
        simulator.add_node(node_id)
        await broadcast_state_refresh()
        return {"status": "created", "node": node_id}
    node_id = simulator.add_node()
    await broadcast_state_refresh()
    return {"status": "created", "node": node_id}


@app.patch("/api/network/nodes/{node_id}")
async def update_node_status(node_id: str, payload: NodeStatusUpdate) -> dict[str, Any]:
    if not simulator.set_node_status(node_id, payload.status):
        raise HTTPException(404, "Router node not found")
    await broadcast_state_refresh()
    return {"status": "updated", "node": node_id, "node_status": payload.status}


@app.delete("/api/network/nodes/{node_id}")
async def delete_node(node_id: str) -> dict[str, Any]:
    if not simulator.remove_node(node_id):
        raise HTTPException(404, "Node not found")
    await broadcast_state_refresh()
    return {"status": "deleted", "node": node_id}


@app.post("/api/network/links")
async def create_link(payload: LinkCreate) -> dict[str, Any]:
    if not simulator.add_link(
        payload.source,
        payload.target,
        payload.bandwidth,
        payload.latency,
        payload.loss,
    ):
        raise HTTPException(400, "Invalid source or target node")
    await broadcast_state_refresh()
    return {"status": "created"}


@app.patch("/api/network/links/{source}/{target}")
async def update_link(source: str, target: str, payload: LinkUpdate) -> dict[str, Any]:
    updates = {key: value for key, value in payload.model_dump().items() if value is not None}
    if not simulator.update_link(source, target, updates):
        raise HTTPException(404, "Link not found")
    await broadcast_state_refresh()
    return {"status": "updated"}


@app.post("/api/network/endpoints")
async def set_endpoints(payload: EndpointsCreate) -> dict[str, Any]:
    if payload.source not in simulator.graph or payload.destination not in simulator.graph:
        raise HTTPException(404, "Source or destination node not found")
    simulator.source = payload.source
    simulator.destination = payload.destination
    simulator.add_event("routing", f"Route endpoints set: {payload.source} -> {payload.destination}")
    await broadcast_state_refresh()
    return {"status": "updated", "source": payload.source, "destination": payload.destination}


@app.get("/api/agents")
async def agents() -> list[dict[str, Any]]:
    return simulator.agents()


@app.get("/api/metrics")
async def metrics() -> dict[str, Any]:
    return simulator.metrics()


@app.get("/api/analytics")
async def analytics() -> dict[str, Any]:
    return simulator.metrics()


@app.get("/api/algorithms/comparison")
async def comparison() -> dict[str, Any]:
    return simulator.metrics()["comparison"]


# ------------------------------------------------------------------
# Cisco Packet Tracer & External Bridge Agent Integration Endpoints
# ------------------------------------------------------------------
@app.get("/api/pt/status")
async def pt_status() -> dict[str, Any]:
    presets = [
        {"key": k, "name": v["name"], "description": v["description"]}
        for k, v in PRESET_TOPOLOGIES.items()
    ]
    presets.append(
        {
            "key": "default_mesh",
            "name": "Adaptive 12-Router Mesh",
            "description": "Default randomized 12-router mesh topology.",
        }
    )
    cfg_files = sorted(p.name for p in CONFIGS_DIR.glob("*.cfg")) if CONFIGS_DIR.exists() else []
    return {
        "bridge": simulator.bridge_status(),
        "presets": presets,
        "workspace_configs_dir": str(CONFIGS_DIR),
        "generated_ios_dir": str(GENERATED_IOS_DIR),
        "workspace_files": cfg_files,
        "recommended_path": simulator.recommended_path(),
    }


@app.post("/api/pt/preset/{preset_key}")
async def load_pt_preset(preset_key: str) -> dict[str, Any]:
    try:
        topo = simulator.load_preset_topology(preset_key)
    except ValueError as err:
        raise HTTPException(404, str(err))
    await broadcast_state_refresh()
    return {"status": "loaded", "topology": topo}


@app.post("/api/pt/import")
async def import_pt_topology(payload: TopologyImportPayload) -> dict[str, Any]:
    if payload.mode == "ios":
        source_input: str | list[dict[str, str]] = (
            payload.files if payload.files else (payload.content or "")
        )
        parsed = parse_cisco_ios_configs(source_input)
    elif payload.mode == "cdp":
        parsed = parse_cdp_output(payload.content or "")
    else:
        try:
            parsed = json.loads(payload.content or "{}")
        except json.JSONDecodeError as err:
            raise HTTPException(400, f"Invalid JSON topology: {err}")

    if len(parsed.get("nodes", [])) < 2:
        raise HTTPException(
            400,
            "Could not extract at least 2 routers. Ensure valid Cisco IOS `hostname` + `interface`/`ip address` stanzas or CDP output.",
        )

    topo = simulator.import_topology_dict(parsed, origin=payload.origin)
    if payload.origin == "bridge_agent":
        simulator.record_external_sync(
            "bridge_agent",
            {
                "synced_routers": len(topo["nodes"]),
                "watched_dir": str(CONFIGS_DIR),
            },
        )
    await broadcast_state_refresh()
    return {
        "status": "imported",
        "routers": len(topo["nodes"]),
        "links": len(topo["edges"]),
        "topology": topo,
    }


@app.post("/api/pt/sync-workspace")
async def sync_workspace_configs() -> dict[str, Any]:
    if not CONFIGS_DIR.exists():
        raise HTTPException(404, "Workspace configs directory not found")
    files = []
    for ext in ("*.cfg", "*.ios", "*.txt"):
        for path in sorted(CONFIGS_DIR.glob(ext)):
            files.append({"filename": path.name, "content": path.read_text(encoding="utf-8", errors="ignore")})
    if not files:
        raise HTTPException(400, "No Cisco IOS config files (.cfg/.ios/.txt) found in packet_tracer_workspace/configs")
    parsed = parse_cisco_ios_configs(files)
    if len(parsed.get("nodes", [])) < 2:
        raise HTTPException(400, "Workspace files did not contain at least 2 configured routers")
    topo = simulator.import_topology_dict(parsed, origin="workspace_configs")
    await broadcast_state_refresh()
    return {
        "status": "synced",
        "files_loaded": len(files),
        "routers": len(topo["nodes"]),
        "links": len(topo["edges"]),
        "topology": topo,
    }


@app.api_route("/api/pt/sync", methods=["GET", "POST"])
async def pt_live_telemetry_sync(
    request: Request,
    payload: str | None = Query(default=None),
) -> dict[str, Any]:
    """
    Live bidirectional telemetry endpoint called by:
      1. Cisco Packet Tracer's internal SBC-PT / Server-PT Python `RealHTTPClient` script
      2. Standalone `bridge_agent.py` daemon process
    """
    data: dict[str, Any] = {}
    if payload:
        try:
            data = json.loads(payload)
        except json.JSONDecodeError:
            data = {"raw": payload}
    elif request.method == "POST":
        try:
            data = await request.json()
        except Exception:
            form = await request.form()
            data = dict(form)

    source_app = str(data.get("source_app", "cisco_packet_tracer"))
    channel = "bridge_agent" if source_app == "bridge_agent" else "packet_tracer_probe"
    was_offline = not simulator.bridge_status()["channels"][channel]["online"]
    response = simulator.record_external_sync(channel, data)
    if was_offline:
        simulator.add_event("bridge", f"Live connection established with {source_app}")
        await broadcast_state_refresh()
    return response


@app.get("/api/pt/ios-configs")
async def get_ios_configs() -> dict[str, Any]:
    configs = simulator.export_ios_configs(persist_to_disk=True)
    return {
        "routers": configs,
        "generated_dir": str(GENERATED_IOS_DIR),
        "recommended_path": simulator.recommended_path(),
    }


@app.get("/api/pt/probe-script", response_class=PlainTextResponse)
async def get_pt_probe_script(request: Request) -> PlainTextResponse:
    base_url = f"{request.url.scheme}://{request.url.netloc}"
    script = generate_pt_sbc_python_script(server_url=base_url)
    return PlainTextResponse(script)


# ------------------------------------------------------------------
# Experiments, Exports & WebSocket Stream
# ------------------------------------------------------------------
@app.post("/api/experiments")
async def create_experiment(payload: SimulationConfig) -> dict[str, Any]:
    session_id = create_session(
        name=f"{payload.scenario.replace('_', ' ').title()} experiment",
        scenario=payload.scenario,
        config=payload.model_dump(),
    )
    save_result(session_id, simulator.metrics())
    return {"id": session_id, "metrics": simulator.metrics()}


@app.get("/api/experiments")
async def experiments() -> list[dict[str, Any]]:
    return get_experiments()


@app.get("/api/experiments/{experiment_id}")
async def experiment(experiment_id: int) -> dict[str, Any]:
    for item in get_experiments():
        if item["id"] == experiment_id:
            return item
    raise HTTPException(404, "Experiment not found")


@app.get("/api/export/{format}")
async def export_results(format: str) -> StreamingResponse:
    metrics_data = simulator.metrics()
    if format == "json":
        content = json.dumps(metrics_data, indent=2)
        return StreamingResponse(
            io.BytesIO(content.encode()),
            media_type="application/json",
            headers={"Content-Disposition": "attachment; filename=network-routing-results.json"},
        )
    if format == "csv":
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["Metric", "AI_Swarm_Value", "Static_OSPF_Value"])
        comp = metrics_data.get("comparison", {})
        smart_comp = comp.get("smart", {})
        static_comp = comp.get("static", {})
        for key in ("latency", "throughput", "pdr", "loss", "congestion"):
            writer.writerow([key, smart_comp.get(key, 0), static_comp.get(key, 0)])
        writer.writerow(["jitter", metrics_data.get("jitter", 0), "-"])
        writer.writerow(["convergence_ticks", metrics_data.get("convergence", 0), "-"])
        writer.writerow(["path_utility", metrics_data.get("path_utility", 0), "-"])
        return StreamingResponse(
            io.BytesIO(output.getvalue().encode()),
            media_type="text/csv",
            headers={"Content-Disposition": "attachment; filename=network-routing-results.csv"},
        )
    if format == "ios":
        configs = simulator.export_ios_configs(persist_to_disk=True)
        chunks = []
        for router_id, blocks in configs.items():
            chunks.append(f"! ==================== {router_id} AI ROUTES ====================\n{blocks['ai_routes']}\n")
        combined = "\n".join(chunks)
        return StreamingResponse(
            io.BytesIO(combined.encode("utf-8")),
            media_type="text/plain",
            headers={"Content-Disposition": "attachment; filename=cisco-packet-tracer-ai-routes.ios"},
        )
    raise HTTPException(400, "Supported formats: csv, json, ios")


@app.websocket("/ws/simulation")
async def websocket_endpoint(websocket: WebSocket) -> None:
    await websocket.accept()
    connected_clients.add(websocket)
    try:
        await websocket.send_json(
            {
                "type": "initial",
                "topology": simulator.topology(),
                "agents": simulator.agents(),
                "metrics": simulator.metrics(),
                "bridge": simulator.bridge_status(),
                "events": list(simulator.events)[:18],
            }
        )
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        connected_clients.discard(websocket)


if FRONTEND.exists():
    app.mount("/assets", StaticFiles(directory=FRONTEND), name="frontend")
