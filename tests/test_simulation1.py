from __future__ import annotations

import json
import random
from urllib.parse import quote

from fastapi.testclient import TestClient

from backend.main import app
from backend.pt_bridge import parse_cdp_output, parse_cisco_ios_configs
from backend.simulation import NetworkRoutingSimulator, Packet


def test_topology_creation_and_ip_addressing():
    simulator = NetworkRoutingSimulator()
    assert len(simulator.graph.nodes) == 12
    assert len(simulator.graph.edges) > 0
    topo = simulator.topology()
    assert all(node["loopback"].endswith("/24") for node in topo["nodes"])
    assert all("/30" in edge["subnet"] for edge in topo["edges"])


def test_simpy_clock_and_true_network_latency():
    simulator = NetworkRoutingSimulator()
    simulator.load_preset_topology("cisco_enterprise_wan")
    simulator.configure({
        "packets": 80,
        "traffic_intensity": 0.7,
        "scenario": "normal",
    })
    simulator.start()
    for _ in range(25):
        snapshot = simulator.tick_simulation()

    assert simulator.sim_env.now == 250.0
    assert simulator.generated_packets > 0
    assert simulator.delivered > 0
    assert snapshot["latency"] >= 4.0
    assert 0 <= snapshot["congestion"] <= 100


def test_utility_formula_respects_bandwidth_and_weights():
    simulator = NetworkRoutingSimulator()
    simulator.load_preset_topology("cisco_enterprise_wan")
    u_fast = simulator.compute_link_utility("R1", "R2")
    u_slow = simulator.compute_link_utility("R1", "R3")
    assert u_fast > u_slow

    simulator.configure({"alpha": 1.0, "beta": 0.0, "gamma": 1.0})
    u_no_bw = simulator.compute_link_utility("R1", "R2")
    simulator.configure({"alpha": 1.0, "beta": 2.5, "gamma": 1.0})
    u_with_bw = simulator.compute_link_utility("R1", "R2")
    assert round(u_with_bw - u_no_bw, 3) == 2.5


def test_global_pheromone_evaporation_and_router_crash_rerouting():
    simulator = NetworkRoutingSimulator()
    simulator.load_preset_topology("cisco_enterprise_wan")
    initial_tau = simulator.graph.nodes["R3"]["pheromones"]["R6"]["R5"]
    simulator._evaporate_pheromones_globally()
    after_tau = simulator.graph.nodes["R3"]["pheromones"]["R6"]["R5"]
    assert after_tau < initial_tau

    assert simulator.set_node_status("R2", "failed")
    detour = simulator.recommended_path()
    assert "R2" not in detour
    assert detour[0] == "R1" and detour[-1] == "R6"


def test_parallel_ospf_comparison_is_genuine():
    simulator = NetworkRoutingSimulator()
    simulator.load_preset_topology("cisco_enterprise_wan")
    simulator.configure({
        "packets": 180,
        "traffic_intensity": 0.9,
        "congestion_level": 0.5,
        "scenario": "high_traffic",
    })
    simulator.start()
    for _ in range(30):
        simulator.tick_simulation()

    comp = simulator.metrics()["comparison"]
    assert comp["smart"]["pdr"] > 0
    assert comp["static"]["pdr"] > 0
    assert simulator.static_delivered > 0


def test_seed_reproducibility():
    def run_with_seed(seed_val: int) -> dict[str, float]:
        random.seed(seed_val)
        sim = NetworkRoutingSimulator()
        sim.configure({"seed": seed_val, "packets": 100, "fair_physics": True})
        sim.start()
        for _ in range(25):
            sim.tick_simulation()
        return sim._current_metric_values()

    assert run_with_seed(7) == run_with_seed(7)


def test_fair_physics_loss_formula_symmetry():
    sim = NetworkRoutingSimulator()
    edge = {"loss": 0.02}
    sim.configure({"fair_physics": True, "congestion_level": 0.4})
    assert sim._loss_prob(edge, 0.5, ai=True) == sim._loss_prob(edge, 0.5, ai=False)

    sim.configure({"fair_physics": False, "congestion_level": 0.4})
    assert sim._loss_prob(edge, 0.5, ai=True) < sim._loss_prob(edge, 0.5, ai=False)


def test_backward_ant_reinforcement_and_dead_end_penalty():
    sim = NetworkRoutingSimulator()
    sim.load_preset_topology("cisco_enterprise_wan")
    hops = sim._launch_forward_ant("R1", "R6")
    assert any(h["packet"].startswith("BANT-") for h in hops)

    # Create a dead end by isolating R4->R6 and R5->R6 and launching an ant
    sim.update_link("R4", "R6", {"failed": True})
    sim.update_link("R5", "R6", {"failed": True})
    before = sim.graph.nodes["R1"]["pheromones"]["R6"]["R2"]
    dead_hops = sim._launch_forward_ant("R1", "R6")
    assert not any(h["packet"].startswith("BANT-") for h in dead_hops)
    after = sim.graph.nodes["R1"]["pheromones"]["R6"]["R2"]
    assert after < before


def test_dead_end_packet_backtracking():
    sim = NetworkRoutingSimulator()
    sim.load_preset_topology("cisco_enterprise_wan")
    # Packet at R4 where R4->R6 failed and R2, R5 were already visited
    sim.update_link("R4", "R6", {"failed": True})
    pkt = Packet("P-BT", "R1", "R6", 0.0)
    pkt.current = "R4"
    pkt.traversed_path = ["R1", "R2", "R5", "R4"]

    sim.configure({"enable_backtracking": False})
    assert sim._select_next_hop(pkt) is None

    sim.configure({"enable_backtracking": True})
    next_hop = sim._select_next_hop(pkt)
    assert next_hop in ("R2", "R5")
    assert pkt.backtracks == 1


def test_ablation_modes_and_ospf_delay_configuration():
    sim = NetworkRoutingSimulator()
    for mode in ("aco", "qrouting", "hybrid"):
        sim.configure({"routing_mode": mode, "ospf_reconvergence_ticks": 5, "epsilon": 0.08})
        assert sim.routing_mode == mode
        assert sim.ospf_reconvergence_ticks == 5
        assert sim.epsilon == 0.08
        sim.tick_simulation()


def test_cisco_ios_and_cdp_parsers():
    sample_ios = """
    hostname EdgeR1
    interface Loopback0
     ip address 192.168.10.1 255.255.255.0
    interface GigabitEthernet0/0
     ip address 10.10.12.1 255.255.255.252
     bandwidth 1000000
     no shutdown
    !
    hostname CoreR2
    interface Loopback0
     ip address 192.168.20.1 255.255.255.0
    interface GigabitEthernet0/1
     ip address 10.10.12.2 255.255.255.252
     bandwidth 1000000
     no shutdown
    """
    parsed = parse_cisco_ios_configs(sample_ios)
    assert len(parsed["nodes"]) == 2
    assert len(parsed["edges"]) == 1
    assert parsed["edges"][0]["bandwidth"] == 1000
    assert parsed["edges"][0]["subnet"] == "10.10.12.0/30"

    sample_cdp = """
    R1# show cdp neighbors detail
    Device ID: R2.corp.local
    Interface: GigabitEthernet0/0,  Port ID (outgoing port): GigabitEthernet0/1
    """
    cdp_parsed = parse_cdp_output(sample_cdp)
    assert len(cdp_parsed["nodes"]) == 2
    assert len(cdp_parsed["edges"]) == 1


def test_packet_tracer_bridge_api_endpoints():
    with TestClient(app) as client:
        sync_ws = client.post("/api/pt/sync-workspace")
        assert sync_ws.status_code == 200
        body = sync_ws.json()
        assert body["routers"] == 6
        assert body["links"] == 9

        probe_payload = quote(json.dumps({
            "source_app": "cisco_packet_tracer",
            "agent": "PT-SBC-1",
            "heartbeat": 1,
        }))
        pt_sync = client.get(f"/api/pt/sync?payload={probe_payload}")
        assert pt_sync.status_code == 200
        assert "recommended_path" in pt_sync.json()

        ios_res = client.get("/api/pt/ios-configs")
        assert ios_res.status_code == 200
        r1_routes = ios_res.json()["routers"]["R1"]["ai_routes"]
        assert "ip route 192.168.6.0 255.255.255.0" in r1_routes

        probe_script = client.get("/api/pt/probe-script")
        assert probe_script.status_code == 200
        assert "RealHTTPClient" in probe_script.text
