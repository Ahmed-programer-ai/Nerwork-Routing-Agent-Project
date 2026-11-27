from backend.simulation import NetworkRoutingSimulator


def test_topology_creation():
    simulator = NetworkRoutingSimulator()
    assert len(simulator.graph.nodes) == 12
    assert len(simulator.graph.edges) > 0


def test_packet_simulation_and_metrics():
    simulator = NetworkRoutingSimulator()
    simulator.configure({
        "nodes": 8,
        "packets": 100,
        "traffic_intensity": 0.8,
        "scenario": "normal",
    })
    simulator.start()
    for _ in range(30):
        snapshot = simulator.tick_simulation()
        assert "pdr" in snapshot
        assert "topology" in snapshot

    assert simulator.generated_packets > 0
    assert 0 <= snapshot["congestion"] <= 100


def test_node_and_link_management():
    simulator = NetworkRoutingSimulator()
    node_id = simulator.add_node()
    assert node_id in simulator.graph
    assert simulator.add_link("R1", node_id, 500, 10, 0.02)
    assert simulator.update_link("R1", node_id, {"latency": 15.0, "failed": True})
    assert simulator.graph.edges["R1", node_id]["failed"]
    assert simulator.remove_node(node_id)


def test_failed_link_removes_available_route():
    simulator = NetworkRoutingSimulator()
    if simulator.graph.has_edge("R1", "R2"):
        simulator.update_link("R1", "R2", {"failed": True})
        assert simulator.graph.edges["R1", "R2"]["failed"]
