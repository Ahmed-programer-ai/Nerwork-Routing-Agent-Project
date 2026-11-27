from __future__ import annotations

import asyncio
import csv
import io
import json
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend.database import create_session, get_experiments, initialize, save_result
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


@asynccontextmanager
async def lifespan(app: FastAPI):
    initialize()
    simulator.set_callback(broadcast)
    task = asyncio.create_task(simulator.run_loop())
    yield
    task.cancel()


app = FastAPI(
    title="Network Routing Agent",
    description="Adaptive multi-agent routing simulation platform",
    version="1.0.0",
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
    nodes: int = Field(default=12, ge=2, le=40)
    scenario: str = "normal"


class NodeCreate(BaseModel):
    node_id: str | None = None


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


@app.get("/", response_class=HTMLResponse)
async def index() -> HTMLResponse:
    html = (FRONTEND / "index.html").read_text(encoding="utf-8")
    return HTMLResponse(html)


@app.post("/api/simulation/start")
async def start(config: SimulationConfig | None = None) -> dict[str, Any]:
    if config:
        simulator.configure(config.model_dump())
    simulator.start()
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
        simulator.configure(config.model_dump())
    simulator.reset()
    return {"status": "reset", "topology": simulator.topology()}


@app.get("/api/simulation/status")
async def status() -> dict[str, Any]:
    return {
        "running": simulator.running,
        "paused": simulator.paused,
        "scenario": simulator.scenario,
        "speed": simulator.speed,
        "tick": simulator.tick,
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
        simulator.graph.add_node(
            node_id,
            queue=0,
            queue_capacity=100,
            processing_load=0.1,
            packets_forwarded=0,
            status="active",
            pheromones={},
            q_values={},
        )
        simulator._initialize_tables()
        return {"status": "created", "node": node_id}
    node_id = simulator.add_node()
    return {"status": "created", "node": node_id}


@app.delete("/api/network/nodes/{node_id}")
async def delete_node(node_id: str) -> dict[str, Any]:
    if not simulator.remove_node(node_id):
        raise HTTPException(404, "Node not found")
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
    return {"status": "created"}


@app.patch("/api/network/links/{source}/{target}")
async def update_link(source: str, target: str, payload: LinkUpdate) -> dict[str, Any]:
    updates = {key: value for key, value in payload.model_dump().items() if value is not None}
    if not simulator.update_link(source, target, updates):
        raise HTTPException(404, "Link not found")
    return {"status": "updated"}


@app.post("/api/network/endpoints")
async def set_endpoints(payload: EndpointsCreate) -> dict[str, Any]:
    if payload.source not in simulator.graph or payload.destination not in simulator.graph:
        raise HTTPException(404, "Source or destination node not found")
    simulator.source = payload.source
    simulator.destination = payload.destination
    simulator.add_event("routing", f"Route endpoints set: {payload.source} to {payload.destination}")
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


@app.post("/api/experiments")
async def create_experiment(payload: SimulationConfig) -> dict[str, Any]:
    session_id = create_session(
        name=f"{payload.scenario.title()} experiment",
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
    metrics = simulator.metrics()
    if format == "json":
        content = json.dumps(metrics, indent=2)
        return StreamingResponse(
            io.BytesIO(content.encode()),
            media_type="application/json",
            headers={"Content-Disposition": "attachment; filename=network-routing-results.json"},
        )
    if format == "csv":
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["Metric", "Value"])
        for key, value in metrics.items():
            if isinstance(value, dict):
                continue
            writer.writerow([key, value])
        return StreamingResponse(
            io.BytesIO(output.getvalue().encode()),
            media_type="text/csv",
            headers={"Content-Disposition": "attachment; filename=network-routing-results.csv"},
        )
    raise HTTPException(400, "Supported formats: csv, json")


@app.websocket("/ws/simulation")
async def websocket_endpoint(websocket: WebSocket) -> None:
    await websocket.accept()
    connected_clients.add(websocket)
    try:
        await websocket.send_json({
            "type": "initial",
            "topology": simulator.topology(),
            "agents": simulator.agents(),
            "metrics": simulator.metrics(),
        })
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        connected_clients.discard(websocket)


if FRONTEND.exists():
    app.mount("/assets", StaticFiles(directory=FRONTEND), name="frontend")
