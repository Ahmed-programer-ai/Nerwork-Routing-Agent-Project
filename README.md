# Network Routing Agent

A full-stack adaptive network routing application implemented with FastAPI, NetworkX, vanilla JavaScript, and SQLite. The simulator uses real ACO pheromone updates, Q-Routing, utility-based agent decisions, RED-inspired active queue management, and a static shortest-path baseline.

## Features

- Live network topology and packet movement
- Interactive router and link configuration
- Normal, congestion, traffic, failure, and dynamic scenarios
- ACO forward/backward ant learning
- Q-Routing and utility-based next-hop selection
- Active queue management and packet dropping
- Agent monitoring and decision history
- SQLite experiment storage
- CSV and JSON exports
- Responsive dark SaaS dashboard

## Requirements

- Python 3.11 or newer
- Modern browser

## Installation

```powershell
cd "D:\Courses\Agent Based System Project\Nerwork Routing Agent Project"
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

## Run

```powershell
uvicorn backend.main:app --reload --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000`.

## API

- `POST /api/simulation/start`
- `POST /api/simulation/pause`
- `POST /api/simulation/resume`
- `POST /api/simulation/stop`
- `POST /api/simulation/reset`
- `GET /api/simulation/status`
- `GET /api/network/topology`
- `POST /api/network/nodes`
- `DELETE /api/network/nodes/{node_id}`
- `POST /api/network/links`
- `PATCH /api/network/links/{source}/{target}`
- `GET /api/agents`
- `GET /api/metrics`
- `GET /api/analytics`
- `GET /api/algorithms/comparison`
- `GET /api/experiments`
- `POST /api/experiments`
- `WS /ws/simulation`

Interactive documentation is available at `http://127.0.0.1:8000/docs`.

## Algorithm Notes

ACO selects routes using pheromone concentration and a latency/load/queue heuristic. Successful forward ants update pheromone with a reward proportional to route latency; all traversed pheromone values evaporate.

Q-Routing estimates the remaining cost to each destination:

`Q(s,d,n) <- Q(s,d,n) + alpha * (cost(s,n) + gamma * min(Q(n,d,*)) - Q(s,d,n))`

Each router combines pheromone and heuristic utility with learned Q-costs, while RED-inspired queue monitoring drops packets according to buffer occupancy.

## Tests

```powershell
python -m pytest -q
```
