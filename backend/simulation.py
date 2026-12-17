from __future__ import annotations

import asyncio
import ipaddress
import math
import random
import time
from collections import deque
from typing import Any, Callable

import networkx as nx
import simpy

from backend.pt_bridge import (
    PRESET_TOPOLOGIES,
    ensure_sample_workspace_configs,
    generate_cisco_ios_configs,
    write_workspace_ios_files,
)


class Packet:
    def __init__(
        self,
        packet_id: str,
        source: str,
        destination: str,
        created_sim_time: float,
        kind: str = "data",
    ) -> None:
        self.id = packet_id
        self.source = source
        self.destination = destination
        self.current = source
        self.created_sim_time = created_sim_time
        self.traversed_path: list[str] = [source]
        self.latency = 0.0
        self.status = "transmitting"
        self.kind = kind
        self.backtracks = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "source": self.source,
            "destination": self.destination,
            "current": self.current,
            "path": self.traversed_path,
            "latency": round(self.latency, 3),
            "status": self.status,
            "kind": self.kind,
            "backtracks": self.backtracks,
        }


class NetworkRoutingSimulator:
    """
    SimPy discrete-event multi-agent routing simulator implementing:
      - Utility-Based Routing: Utility(path) = alpha*(1/Latency) + beta*Bandwidth - gamma*PacketLoss
      - Ant Colony Optimization (Forward/Backward Ants + global periodic evaporation + multi-pair exploration)
      - Q-Routing reinforcement learning per router
      - RED (Random Early Detection) Active Queue Management
      - Loop-free dead-end backtracking
      - Parallel Static OSPF/Dijkstra twin simulation under 100% fair physics
      - Live Cisco Packet Tracer & External Bridge Agent synchronization
    """

    def __init__(self) -> None:
        ensure_sample_workspace_configs()
        self.sim_env = simpy.Environment()
        self.graph = nx.Graph()

        # AI Adaptive Routing state
        self.packets: list[Packet] = []
        self.completed: deque[Packet] = deque(maxlen=2500)
        self.generated_packets = 0
        self.delivered = 0
        self.dropped = 0
        self.backtracked_packets = 0

        # Parallel Static OSPF/Dijkstra twin simulation state
        self.static_packets: list[Packet] = []
        self.static_completed: deque[Packet] = deque(maxlen=2500)
        self.static_delivered = 0
        self.static_dropped = 0
        self._ospf_cached_table: dict[tuple[str, str], str | None] = {}
        self._ospf_dirty_until_tick: int = 0

        # Utility Function weights: Utility = alpha*(1/Latency) + beta*Bandwidth - gamma*PacketLoss
        self.alpha = 1.2
        self.beta = 1.0
        self.gamma = 1.6
        self.evaporation_rate = 0.04

        # Scientific benchmark & ablation controls
        # fair_physics: AI and OSPF twins share identical queue drain, loss formula,
        #   link-load increment, and RED policy. Only next-hop selection differs.
        self.fair_physics: bool = True
        self.use_red: bool = True
        # routing_mode: "hybrid" (ACO+Q+Utility) | "aco" (Pheromone+Utility) | "qrouting" (Q-table only)
        self.routing_mode: str = "hybrid"
        self.epsilon: float = 0.05
        self.seed: int | None = None
        self.LOAD_STEP: float = 0.04
        self.ospf_reconvergence_ticks: int = 10
        self.enable_backtracking: bool = True
        self.multi_pair_ants: bool = True

        self.events: deque[dict[str, Any]] = deque(maxlen=120)
        self.decision_history: deque[dict[str, Any]] = deque(maxlen=40)
        self.running = False
        self.paused = False
        self.speed = 1.0
        self.traffic_intensity = 0.6
        self.congestion_level = 0.35
        self.scenario = "normal"
        self.packet_count_target = 500
        self.tick = 0
        self.source: str | None = None
        self.destination: str | None = None
        self.start_time: float | None = None
        self.first_convergence_tick: int | None = None
        self.topology_origin: str = "default_mesh"

        # External applications connection state (Packet Tracer SBC Probe & Bridge Agent)
        self.external_connections: dict[str, dict[str, Any]] = {
            "packet_tracer_probe": {
                "name": "Cisco Packet Tracer (SBC/Server Live Probe)",
                "last_seen": None,
                "heartbeats": 0,
                "agent": None,
            },
            "bridge_agent": {
                "name": "External CLI Topology Bridge Agent",
                "last_seen": None,
                "heartbeats": 0,
                "watched_dir": None,
                "synced_routers": 0,
            },
        }
        self.pending_pt_commands: deque[dict[str, str]] = deque(maxlen=25)

        self._websocket_callback: Callable[[dict[str, Any]], Any] | None = None
        self.reset_topology(12)

    # ------------------------------------------------------------------
    # Topology Initialization & Cisco IP Addressing
    # ------------------------------------------------------------------
    def reset_topology(self, node_count: int = 12) -> None:
        self.sim_env = simpy.Environment()
        self.graph.clear()
        if node_count < 2:
            node_count = 2

        for index in range(node_count):
            node_id = f"R{index + 1}"
            angle = (2.0 * math.pi * index) / node_count - math.pi / 2.0
            self.graph.add_node(
                node_id,
                label=node_id,
                x=round(0.5 + 0.38 * math.cos(angle), 4),
                y=round(0.5 + 0.38 * math.sin(angle), 4),
                loopback=f"192.168.{index + 1}.1/24",
                queue=0,
                static_queue=0,
                queue_capacity=100,
                processing_load=random.uniform(0.05, 0.20),
                packets_forwarded=0,
                status="active",
                pheromones={},
                q_values={},
            )

        ids = list(self.graph.nodes)
        for index in range(node_count - 1):
            for distance in (1, 2):
                target = index + distance
                if target < node_count:
                    self.graph.add_edge(
                        ids[index],
                        ids[target],
                        bandwidth=random.choice([150, 500, 1000]),
                        latency=round(random.uniform(4.0, 18.0), 2),
                        loss=round(random.uniform(0.005, 0.03), 4),
                        failed=False,
                        load=round(random.uniform(0.05, 0.20), 3),
                        static_load=0.08,
                    )
        if node_count >= 4:
            self.graph.add_edge(
                ids[1],
                ids[-1],
                bandwidth=500,
                latency=round(random.uniform(6.0, 16.0), 2),
                loss=0.015,
                failed=False,
                load=0.12,
                static_load=0.10,
            )

        self.source = ids[0]
        self.destination = ids[-1]
        self.topology_origin = "default_mesh"
        self._assign_missing_ip_metadata()
        self._reset_runtime_counters()
        self.add_event("system", f"SimPy network initialized with {node_count} routers")

    def load_preset_topology(self, preset_key: str) -> dict[str, Any]:
        if preset_key == "default_mesh":
            self.reset_topology(12)
            return self.topology()
        preset = PRESET_TOPOLOGIES.get(preset_key)
        if not preset:
            raise ValueError(f"Unknown topology preset: {preset_key}")
        return self.import_topology_dict(preset, origin=f"preset:{preset_key}")

    def import_topology_dict(self, data: dict[str, Any], origin: str = "packet_tracer") -> dict[str, Any]:
        nodes = data.get("nodes", [])
        edges = data.get("edges", [])
        if len(nodes) < 2:
            raise ValueError("Imported topology must contain at least 2 routers")

        self.sim_env = simpy.Environment()
        self.graph.clear()

        count = len(nodes)
        for index, raw_node in enumerate(nodes):
            node_id = str(raw_node["id"]).strip()
            angle = (2.0 * math.pi * index) / count - math.pi / 2.0
            default_x = round(0.5 + 0.37 * math.cos(angle), 4)
            default_y = round(0.5 + 0.37 * math.sin(angle), 4)
            self.graph.add_node(
                node_id,
                label=str(raw_node.get("label", node_id)),
                x=float(raw_node.get("x", default_x)),
                y=float(raw_node.get("y", default_y)),
                loopback=str(raw_node.get("loopback", f"192.168.{index + 1}.1/24")),
                queue=0,
                static_queue=0,
                queue_capacity=int(raw_node.get("queue_capacity", 100)),
                processing_load=0.10,
                packets_forwarded=0,
                status=str(raw_node.get("status", "active")),
                pheromones={},
                q_values={},
            )

        for raw_edge in edges:
            src = str(raw_edge["source"]).strip()
            dst = str(raw_edge["target"]).strip()
            if src not in self.graph or dst not in self.graph or src == dst:
                continue
            self.graph.add_edge(
                src,
                dst,
                source_node=src,
                target_node=dst,
                source_iface=raw_edge.get("source_iface"),
                target_iface=raw_edge.get("target_iface"),
                source_ip=raw_edge.get("source_ip"),
                target_ip=raw_edge.get("target_ip"),
                subnet=raw_edge.get("subnet"),
                bandwidth=max(10, int(raw_edge.get("bandwidth", 500))),
                latency=max(0.5, float(raw_edge.get("latency", 8.0))),
                loss=min(0.95, max(0.0, float(raw_edge.get("loss", 0.01)))),
                failed=bool(raw_edge.get("failed", False)),
                load=0.08,
                static_load=0.08,
            )

        ids = list(self.graph.nodes)
        req_source = data.get("source")
        req_dest = data.get("destination")
        self.source = req_source if req_source in self.graph else ids[0]
        self.destination = req_dest if req_dest in self.graph else ids[-1]
        self.topology_origin = origin
        self._assign_missing_ip_metadata()
        self._reset_runtime_counters()
        self.export_ios_configs(persist_to_disk=True)
        self.add_event(
            "bridge",
            f"Topology loaded from {origin} ({len(ids)} routers, {len(self.graph.edges)} links)",
        )
        return self.topology()

    def _assign_missing_ip_metadata(self) -> None:
        iface_counters: dict[str, int] = {node_id: 0 for node_id in self.graph.nodes}
        for idx, node_id in enumerate(self.graph.nodes, start=1):
            node = self.graph.nodes[node_id]
            if not node.get("loopback"):
                node["loopback"] = f"192.168.{idx}.1/24"
            if "x" not in node or "y" not in node:
                angle = (2.0 * math.pi * (idx - 1)) / max(1, len(self.graph.nodes)) - math.pi / 2.0
                node["x"] = round(0.5 + 0.37 * math.cos(angle), 4)
                node["y"] = round(0.5 + 0.37 * math.sin(angle), 4)

        for link_idx, (u, v, data) in enumerate(self.graph.edges(data=True), start=1):
            if not data.get("source_node"):
                data["source_node"] = u
                data["target_node"] = v
            if not data.get("subnet"):
                third_octet = ((link_idx - 1) // 60) + 1
                fourth_base = ((link_idx - 1) % 60) * 4
                net = ipaddress.IPv4Network(f"10.{third_octet}.{link_idx % 250}.{fourth_base % 252}/30", strict=False)
                hosts = list(net.hosts())
                data["subnet"] = str(net)
                data["source_ip"] = str(hosts[0])
                data["target_ip"] = str(hosts[1])
            if not data.get("source_iface"):
                slot_u = iface_counters[u]
                iface_counters[u] += 1
                prefix = "GigabitEthernet0/" if data.get("bandwidth", 500) >= 500 else "Serial0/0/"
                data["source_iface"] = f"{prefix}{slot_u}"
            if not data.get("target_iface"):
                slot_v = iface_counters[v]
                iface_counters[v] += 1
                prefix = "GigabitEthernet0/" if data.get("bandwidth", 500) >= 500 else "Serial0/0/"
                data["target_iface"] = f"{prefix}{slot_v}"

    def _reset_runtime_counters(self) -> None:
        self._initialize_tables()
        self._recompute_ospf_table()
        self.packets.clear()
        self.completed.clear()
        self.static_packets.clear()
        self.static_completed.clear()
        self.decision_history.clear()
        self.generated_packets = 0
        self.delivered = 0
        self.dropped = 0
        self.backtracked_packets = 0
        self.static_delivered = 0
        self.static_dropped = 0
        self.tick = 0
        self.first_convergence_tick = None
        self._ospf_dirty_until_tick = 0

    def _initialize_tables(self) -> None:
        ids = list(self.graph.nodes)
        for node_id in ids:
            node = self.graph.nodes[node_id]
            node.setdefault("static_queue", 0)
            node.setdefault("status", "active")
            node["pheromones"] = {
                destination: {neighbor: 1.0 for neighbor in self.graph.neighbors(node_id)}
                for destination in ids
            }
            node["q_values"] = {
                destination: {
                    neighbor: (
                        round(self.graph.edges[node_id, neighbor]["latency"], 2)
                        if neighbor == destination
                        else 40.0
                    )
                    for neighbor in self.graph.neighbors(node_id)
                }
                for destination in ids
            }
        # Distributed neighbor-to-neighbor Bellman distance-vector warm-up rounds
        for _ in range(min(6, max(2, len(ids)))):
            for node_id in ids:
                for destination in ids:
                    if node_id == destination:
                        continue
                    for neighbor in self.graph.neighbors(node_id):
                        self._update_q(node_id, destination, neighbor)
        # Seed initial pheromone levels gently from local warm-up costs so ACO has an initial gradient
        for node_id in ids:
            node = self.graph.nodes[node_id]
            for destination in ids:
                if node_id == destination:
                    continue
                q_map = node["q_values"].get(destination, {})
                for neighbor, q_val in q_map.items():
                    node["pheromones"][destination][neighbor] = round(
                        max(0.5, min(6.0, 25.0 / (5.0 + max(0.0, q_val)))), 3
                    )

    # ------------------------------------------------------------------
    # Event & Callback Helpers
    # ------------------------------------------------------------------
    def add_event(self, event_type: str, message: str) -> None:
        event = {
            "type": event_type,
            "message": message,
            "time": time.time(),
            "sim_time_ms": round(self.sim_env.now, 1),
        }
        self.events.appendleft(event)

    def set_callback(self, callback: Callable[[dict[str, Any]], Any]) -> None:
        self._websocket_callback = callback

    async def broadcast(self, payload: dict[str, Any]) -> None:
        if self._websocket_callback:
            await self._websocket_callback(payload)

    # ------------------------------------------------------------------
    # Topology CRUD & Fault Injection (Router & Link Failures)
    # ------------------------------------------------------------------
    def add_node(self, custom_id: str | None = None) -> str:
        existing_nodes = list(self.graph.nodes)
        if custom_id:
            node_id = custom_id
        else:
            index = len(existing_nodes) + 1
            node_id = f"R{index}"
            while node_id in self.graph:
                index += 1
                node_id = f"R{index}"
        self.graph.add_node(
            node_id,
            label=node_id,
            x=round(random.uniform(0.18, 0.82), 3),
            y=round(random.uniform(0.18, 0.82), 3),
            loopback=f"192.168.{len(existing_nodes) + 1}.1/24",
            queue=0,
            static_queue=0,
            queue_capacity=100,
            processing_load=0.10,
            packets_forwarded=0,
            status="active",
            pheromones={},
            q_values={},
        )
        # Auto-attach new router to the last active router if added interactively without links
        if existing_nodes and not custom_id:
            anchor = existing_nodes[-1]
            self.graph.add_edge(
                anchor,
                node_id,
                source_node=anchor,
                target_node=node_id,
                bandwidth=500,
                latency=6.0,
                loss=0.008,
                failed=False,
                load=0.08,
                static_load=0.08,
            )
        self._assign_missing_ip_metadata()
        self._initialize_tables()
        self._recompute_ospf_table()
        self.add_event("topology", f"Router {node_id} added to topology")
        return node_id

    def remove_node(self, node_id: str) -> bool:
        if node_id not in self.graph:
            return False
        self.graph.remove_node(node_id)
        if self.source == node_id:
            self.source = next(iter(self.graph.nodes), None)
        if self.destination == node_id:
            self.destination = next(iter(self.graph.nodes), None)
        self._initialize_tables()
        self._recompute_ospf_table()
        self.add_event("topology", f"Router {node_id} removed")
        return True

    def _propagate_local_q_updates(self, rounds: int = 3) -> None:
        ids = list(self.graph.nodes)
        for _ in range(rounds):
            for node_id in ids:
                if self.graph.nodes[node_id].get("status") == "failed":
                    continue
                for destination in ids:
                    if node_id == destination:
                        continue
                    for neighbor in self.graph.neighbors(node_id):
                        if (
                            self.graph.edges[node_id, neighbor]["failed"]
                            or self.graph.nodes[neighbor].get("status") == "failed"
                        ):
                            self.graph.nodes[node_id]["q_values"].setdefault(destination, {})[neighbor] = 250.0
                            self.graph.nodes[node_id]["pheromones"].setdefault(destination, {})[neighbor] = 0.15
                        else:
                            self._update_q(node_id, destination, neighbor)
                            # Dampen saturated pre-fault pheromone so updated Q-costs take immediate effect
                            old_tau = self.graph.nodes[node_id]["pheromones"].setdefault(destination, {}).get(neighbor, 1.0)
                            if old_tau > 3.0:
                                self.graph.nodes[node_id]["pheromones"][destination][neighbor] = round(2.0 + 0.25 * old_tau, 3)

    def set_node_status(self, node_id: str, status: str) -> bool:
        if node_id not in self.graph or status not in ("active", "failed"):
            return False
        prev = self.graph.nodes[node_id]["status"]
        self.graph.nodes[node_id]["status"] = status
        if prev != status:
            # OSPF experiences LSA dead-interval reconvergence lag; AI adapts immediately
            self._ospf_dirty_until_tick = self.tick + self.ospf_reconvergence_ticks
            self._propagate_local_q_updates(rounds=4)
            action_text = "CRASHED (offline)" if status == "failed" else "RESTORED (online)"
            self.add_event("failure", f"Router {node_id} {action_text}")
            self.pending_pt_commands.append(
                {
                    "router": node_id,
                    "cli": "shutdown (all interfaces)" if status == "failed" else "no shutdown",
                }
            )
        return True

    def add_link(self, source: str, target: str, bandwidth: int, latency: float, loss: float) -> bool:
        if source not in self.graph or target not in self.graph or source == target:
            return False
        self.graph.add_edge(
            source,
            target,
            source_node=source,
            target_node=target,
            bandwidth=max(10, int(bandwidth)),
            latency=max(0.5, float(latency)),
            loss=min(1.0, max(0.0, float(loss))),
            failed=False,
            load=0.10,
            static_load=0.10,
        )
        self._assign_missing_ip_metadata()
        self._initialize_tables()
        self._recompute_ospf_table()
        self.add_event("topology", f"Link {source}-{target} ({bandwidth} Mbps, {latency} ms) created")
        return True

    def update_link(self, source: str, target: str, updates: dict[str, Any]) -> bool:
        if not self.graph.has_edge(source, target):
            return False
        edge = self.graph.edges[source, target]
        was_failed = edge.get("failed", False)
        for key in ("bandwidth", "latency", "loss", "failed", "load"):
            if key in updates:
                edge[key] = updates[key]
        if "failed" in updates and updates["failed"] != was_failed:
            self._ospf_dirty_until_tick = self.tick + self.ospf_reconvergence_ticks
            self._propagate_local_q_updates(rounds=4)
            state_label = "FAILED" if updates["failed"] else "RECOVERED"
            self.add_event("failure", f"Link {source}-{target} {state_label}")
            iface = edge.get("source_iface", "GigabitEthernet0/0")
            cli = f"interface {iface} -> {'shutdown' if updates['failed'] else 'no shutdown'}"
            self.pending_pt_commands.append({"router": source, "cli": cli})
        elif any(k in updates for k in ("bandwidth", "latency")):
            self._recompute_ospf_table()
        return True

    # ------------------------------------------------------------------
    # Configuration & Lifecycle
    # ------------------------------------------------------------------
    def configure(self, config: dict[str, Any]) -> None:
        self.speed = float(config.get("speed", self.speed))
        self.traffic_intensity = float(config.get("traffic_intensity", self.traffic_intensity))
        self.congestion_level = float(config.get("congestion_level", self.congestion_level))
        self.packet_count_target = int(config.get("packets", self.packet_count_target))
        self.scenario = str(config.get("scenario", self.scenario))
        if config.get("seed") is not None:
            self.seed = int(config["seed"])
            random.seed(self.seed)
        if "fair_physics" in config and config["fair_physics"] is not None:
            self.fair_physics = bool(config["fair_physics"])
        if "use_red" in config and config["use_red"] is not None:
            self.use_red = bool(config["use_red"])
        if config.get("routing_mode") in ("hybrid", "aco", "qrouting"):
            self.routing_mode = str(config["routing_mode"])
        if config.get("epsilon") is not None:
            self.epsilon = min(1.0, max(0.0, float(config["epsilon"])))
        if config.get("ospf_reconvergence_ticks") is not None:
            self.ospf_reconvergence_ticks = max(0, int(config["ospf_reconvergence_ticks"]))
        if "enable_backtracking" in config and config["enable_backtracking"] is not None:
            self.enable_backtracking = bool(config["enable_backtracking"])
        if "multi_pair_ants" in config and config["multi_pair_ants"] is not None:
            self.multi_pair_ants = bool(config["multi_pair_ants"])
        if "alpha" in config and config["alpha"] is not None:
            self.alpha = max(0.0, float(config["alpha"]))
        if "beta" in config and config["beta"] is not None:
            self.beta = max(0.0, float(config["beta"]))
        if "gamma" in config and config["gamma"] is not None:
            self.gamma = max(0.0, float(config["gamma"]))
        if "nodes" in config and config["nodes"] is not None:
            requested_nodes = int(config["nodes"])
            if requested_nodes != len(self.graph.nodes) and self.topology_origin == "default_mesh":
                self.reset_topology(requested_nodes)

    def start(self) -> None:
        if self.generated_packets >= self.packet_count_target:
            self._reset_runtime_counters()
        self.running = True
        self.paused = False
        self.start_time = time.time()
        self.add_event("simulation", f"SimPy simulation started (mode={self.routing_mode}, fair={self.fair_physics})")

    def pause(self) -> None:
        self.paused = True
        self.add_event("simulation", "Simulation paused")

    def resume(self) -> None:
        self.paused = False
        self.add_event("simulation", "Simulation resumed")

    def stop(self) -> None:
        self.running = False
        self.paused = False
        self.add_event("simulation", "Simulation stopped")

    def reset(self) -> None:
        self.running = False
        self.paused = False
        if self.topology_origin.startswith("preset:"):
            preset_key = self.topology_origin.split(":", 1)[1]
            self.load_preset_topology(preset_key)
        elif self.topology_origin != "default_mesh":
            for node_id in self.graph.nodes:
                self.graph.nodes[node_id]["status"] = "active"
                self.graph.nodes[node_id]["queue"] = 0
                self.graph.nodes[node_id]["static_queue"] = 0
                self.graph.nodes[node_id]["packets_forwarded"] = 0
            for u, v in self.graph.edges:
                self.graph.edges[u, v]["failed"] = False
                self.graph.edges[u, v]["load"] = 0.08
                self.graph.edges[u, v]["static_load"] = 0.08
            self._reset_runtime_counters()
        else:
            self.reset_topology(len(self.graph.nodes))

    # ------------------------------------------------------------------
    # Core Mathematical Models (PDF Proposal Sections 4 & 5)
    # ------------------------------------------------------------------
    def _aqm_drop_probability(self, queue_len: int, capacity: int) -> float:
        """RED (Random Early Detection) Active Queue Management drop probability."""
        occupancy = queue_len / max(1, capacity)
        if occupancy <= 0.30:
            return 0.0
        if occupancy < 0.80:
            return ((occupancy - 0.30) / 0.50) * 0.12
        if occupancy < 1.0:
            return 0.12 + ((occupancy - 0.80) / 0.20) * 0.78
        return 1.0

    def _loss_prob(self, edge: dict[str, Any], load: float, ai: bool) -> float:
        """Per-hop loss probability. Identical for both twins when fair_physics is on."""
        base = float(edge["loss"])
        if self.fair_physics or not ai:
            return base * (1.0 + self.congestion_level * (1.0 + load))
        return base * (1.0 + self.congestion_level * 0.65)

    def _hop_delay_ms(self, u: str, v: str, queue_depth: int, link_load: float) -> float:
        """
        Physical hop delay = propagation latency + bandwidth serialization + buffer queuing delay.
        High-bandwidth links (1000 Mbps) drain queues and serialize frames much faster than 150 Mbps links.
        """
        edge = self.graph.edges[u, v]
        bw_mbps = max(10.0, float(edge["bandwidth"]))
        propagation_ms = float(edge["latency"])
        serialization_ms = (120.0 / bw_mbps) * (1.0 + link_load)
        queuing_ms = queue_depth * (180.0 / bw_mbps)
        return propagation_ms + serialization_ms + queuing_ms

    def compute_link_utility(self, u: str, v: str) -> float:
        """
        Exact PDF Proposal Utility Function evaluated on hop (u -> v):
            Utility = alpha * (1 / Latency_norm) + beta * Bandwidth_norm - gamma * PacketLoss
        where:
          - Latency_norm = effective hop delay in 10ms units
          - Bandwidth_norm = link bandwidth in Gbps (Mbps / 1000)
          - PacketLoss = combined link loss + neighbor RED early-drop probability
        """
        edge = self.graph.edges[u, v]
        neighbor_node = self.graph.nodes[v]
        effective_latency_ms = self._hop_delay_ms(u, v, neighbor_node["queue"], edge["load"])
        latency_norm = max(0.15, effective_latency_ms / 10.0)
        bandwidth_norm = float(edge["bandwidth"]) / 1000.0
        red_prob = self._aqm_drop_probability(neighbor_node["queue"], neighbor_node["queue_capacity"])
        effective_loss = min(1.0, self._loss_prob(edge, edge["load"], ai=True) + red_prob)
        return (
            self.alpha * (1.0 / latency_norm)
            + self.beta * bandwidth_norm
            - self.gamma * effective_loss
        )

    def compute_path_utility(self, path: list[str]) -> float:
        """
        Exact PDF Proposal Path Utility Function:
            Utility(path) = alpha * (1 / TotalLatency_norm) + beta * BottleneckBandwidth_norm - gamma * PathLoss
        """
        if len(path) < 2:
            return 0.0
        total_latency_ms = 0.0
        min_bw_mbps = float("inf")
        survival_prob = 1.0
        for a, b in zip(path, path[1:]):
            if not self.graph.has_edge(a, b):
                return 0.0
            edge = self.graph.edges[a, b]
            nb = self.graph.nodes[b]
            total_latency_ms += self._hop_delay_ms(a, b, nb["queue"], edge["load"])
            min_bw_mbps = min(min_bw_mbps, float(edge["bandwidth"]))
            hop_loss = min(
                0.99,
                self._loss_prob(edge, edge["load"], ai=True)
                + self._aqm_drop_probability(nb["queue"], nb["queue_capacity"]),
            )
            survival_prob *= 1.0 - hop_loss

        latency_norm = max(0.15, total_latency_ms / 10.0)
        bandwidth_norm = (0.0 if min_bw_mbps == float("inf") else min_bw_mbps) / 1000.0
        path_loss = 1.0 - survival_prob
        return round(
            self.alpha * (1.0 / latency_norm)
            + self.beta * bandwidth_norm
            - self.gamma * path_loss,
            4,
        )

    def _candidate_score(self, current: str, destination: str, neighbor: str) -> float:
        pheromone = (
            self.graph.nodes[current]["pheromones"]
            .get(destination, {})
            .get(neighbor, 1.0)
        )
        q_cost = (
            self.graph.nodes[current]["q_values"]
            .get(destination, {})
            .get(neighbor, 25.0)
        )
        raw_utility = self.compute_link_utility(current, neighbor)
        heuristic = max(0.05, raw_utility + 1.0)
        q_factor = 1.0 / (1.0 + max(0.0, q_cost) / 14.0)
        dest_bonus = 3.0 if neighbor == destination else 1.0
        if self.routing_mode == "aco":
            return max(0.0005, (pheromone ** 1.35) * (heuristic ** 1.45) * dest_bonus)
        if self.routing_mode == "qrouting":
            return max(0.0005, (q_factor ** 2.1) * dest_bonus)
        tau_boost = 1.0 + 0.40 * math.log1p(max(0.0, pheromone))
        return max(0.0005, (q_factor ** 2.35) * (heuristic ** 1.15) * tau_boost * dest_bonus)

    def _select_next_hop(self, packet: Packet) -> str | None:
        current = packet.current
        destination = packet.destination
        max_allowed_hops = len(self.graph.nodes) * (2 if self.enable_backtracking else 1)
        if (
            current not in self.graph
            or destination not in self.graph
            or self.graph.nodes[current].get("status") == "failed"
            or self.graph.nodes[destination].get("status") == "failed"
            or len(packet.traversed_path) > max_allowed_hops
        ):
            return None

        valid_neighbors = [
            nb
            for nb in self.graph.neighbors(current)
            if not self.graph.edges[current, nb]["failed"]
            and self.graph.nodes[nb].get("status") != "failed"
        ]
        if not valid_neighbors:
            return None

        # Immediate delivery if destination is an operational direct neighbor
        if destination in valid_neighbors:
            return destination

        unvisited = [nb for nb in valid_neighbors if nb not in packet.traversed_path]
        if unvisited:
            candidates = unvisited
        elif self.enable_backtracking and packet.backtracks < 2:
            # Dead-end reached: penalize dead-end branch on previous router so future packets avoid it
            if len(packet.traversed_path) >= 2:
                prev_node = packet.traversed_path[-2]
                if prev_node in self.graph:
                    self.graph.nodes[prev_node]["q_values"].setdefault(destination, {})[current] = 220.0
                    self.graph.nodes[prev_node]["pheromones"].setdefault(destination, {})[current] = 0.15
            packet.backtracks += 1
            self.backtracked_packets += 1
            candidates = valid_neighbors
        else:
            return None

        weights = [self._candidate_score(current, destination, nb) for nb in candidates]
        best_idx = max(range(len(candidates)), key=lambda idx: weights[idx])
        best_weight = weights[best_idx]

        # Adaptive congestion-aware exploration: when primary link is congested, balance across viable top paths
        best_nb = candidates[best_idx]
        best_load = self.graph.edges[current, best_nb]["load"]
        best_q_occ = self.graph.nodes[best_nb]["queue"] / max(1, self.graph.nodes[best_nb]["queue_capacity"])
        effective_eps = min(0.35, self.epsilon + (0.18 if (best_load > 0.55 or best_q_occ > 0.35) else 0.0))

        if len(candidates) == 1 or random.random() >= effective_eps:
            return best_nb

        # Restrict stochastic exploration to viable forward candidates (avoiding backward high-cost loops)
        viable = [
            (nb, w)
            for nb, w in zip(candidates, weights)
            if w >= best_weight * 0.35
        ]
        if not viable:
            return best_nb
        v_nodes = [item[0] for item in viable]
        v_weights = [item[1] for item in viable]
        return random.choices(v_nodes, weights=v_weights, k=1)[0]

    def _update_q(self, current: str, destination: str, next_hop: str) -> None:
        """Q-Routing Bellman update: Q(s,d,n) <- Q(s,d,n) + lr * (cost(s,n) + discount * min Q(n,d,*) - Q(s,d,n))."""
        edge = self.graph.edges[current, next_hop]
        next_node = self.graph.nodes[next_hop]
        hop_delay = self._hop_delay_ms(current, next_hop, next_node["queue"], edge["load"])
        bw_penalty = 8.0 * (1.0 - min(1.0, float(edge["bandwidth"]) / 1000.0))
        loss_penalty = self._loss_prob(edge, edge["load"], ai=True) * 45.0
        immediate_cost = hop_delay + bw_penalty + loss_penalty

        table = self.graph.nodes[current]["q_values"].setdefault(destination, {})
        if next_hop == destination:
            future = 0.0
        else:
            neighbor_q = [
                val
                for nb, val in next_node["q_values"].get(destination, {}).items()
                if nb != current
                and self.graph.has_edge(next_hop, nb)
                and not self.graph.edges[next_hop, nb]["failed"]
                and self.graph.nodes[nb].get("status") != "failed"
            ]
            future = min(neighbor_q) if neighbor_q else 35.0

        old_q = table.get(next_hop, 20.0)
        table[next_hop] = round(old_q + 0.42 * (immediate_cost + 0.90 * future - old_q), 4)

    def _evaporate_pheromones_globally(self) -> None:
        """Periodic global pheromone evaporation across every router and link in the network."""
        decay = 1.0 - self.evaporation_rate
        for node_id in self.graph.nodes:
            pheromone_map = self.graph.nodes[node_id]["pheromones"]
            for dest_table in pheromone_map.values():
                for neighbor in list(dest_table.keys()):
                    dest_table[neighbor] = max(0.15, dest_table[neighbor] * decay)

    def _launch_forward_ant(
        self,
        ant_source: str | None = None,
        ant_destination: str | None = None,
    ) -> list[dict[str, str]]:
        """
        Launch an ACO Forward Exploration Ant from ant_source to ant_destination.
        Upon reaching destination, a Backward Ant (`BANT`) walks the path in reverse,
        depositing pheromone proportional to the remaining sub-path Utility.
        Dead-end ants apply negative reinforcement (* 0.7).
        """
        ant_hops: list[dict[str, str]] = []
        src = ant_source or self.source
        dst = ant_destination or self.destination
        if (
            not src
            or not dst
            or src == dst
            or src not in self.graph
            or dst not in self.graph
            or self.graph.nodes[src].get("status") == "failed"
            or self.graph.nodes[dst].get("status") == "failed"
        ):
            return ant_hops

        current = src
        path = [current]
        visited = {current}
        max_hops = len(self.graph.nodes)

        while current != dst and len(path) <= max_hops:
            candidates = [
                nb
                for nb in self.graph.neighbors(current)
                if nb not in visited
                and not self.graph.edges[current, nb]["failed"]
                and self.graph.nodes[nb].get("status") != "failed"
            ]
            if not candidates:
                break
            weights = []
            for nb in candidates:
                tau = self.graph.nodes[current]["pheromones"].get(dst, {}).get(nb, 1.0)
                eta = max(0.05, self.compute_link_utility(current, nb) + 1.0)
                dest_bonus = 2.5 if nb == dst else 1.0
                weights.append(max(0.001, (tau ** 1.2) * (eta ** 1.6) * dest_bonus))
            nxt = random.choices(candidates, weights=weights, k=1)[0]
            ant_hops.append({"packet": f"ANT-{self.tick}", "from": current, "to": nxt, "kind": "ant"})
            self._update_q(current, dst, nxt)
            path.append(nxt)
            visited.add(nxt)
            current = nxt

        if path[-1] == dst and len(path) >= 2:
            # BACKWARD ANT: walks the recorded path in reverse (dest -> source)
            for i in range(len(path) - 2, -1, -1):
                node_a, node_b = path[i], path[i + 1]
                tail_utility = max(0.1, self.compute_path_utility(path[i:]))
                deposit = min(8.0, 1.3 * tail_utility)
                fwd = self.graph.nodes[node_a]["pheromones"].setdefault(dst, {})
                fwd[node_b] = min(50.0, fwd.get(node_b, 1.0) + deposit)
                ant_hops.append({"packet": f"BANT-{self.tick}", "from": node_b, "to": node_a, "kind": "ant"})
        elif len(path) >= 2:
            # Dead-end penalty (negative reinforcement)
            for node_a, node_b in zip(path, path[1:]):
                fwd = self.graph.nodes[node_a]["pheromones"].setdefault(dst, {})
                fwd[node_b] = max(0.15, fwd.get(node_b, 1.0) * 0.7)
        return ant_hops

    # ------------------------------------------------------------------
    # Parallel Static OSPF / Dijkstra Engine (Real Twin Comparison)
    # ------------------------------------------------------------------
    def _recompute_ospf_table(self) -> None:
        """
        Compute standard static OSPF routing table using Cisco reference bandwidth cost:
            cost = (1000 / bandwidth_mbps) + 0.25 * base_latency
        Ignores dynamic queue occupancy and traffic congestion (just like standard OSPF).
        """
        active_subgraph = self.graph.subgraph(
            [n for n in self.graph.nodes if self.graph.nodes[n].get("status") != "failed"]
        )
        valid_edges_graph = nx.Graph()
        for n in active_subgraph.nodes:
            valid_edges_graph.add_node(n)
        for u, v, d in active_subgraph.edges(data=True):
            if not d.get("failed", False):
                ospf_cost = (1000.0 / max(10.0, float(d["bandwidth"]))) + 0.25 * float(d["latency"])
                valid_edges_graph.add_edge(u, v, weight=ospf_cost)

        new_table: dict[tuple[str, str], str | None] = {}
        for src in self.graph.nodes:
            for dst in self.graph.nodes:
                if src == dst or src not in valid_edges_graph or dst not in valid_edges_graph:
                    new_table[(src, dst)] = None
                    continue
                try:
                    sp = nx.shortest_path(valid_edges_graph, src, dst, weight="weight")
                    new_table[(src, dst)] = sp[1] if len(sp) >= 2 else None
                except (nx.NetworkXNoPath, nx.NodeNotFound):
                    new_table[(src, dst)] = None
        self._ospf_cached_table = new_table

    def _step_static_packet(self, packet: Packet) -> None:
        if packet.status != "transmitting":
            return
        curr = packet.current
        if curr not in self.graph or self.graph.nodes[curr].get("status") == "failed":
            packet.status = "dropped"
            self.static_dropped += 1
            self.static_completed.append(packet)
            return

        if curr == packet.destination:
            packet.status = "delivered"
            self.static_delivered += 1
            self.static_completed.append(packet)
            return

        node = self.graph.nodes[curr]
        # Fair mode: the OSPF twin gets the exact same RED policy; otherwise plain FIFO tail-drop
        if (
            self.fair_physics
            and self.use_red
            and random.random() < self._aqm_drop_probability(node["static_queue"], node["queue_capacity"])
        ):
            packet.status = "dropped"
            self.static_dropped += 1
            self.static_completed.append(packet)
            return
        if node["static_queue"] >= node["queue_capacity"]:
            packet.status = "dropped"
            self.static_dropped += 1
            self.static_completed.append(packet)
            return

        next_hop = self._ospf_cached_table.get((curr, packet.destination))
        if (
            not next_hop
            or next_hop in packet.traversed_path
            or not self.graph.has_edge(curr, next_hop)
            or self.graph.edges[curr, next_hop]["failed"]
            or self.graph.nodes[next_hop].get("status") == "failed"
        ):
            packet.status = "dropped"
            self.static_dropped += 1
            self.static_completed.append(packet)
            return

        edge = self.graph.edges[curr, next_hop]
        edge["static_load"] = min(
            1.0,
            edge.get("static_load", 0.1) + (self.LOAD_STEP if self.fair_physics else 0.045),
        )
        next_node = self.graph.nodes[next_hop]
        if next_node["static_queue"] >= next_node["queue_capacity"]:
            packet.status = "dropped"
            self.static_dropped += 1
            self.static_completed.append(packet)
            return

        loss_prob = self._loss_prob(edge, edge["static_load"], ai=False)
        if random.random() < loss_prob:
            packet.status = "dropped"
            self.static_dropped += 1
            self.static_completed.append(packet)
            return

        hop_delay = self._hop_delay_ms(curr, next_hop, next_node["static_queue"], edge["static_load"])
        packet.latency += hop_delay
        packet.current = next_hop
        packet.traversed_path.append(next_hop)
        next_node["static_queue"] = min(next_node["queue_capacity"], next_node["static_queue"] + 1)
        if next_hop == packet.destination:
            packet.status = "delivered"
            self.static_delivered += 1
            self.static_completed.append(packet)

    # ------------------------------------------------------------------
    # Scenarios & Discrete-Event SimPy Tick Execution
    # ------------------------------------------------------------------
    def _apply_scenario(self) -> None:
        if self.scenario == "random_failure" and self.tick % 45 == 0:
            edges = [edge for edge in self.graph.edges if not self.graph.edges[edge]["failed"]]
            if len(edges) > 2:
                edge = random.choice(edges)
                self.update_link(edge[0], edge[1], {"failed": True})
        elif self.scenario == "multiple_failures" and self.tick % 35 == 0:
            active = [edge for edge in self.graph.edges if not self.graph.edges[edge]["failed"]]
            if len(active) > 3:
                for edge in random.sample(active, k=min(2, len(active) - 2)):
                    self.update_link(edge[0], edge[1], {"failed": True})
        elif self.scenario == "node_failure" and self.tick % 50 == 0:
            candidates = [
                n
                for n in self.graph.nodes
                if n not in (self.source, self.destination)
                and self.graph.nodes[n].get("status") == "active"
            ]
            if len(candidates) > 2:
                victim = random.choice(candidates)
                self.set_node_status(victim, "failed")
        elif self.scenario == "dynamic" and self.tick % 25 == 0:
            edges = list(self.graph.edges)
            if edges:
                edge = random.choice(edges)
                self.graph.edges[edge]["latency"] = round(random.uniform(4.0, 38.0), 2)
                self.graph.edges[edge]["load"] = round(random.uniform(0.10, 0.92), 3)
                self.add_event(
                    "traffic",
                    f"Dynamic shift on {edge[0]}-{edge[1]}: latency={self.graph.edges[edge]['latency']} ms",
                )

    def _generate_packet_pair(self) -> None:
        nodes = [n for n in self.graph.nodes if self.graph.nodes[n].get("status") != "failed"]
        if len(nodes) < 2:
            return
        source = self.source if self.source in nodes else random.choice(nodes)
        destination = self.destination if self.destination in nodes else random.choice(nodes)
        if destination == source:
            destination = random.choice([n for n in nodes if n != source])

        self.generated_packets += 1
        pid = f"P{self.generated_packets}"
        now_sim = float(self.sim_env.now)
        self.packets.append(Packet(pid, source, destination, now_sim, kind="data"))
        self.static_packets.append(Packet(f"S-{pid}", source, destination, now_sim, kind="static"))

    def _simpy_tick_process(self, movements_out: list[dict[str, Any]]) -> Any:
        """SimPy discrete-event generator advancing packet & ant events within a 10ms window."""
        yield self.sim_env.timeout(2.0)

        # Drain router queues proportional to router processing capacity
        for node_id in self.graph.nodes:
            node = self.graph.nodes[node_id]
            drain = random.randint(2, 5)
            node["queue"] = max(0, node["queue"] - drain)
            static_drain = drain if self.fair_physics else random.randint(1, 3)
            node["static_queue"] = max(0, node["static_queue"] - static_drain)
            node["processing_load"] = min(
                1.0,
                max(0.05, node["queue"] / max(1, node["queue_capacity"]) * 0.85 + random.uniform(0.02, 0.08)),
            )

        # Reconverge OSPF table only after its LSA timer expires
        if self._ospf_dirty_until_tick and self.tick >= self._ospf_dirty_until_tick:
            self._recompute_ospf_table()
            self._ospf_dirty_until_tick = 0

        # Generate identical traffic burst for both AI Swarm and Static OSPF
        burst = max(1, int(1 + self.traffic_intensity * 4))
        if self.scenario in ("high_traffic", "congestion"):
            burst *= 3
        for _ in range(burst):
            if self.generated_packets < self.packet_count_target:
                self._generate_packet_pair()

        yield self.sim_env.timeout(4.0)

        # Step AI Swarm packets
        for packet in list(self.packets):
            if packet.status != "transmitting":
                continue
            current_node = packet.current
            if current_node not in self.graph or self.graph.nodes[current_node].get("status") == "failed":
                packet.status = "dropped"
                self.dropped += 1
                self.completed.append(packet)
                continue

            if current_node == packet.destination:
                packet.status = "delivered"
                self.delivered += 1
                self.completed.append(packet)
                continue

            node = self.graph.nodes[current_node]
            if self.use_red and random.random() < self._aqm_drop_probability(node["queue"], node["queue_capacity"]):
                packet.status = "dropped"
                self.dropped += 1
                self.completed.append(packet)
                continue
            if node["queue"] >= node["queue_capacity"]:
                packet.status = "dropped"
                self.dropped += 1
                self.completed.append(packet)
                continue

            next_hop = self._select_next_hop(packet)
            if not next_hop:
                packet.status = "dropped"
                self.dropped += 1
                self.completed.append(packet)
                continue

            edge = self.graph.edges[current_node, next_hop]
            edge["load"] = min(1.0, edge["load"] + (self.LOAD_STEP if self.fair_physics else 0.03))
            next_node = self.graph.nodes[next_hop]
            if next_node["queue"] >= next_node["queue_capacity"]:
                packet.status = "dropped"
                self.dropped += 1
                self.completed.append(packet)
                continue

            loss_prob = self._loss_prob(edge, edge["load"], ai=True)
            if random.random() < loss_prob:
                packet.status = "dropped"
                self.dropped += 1
                self.completed.append(packet)
                continue

            hop_delay = self._hop_delay_ms(current_node, next_hop, next_node["queue"], edge["load"])
            self._update_q(current_node, packet.destination, next_hop)

            packet.latency += hop_delay
            packet.current = next_hop
            packet.traversed_path.append(next_hop)
            node["packets_forwarded"] += 1
            next_node["queue"] = min(next_node["queue_capacity"], next_node["queue"] + 1)

            movements_out.append(
                {
                    "packet": packet.id,
                    "from": current_node,
                    "to": next_hop,
                    "kind": "data",
                }
            )

            if next_hop == packet.destination:
                packet.status = "delivered"
                self.delivered += 1
                self.completed.append(packet)

        # Step Parallel Static OSPF packets
        for s_pkt in list(self.static_packets):
            self._step_static_packet(s_pkt)

        self.packets = [p for p in self.packets if p.status == "transmitting"]
        self.static_packets = [p for p in self.static_packets if p.status == "transmitting"]

        # Periodic global pheromone evaporation + Forward/Backward Ant swarm exploration
        self._evaporate_pheromones_globally()
        if self.tick % 2 == 0:
            ant_hops = self._launch_forward_ant(self.source, self.destination)
            movements_out.extend(ant_hops[:6])
            # Multi-pair ant exploration across additional router pairs
            if self.multi_pair_ants:
                active_nodes = [
                    n for n in self.graph.nodes if self.graph.nodes[n].get("status") != "failed"
                ]
                if len(active_nodes) >= 3:
                    extra_src = random.choice(active_nodes)
                    extra_dst = self.destination if extra_src != self.destination else random.choice(
                        [n for n in active_nodes if n != extra_src]
                    )
                    self._launch_forward_ant(extra_src, extra_dst)

        yield self.sim_env.timeout(4.0)

    def tick_simulation(self, include_details: bool = True) -> dict[str, Any]:
        self.tick += 1
        self._apply_scenario()

        movements: list[dict[str, Any]] = []
        self.sim_env.process(self._simpy_tick_process(movements))
        self.sim_env.run(until=self.sim_env.now + 10.0)

        if self.delivered >= max(15, int(self.packet_count_target * 0.04)) and self.first_convergence_tick is None:
            self.first_convergence_tick = self.tick

        for edge in self.graph.edges:
            edge_data = self.graph.edges[edge]
            edge_data["load"] = max(0.05, edge_data["load"] * 0.96)
            edge_data["static_load"] = max(0.05, edge_data.get("static_load", 0.08) * 0.96)

        if not include_details:
            return {"tick": self.tick}

        current_vals = self._current_metric_values()
        best_path = self.recommended_path()
        if best_path and len(best_path) >= 2:
            self.decision_history.appendleft(
                {
                    "tick": self.tick,
                    "agent": f"Agent-{best_path[0]}",
                    "next_hop": best_path[1],
                    "path": best_path,
                    "utility": self.compute_path_utility(best_path),
                    "mechanism": f"Mode: {self.routing_mode.upper()} (fair={self.fair_physics})",
                }
            )

        snapshot = {
            "type": "simulation_update",
            "tick": self.tick,
            "sim_time_ms": round(self.sim_env.now, 1),
            "running": self.running,
            "paused": self.paused,
            "generated": self.generated_packets,
            "delivered": self.delivered,
            "dropped": self.dropped,
            "pdr": current_vals["pdr"],
            "loss_rate": current_vals["loss_rate"],
            "latency": current_vals["latency"],
            "throughput": current_vals["throughput"],
            "congestion": current_vals["congestion"],
            "jitter": current_vals["jitter"],
            "convergence": self.first_convergence_tick or 0,
            "recommended_path": best_path,
            "path_utility": self.compute_path_utility(best_path) if len(best_path) >= 2 else 0.0,
            "movements": movements[-28:],
            "topology": self.topology(),
            "agents": self.agents(),
            "comparison": self._baseline_metrics(),
            "bridge": self.bridge_status(),
            "events": list(self.events)[:18],
        }
        return snapshot

    async def run_loop(self) -> None:
        while True:
            await asyncio.sleep(0.45 / max(0.25, self.speed))
            if self.running and not self.paused:
                if self.generated_packets >= self.packet_count_target and not self.packets:
                    self.running = False
                    self.export_ios_configs(persist_to_disk=True)
                    self.add_event("simulation", "Target packet batch completed")
                snapshot = self.tick_simulation()
                if self.tick % 10 == 0:
                    self.export_ios_configs(persist_to_disk=True)
                await self.broadcast(snapshot)

    # ------------------------------------------------------------------
    # State Inspection, Metrics & Packet Tracer IOS Export
    # ------------------------------------------------------------------
    def recommended_path(self) -> list[str]:
        if not self.source or not self.destination or self.source not in self.graph:
            return []
        curr = self.source
        path = [curr]
        visited = {curr}
        while curr != self.destination and len(path) <= len(self.graph.nodes):
            candidates = [
                nb
                for nb in self.graph.neighbors(curr)
                if nb not in visited
                and not self.graph.edges[curr, nb]["failed"]
                and self.graph.nodes[nb].get("status") != "failed"
            ]
            if not candidates:
                break
            if self.destination in candidates:
                path.append(self.destination)
                break
            best_nb = max(
                candidates,
                key=lambda nb: self._candidate_score(curr, self.destination, nb),
            )
            path.append(best_nb)
            visited.add(best_nb)
            curr = best_nb
        return path if path[-1] == self.destination else []

    def all_routing_decisions(self) -> dict[str, dict[str, str]]:
        """Return optimal next-hop per (router -> destination) learned by the AI agents."""
        decisions: dict[str, dict[str, str]] = {}
        for node_id in self.graph.nodes:
            if self.graph.nodes[node_id].get("status") == "failed":
                continue
            decisions[node_id] = {}
            for dest_id in self.graph.nodes:
                if dest_id == node_id:
                    continue
                valid_nbs = [
                    nb
                    for nb in self.graph.neighbors(node_id)
                    if not self.graph.edges[node_id, nb]["failed"]
                    and self.graph.nodes[nb].get("status") != "failed"
                ]
                if not valid_nbs:
                    continue
                if dest_id in valid_nbs:
                    decisions[node_id][dest_id] = dest_id
                else:
                    best = max(
                        valid_nbs,
                        key=lambda nb: self._candidate_score(node_id, dest_id, nb),
                    )
                    decisions[node_id][dest_id] = best
        return decisions

    def export_ios_configs(self, persist_to_disk: bool = False) -> dict[str, dict[str, str]]:
        configs = generate_cisco_ios_configs(self.graph, self.all_routing_decisions())
        if persist_to_disk:
            write_workspace_ios_files(configs)
        return configs

    def record_external_sync(self, channel: str, info: dict[str, Any]) -> dict[str, Any]:
        now = time.time()
        entry = self.external_connections.get(channel)
        if entry is not None:
            entry["last_seen"] = now
            entry["heartbeats"] = int(entry.get("heartbeats", 0)) + 1
            for key, val in info.items():
                if key not in ("last_seen", "heartbeats"):
                    entry[key] = val

        telemetry_links = info.get("link_updates", [])
        if isinstance(telemetry_links, list):
            for item in telemetry_links:
                u, v = item.get("source"), item.get("target")
                if u and v and self.graph.has_edge(u, v):
                    self.update_link(u, v, item)

        metrics = self._current_metric_values()
        cmds = list(self.pending_pt_commands)
        self.pending_pt_commands.clear()
        return {
            "status": "synced",
            "recommended_path": self.recommended_path(),
            "path_utility": self.compute_path_utility(self.recommended_path()),
            "pdr": metrics["pdr"],
            "latency": metrics["latency"],
            "pending_commands": cmds,
        }

    def bridge_status(self) -> dict[str, Any]:
        now = time.time()
        result: dict[str, Any] = {"origin": self.topology_origin, "channels": {}}
        for key, conn in self.external_connections.items():
            last_seen = conn.get("last_seen")
            timeout_window = 300.0 if key == "packet_tracer_probe" else 15.0
            online = bool(last_seen and (now - last_seen) < timeout_window)
            result["channels"][key] = {
                **conn,
                "online": online,
                "seconds_ago": round(now - last_seen, 1) if last_seen else None,
            }
        return result

    def topology(self) -> dict[str, Any]:
        best_path = self.recommended_path()
        best_edges = {
            tuple(sorted((a, b)))
            for a, b in zip(best_path, best_path[1:])
        }
        nodes = []
        for node_id in self.graph.nodes:
            node = self.graph.nodes[node_id]
            nodes.append(
                {
                    "id": node_id,
                    "label": node.get("label", node_id),
                    "x": node.get("x", 0.5),
                    "y": node.get("y", 0.5),
                    "loopback": node.get("loopback", ""),
                    "queue": node["queue"],
                    "queue_capacity": node["queue_capacity"],
                    "processing_load": round(node["processing_load"], 3),
                    "packets_forwarded": node["packets_forwarded"],
                    "status": node["status"],
                    "is_source": node_id == self.source,
                    "is_destination": node_id == self.destination,
                    "on_optimal_path": node_id in best_path,
                    "neighbors": list(self.graph.neighbors(node_id)),
                }
            )
        edges = []
        for source, target, data in self.graph.edges(data=True):
            node_failed = (
                self.graph.nodes[source].get("status") == "failed"
                or self.graph.nodes[target].get("status") == "failed"
            )
            if data["failed"] or node_failed:
                status = "failed"
            elif data["load"] > 0.72 or data["latency"] > 32:
                status = "congested"
            elif data["load"] > 0.45:
                status = "high_load"
            else:
                status = "healthy"
            edges.append(
                {
                    "source": source,
                    "target": target,
                    "source_iface": data.get("source_iface", "Gi0/0"),
                    "target_iface": data.get("target_iface", "Gi0/0"),
                    "source_ip": data.get("source_ip", ""),
                    "target_ip": data.get("target_ip", ""),
                    "subnet": data.get("subnet", ""),
                    "bandwidth": data["bandwidth"],
                    "latency": round(data["latency"], 2),
                    "loss": round(data["loss"], 4),
                    "failed": data["failed"],
                    "load": round(data["load"], 3),
                    "status": status,
                    "optimal": tuple(sorted((source, target))) in best_edges and status != "failed",
                }
            )
        return {
            "nodes": nodes,
            "edges": edges,
            "source": self.source,
            "destination": self.destination,
            "origin": self.topology_origin,
            "recommended_path": best_path,
        }

    def agents(self) -> list[dict[str, Any]]:
        agents = []
        destination = self.destination or ""
        decisions = self.all_routing_decisions()
        for node_id in self.graph.nodes:
            node = self.graph.nodes[node_id]
            q_table = node["q_values"].get(destination, {})
            pheromones = node["pheromones"].get(destination, {})
            next_hop = decisions.get(node_id, {}).get(destination)
            utility = 0.0
            if next_hop and self.graph.has_edge(node_id, next_hop):
                utility = round(self.compute_link_utility(node_id, next_hop), 3)
            if node.get("status") == "failed":
                agent_state = "failed"
            elif self.paused:
                agent_state = "paused"
            elif self.running:
                agent_state = "routing"
            else:
                agent_state = "idle"
            agents.append(
                {
                    "id": f"Agent-{node_id}",
                    "node": node_id,
                    "loopback": node.get("loopback", ""),
                    "state": agent_state,
                    "next_hop": next_hop,
                    "utility": utility,
                    "queue": node["queue"],
                    "pheromones": {key: round(value, 3) for key, value in pheromones.items()},
                    "q_values": {key: round(value, 3) for key, value in q_table.items()},
                    "packets_processed": node["packets_forwarded"],
                }
            )
        return agents

    def _current_metric_values(self) -> dict[str, float]:
        total = max(1, self.delivered + self.dropped)
        delivered = [pkt for pkt in self.completed if pkt.status == "delivered"]
        latencies = [pkt.latency for pkt in delivered]
        avg_latency = sum(latencies) / len(latencies) if latencies else 0.0
        jitter = (
            sum(abs(val - avg_latency) for val in latencies) / len(latencies)
            if latencies
            else 0.0
        )
        congestion = sum(self.graph.nodes[n]["queue"] for n in self.graph.nodes) / max(
            1,
            sum(self.graph.nodes[n]["queue_capacity"] for n in self.graph.nodes),
        )
        return {
            "latency": round(avg_latency, 2),
            "throughput": round(self.delivered / max(1, self.tick), 2),
            "pdr": round(self.delivered / total * 100.0, 2),
            "loss_rate": round(self.dropped / total * 100.0, 2),
            "jitter": round(jitter, 2),
            "congestion": round(congestion * 100.0, 2),
        }

    def _baseline_metrics(self) -> dict[str, dict[str, float]]:
        """
        Return real side-by-side metrics comparing the AI Swarm Agent against the
        parallel Static OSPF/Dijkstra twin network under identical packet arrivals.
        """
        smart = self._current_metric_values()
        static_total = max(1, self.static_delivered + self.static_dropped)
        static_delivered_pkts = [p for p in self.static_completed if p.status == "delivered"]
        static_latencies = [p.latency for p in static_delivered_pkts]

        if static_latencies:
            static_avg_latency = sum(static_latencies) / len(static_latencies)
        else:
            static_avg_latency = self._analytical_ospf_latency()

        static_congestion = sum(
            self.graph.nodes[n].get("static_queue", 0) for n in self.graph.nodes
        ) / max(
            1,
            sum(self.graph.nodes[n]["queue_capacity"] for n in self.graph.nodes),
        )
        has_traffic = (self.static_delivered + self.static_dropped) > 0
        return {
            "smart": {
                "latency": smart["latency"],
                "throughput": smart["throughput"],
                "pdr": smart["pdr"],
                "loss": smart["loss_rate"],
                "congestion": smart["congestion"],
            },
            "static": {
                "latency": round(static_avg_latency, 2),
                "throughput": round(self.static_delivered / max(1, self.tick), 2) if has_traffic else 0.0,
                "pdr": round(self.static_delivered / static_total * 100.0, 2) if has_traffic else 0.0,
                "loss": round(self.static_dropped / static_total * 100.0, 2) if has_traffic else 0.0,
                "congestion": round(static_congestion * 100.0, 2),
            },
        }

    def _analytical_ospf_latency(self) -> float:
        if not self.source or not self.destination or self.source == self.destination:
            return 0.0
        curr = self.source
        visited = {curr}
        total_lat = 0.0
        while curr != self.destination and len(visited) <= len(self.graph.nodes):
            nxt = self._ospf_cached_table.get((curr, self.destination))
            if not nxt or nxt in visited or not self.graph.has_edge(curr, nxt):
                return 0.0
            total_lat += float(self.graph.edges[curr, nxt]["latency"])
            visited.add(nxt)
            curr = nxt
        return round(total_lat, 2) if curr == self.destination else 0.0

    def metrics(self) -> dict[str, Any]:
        vals = self._current_metric_values()
        best_path = self.recommended_path()
        ant_overhead_pct = round(
            (max(1, self.tick // 2) / max(1, self.generated_packets + (self.tick // 2))) * 100.0,
            2,
        ) if self.tick > 0 else 0.0
        return {
            "latency": vals["latency"],
            "throughput": vals["throughput"],
            "pdr": vals["pdr"],
            "loss_rate": vals["loss_rate"],
            "jitter": vals["jitter"],
            "congestion": vals["congestion"],
            "convergence": self.first_convergence_tick or 0,
            "control_overhead": ant_overhead_pct,
            "backtracked_packets": self.backtracked_packets,
            "routing_mode": self.routing_mode,
            "fair_physics": self.fair_physics,
            "use_red": self.use_red,
            "epsilon": self.epsilon,
            "ospf_reconvergence_ticks": self.ospf_reconvergence_ticks,
            "alpha": self.alpha,
            "beta": self.beta,
            "gamma": self.gamma,
            "recommended_path": best_path,
            "path_utility": self.compute_path_utility(best_path) if len(best_path) >= 2 else 0.0,
            "decision_history": list(self.decision_history)[:15],
            "comparison": self._baseline_metrics(),
        }
