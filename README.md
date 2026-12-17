# Network Routing Agent — SimPy Swarm AI & Cisco Packet Tracer Bridge

A distributed multi-agent network routing simulation platform built with **FastAPI**, **SimPy**, **NetworkX**, **SQLite**, and a bidirectional **Cisco Packet Tracer Bridge**.

## Project Structure

```text
.
├── backend/
│   ├── __init__.py
│   ├── database.py            # SQLite persistence for sessions, results, and events
│   ├── main.py                # FastAPI REST API, WebSocket stream, and Packet Tracer endpoints
│   ├── pt_bridge.py           # Cisco IOS running-config / CDP parser & IOS CLI route generator
│   └── simulation.py          # SimPy discrete-event engine (ACO, Q-Routing, RED, Parallel OSPF)
├── frontend/
│   ├── index.html             # Control plane UI (Dashboard, Topology, Packet Tracer, Comparison)
│   ├── css/styles.css         # Responsive dark/light theme styles
│   └── js/app.js              # WebSocket client, SVG packet/ant animations, and charts
├── packet_tracer_workspace/
│   ├── configs/               # Cisco IOS router configurations (.cfg) watched by bridge_agent.py
│   ├── generated_ios_configs/ # AI-generated Cisco IOS static route scripts (.ios / .cfg)
│   └── pt_sbc_agent.py        # Live Python probe for Cisco Packet Tracer (Server-PT / SBC-PT)
├── results/                   # Output directory for reproducible benchmark CSVs, summary, and plots
├── tests/
│   └── test_simulation.py     # Automated unit and API integration tests
├── bridge_agent.py            # External CLI daemon syncing Cisco IOS configs <-> AI Server
├── experiments.py             # Reproducible multi-seed benchmark, recovery, and ablation suite
├── requirements.txt           # Python dependencies
└── start_demo.ps1             # Quick-start launcher for Windows PowerShell
```

---

## Core Architecture & Features

- **SimPy Discrete-Event Engine (`backend/simulation.py`)**:
  Models hop-by-hop propagation delay, bandwidth serialization delay, and router buffer queuing delay using `simpy.Environment`.
- **Utility-Based Routing Function**:
  `Utility(path) = alpha * (1 / Latency) + beta * Bandwidth - gamma * PacketLoss`
  with configurable priority weights (`alpha`, `beta`, `gamma`).
- **Swarm Intelligence (ACO) + Q-Routing + RED**:
  - Forward Exploration Ants and reverse-traversing Backward Ants (`BANT`) depositing sub-path utility pheromone, dead-end negative reinforcement (`* 0.7`), multi-pair ant sampling, and global periodic evaporation.
  - Distributed Bellman Q-Routing learning tables per router with loop-free dead-end packet backtracking.
  - Random Early Detection (RED) Active Queue Management.
- **Unbiased Parallel OSPF / Dijkstra Twin (`fair_physics=True`)**:
  Every generated packet has an identical twin routed simultaneously over a parallel Static OSPF network sharing the same queue drain rate, link load step, RED policy, and loss equation.
- **Cisco Packet Tracer Integration**:
  - `bridge_agent.py`: Watches `packet_tracer_workspace/configs/` for exported Cisco IOS `.cfg` files, matches `/30` IPv4 subnets to build the topology, and exports updated Cisco IOS `ip route` tables.
  - `pt_sbc_agent.py`: Runs inside Cisco Packet Tracer (`Server-PT` / `SBC-PT` -> `Programming -> Empty Python`) via `RealHTTPClient` for live telemetry sync.

---

## Installation

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

## Running the Platform

### 1. Start the FastAPI & SimPy Server
```powershell
python -m uvicorn backend.main:app --reload --host 127.0.0.1 --port 8000
```
Open `http://127.0.0.1:8000` in your browser.

### 2. Start the External Cisco Packet Tracer Bridge Agent (Optional)
```powershell
python bridge_agent.py --server http://127.0.0.1:8000 --start-sim
```

### 3. Run Reproducible Scientific Benchmarks & Ablation Study
```powershell
python experiments.py --seeds 20
```
Writes `results/comparison.csv`, `results/ablation.csv`, `results/summary.txt`, and `results/recovery.png` (if `matplotlib` is installed).

### 4. Run Automated Tests
```powershell
python -m pytest -v
```

---

## Model Assumptions & Design Notes

- **OSPF Reconvergence Window**: Static OSPF models LSA detection/SPF delay via `ospf_reconvergence_ticks` (default `10` ticks, configurable from `0` to `50` via API/UI), whereas distributed AI agents react on the next hop via local neighbor sensing.
- **Backtracking Bound**: When `enable_backtracking=True`, packets encountering a sudden dead end penalize the upstream Q-entry/pheromone and may backtrack up to 2 times before TTL drop.
- **Ant Exploration Scope**: When `multi_pair_ants=True`, forward ants explore both the primary `(source, destination)` flow and sampled active router pairs across the topology.
