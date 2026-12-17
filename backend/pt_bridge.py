from __future__ import annotations

import ipaddress
import json
import re
import time
from pathlib import Path
from typing import Any


WORKSPACE_DIR = Path(__file__).resolve().parent.parent / "packet_tracer_workspace"
CONFIGS_DIR = WORKSPACE_DIR / "configs"
GENERATED_IOS_DIR = WORKSPACE_DIR / "generated_ios_configs"


PRESET_TOPOLOGIES: dict[str, dict[str, Any]] = {
    "cisco_enterprise_wan": {
        "name": "Cisco Enterprise WAN (6 Routers)",
        "description": "Dual-core enterprise topology with Gigabit fiber primary paths and Serial WAN backup links.",
        "source": "R1",
        "destination": "R6",
        "nodes": [
            {"id": "R1", "label": "HQ-Edge-R1", "x": 0.10, "y": 0.50, "loopback": "192.168.1.1/24"},
            {"id": "R2", "label": "Core-North-R2", "x": 0.36, "y": 0.22, "loopback": "192.168.2.1/24"},
            {"id": "R3", "label": "Core-South-R3", "x": 0.36, "y": 0.78, "loopback": "192.168.3.1/24"},
            {"id": "R4", "label": "Dist-East-R4", "x": 0.66, "y": 0.22, "loopback": "192.168.4.1/24"},
            {"id": "R5", "label": "Dist-West-R5", "x": 0.66, "y": 0.78, "loopback": "192.168.5.1/24"},
            {"id": "R6", "label": "Branch-DC-R6", "x": 0.90, "y": 0.50, "loopback": "192.168.6.1/24"},
        ],
        "edges": [
            {
                "source": "R1", "target": "R2",
                "source_iface": "GigabitEthernet0/0", "target_iface": "GigabitEthernet0/0",
                "subnet": "10.0.12.0/30", "source_ip": "10.0.12.1", "target_ip": "10.0.12.2",
                "bandwidth": 1000, "latency": 4.0, "loss": 0.005,
            },
            {
                "source": "R1", "target": "R3",
                "source_iface": "Serial0/0/0", "target_iface": "Serial0/0/0",
                "subnet": "10.0.13.0/30", "source_ip": "10.0.13.1", "target_ip": "10.0.13.2",
                "bandwidth": 150, "latency": 14.0, "loss": 0.015,
            },
            {
                "source": "R2", "target": "R3",
                "source_iface": "GigabitEthernet0/1", "target_iface": "GigabitEthernet0/1",
                "subnet": "10.0.23.0/30", "source_ip": "10.0.23.1", "target_ip": "10.0.23.2",
                "bandwidth": 1000, "latency": 3.0, "loss": 0.004,
            },
            {
                "source": "R2", "target": "R4",
                "source_iface": "GigabitEthernet0/2", "target_iface": "GigabitEthernet0/0",
                "subnet": "10.0.24.0/30", "source_ip": "10.0.24.1", "target_ip": "10.0.24.2",
                "bandwidth": 1000, "latency": 5.0, "loss": 0.006,
            },
            {
                "source": "R2", "target": "R5",
                "source_iface": "Serial0/0/0", "target_iface": "Serial0/0/1",
                "subnet": "10.0.25.0/30", "source_ip": "10.0.25.1", "target_ip": "10.0.25.2",
                "bandwidth": 250, "latency": 11.0, "loss": 0.012,
            },
            {
                "source": "R3", "target": "R5",
                "source_iface": "GigabitEthernet0/0", "target_iface": "GigabitEthernet0/0",
                "subnet": "10.0.35.0/30", "source_ip": "10.0.35.1", "target_ip": "10.0.35.2",
                "bandwidth": 500, "latency": 7.0, "loss": 0.008,
            },
            {
                "source": "R4", "target": "R5",
                "source_iface": "GigabitEthernet0/1", "target_iface": "GigabitEthernet0/1",
                "subnet": "10.0.45.0/30", "source_ip": "10.0.45.1", "target_ip": "10.0.45.2",
                "bandwidth": 1000, "latency": 3.5, "loss": 0.005,
            },
            {
                "source": "R4", "target": "R6",
                "source_iface": "GigabitEthernet0/2", "target_iface": "GigabitEthernet0/0",
                "subnet": "10.0.46.0/30", "source_ip": "10.0.46.1", "target_ip": "10.0.46.2",
                "bandwidth": 1000, "latency": 4.5, "loss": 0.005,
            },
            {
                "source": "R5", "target": "R6",
                "source_iface": "Serial0/0/0", "target_iface": "Serial0/0/0",
                "subnet": "10.0.56.0/30", "source_ip": "10.0.56.1", "target_ip": "10.0.56.2",
                "bandwidth": 300, "latency": 10.0, "loss": 0.010,
            },
        ],
    },
    "isp_dual_ring": {
        "name": "ISP Regional Dual-Ring (8 Routers)",
        "description": "High-resilience regional backbone with high-speed fiber ring and cross-connect links.",
        "source": "R1",
        "destination": "R8",
        "nodes": [
            {"id": "R1", "label": "POP-Cairo-R1", "x": 0.10, "y": 0.35, "loopback": "192.168.1.1/24"},
            {"id": "R2", "label": "POP-Giza-R2", "x": 0.10, "y": 0.70, "loopback": "192.168.2.1/24"},
            {"id": "R3", "label": "POP-Alex-R3", "x": 0.36, "y": 0.18, "loopback": "192.168.3.1/24"},
            {"id": "R4", "label": "POP-Tanta-R4", "x": 0.36, "y": 0.82, "loopback": "192.168.4.1/24"},
            {"id": "R5", "label": "POP-Suez-R5", "x": 0.64, "y": 0.18, "loopback": "192.168.5.1/24"},
            {"id": "R6", "label": "POP-Sinai-R6", "x": 0.64, "y": 0.82, "loopback": "192.168.6.1/24"},
            {"id": "R7", "label": "POP-Luxor-R7", "x": 0.90, "y": 0.35, "loopback": "192.168.7.1/24"},
            {"id": "R8", "label": "POP-Aswan-R8", "x": 0.90, "y": 0.70, "loopback": "192.168.8.1/24"},
        ],
        "edges": [
            {"source": "R1", "target": "R2", "bandwidth": 1000, "latency": 3.0, "loss": 0.004},
            {"source": "R1", "target": "R3", "bandwidth": 1000, "latency": 5.5, "loss": 0.006},
            {"source": "R2", "target": "R4", "bandwidth": 500, "latency": 7.0, "loss": 0.008},
            {"source": "R3", "target": "R4", "bandwidth": 500, "latency": 6.0, "loss": 0.007},
            {"source": "R3", "target": "R5", "bandwidth": 1000, "latency": 6.5, "loss": 0.005},
            {"source": "R4", "target": "R6", "bandwidth": 300, "latency": 12.0, "loss": 0.014},
            {"source": "R3", "target": "R6", "bandwidth": 500, "latency": 9.0, "loss": 0.010},
            {"source": "R5", "target": "R6", "bandwidth": 1000, "latency": 4.5, "loss": 0.005},
            {"source": "R5", "target": "R7", "bandwidth": 1000, "latency": 7.5, "loss": 0.006},
            {"source": "R6", "target": "R8", "bandwidth": 500, "latency": 9.5, "loss": 0.009},
            {"source": "R7", "target": "R8", "bandwidth": 1000, "latency": 4.0, "loss": 0.004},
        ],
    },
}


def _infer_bandwidth_mbps(iface_name: str, bw_kbps: int | None) -> int:
    if bw_kbps is not None and bw_kbps > 0:
        return max(10, int(round(bw_kbps / 1000.0)))
    lower = iface_name.lower()
    if "tengig" in lower or lower.startswith("te"):
        return 10000
    if "gig" in lower or lower.startswith("gi"):
        return 1000
    if "fast" in lower or lower.startswith("fa"):
        return 100
    if "serial" in lower or lower.startswith("se") or lower.startswith("s0"):
        return 150
    return 500


def _infer_latency_ms(iface_name: str, delay_tens_of_us: int | None) -> float:
    if delay_tens_of_us is not None and delay_tens_of_us > 0:
        # Cisco IOS `delay` command is in tens of microseconds
        ms = (delay_tens_of_us * 10.0) / 1000.0
        return round(max(1.0, min(150.0, ms * 4.0)), 2)
    lower = iface_name.lower()
    if "gig" in lower or lower.startswith("gi"):
        return 4.5
    if "fast" in lower or lower.startswith("fa"):
        return 8.0
    if "serial" in lower or lower.startswith("se") or lower.startswith("s0"):
        return 15.0
    return 6.0


def parse_cisco_ios_configs(raw_text_or_files: str | list[dict[str, str]]) -> dict[str, Any]:
    """
    Parse one or multiple Cisco IOS `show running-config` / startup-config blocks.
    Automatically matches IPv4 subnets across router interfaces to reconstruct
    the exact L3 topology, link bandwidths, delays, and interface shutdown states.
    """
    blocks: list[str] = []
    if isinstance(raw_text_or_files, list):
        for item in raw_text_or_files:
            if item.get("content"):
                blocks.append(item["content"])
    else:
        # Split combined text whenever a new `hostname <X>` router config starts
        chunks = re.split(r"(?m)(?=^\s*hostname\s+\S+)", raw_text_or_files)
        blocks = [chunk for chunk in chunks if "hostname" in chunk.lower()]
        if not blocks and raw_text_or_files.strip():
            blocks = [raw_text_or_files]

    routers: dict[str, dict[str, Any]] = {}
    subnet_map: dict[str, list[dict[str, Any]]] = {}

    for index, block in enumerate(blocks):
        host_match = re.search(r"(?im)^\s*hostname\s+([A-Za-z0-9_\-]+)", block)
        router_id = host_match.group(1) if host_match else f"R{index + 1}"
        router_entry = routers.setdefault(
            router_id,
            {
                "id": router_id,
                "label": router_id,
                "loopback": f"192.168.{len(routers) + 1}.1/24",
                "interfaces": [],
            },
        )

        # Split interface stanzas
        iface_matches = re.finditer(
            r"(?ims)^\s*interface\s+([^\r\n]+)\r?\n(.*?)(?=^\s*interface\s+|^\s*router\s+|^\s*ip\s+route|^\s*line\s+|^\s*end\b|\Z)",
            block,
        )
        for iface_match in iface_matches:
            iface_name = iface_match.group(1).strip()
            stanza = iface_match.group(2)

            ip_match = re.search(
                r"(?im)^\s*ip\s+address\s+(\d+\.\d+\.\d+\.\d+)\s+(\d+\.\d+\.\d+\.\d+)",
                stanza,
            )
            bw_match = re.search(r"(?im)^\s*bandwidth\s+(\d+)", stanza)
            delay_match = re.search(r"(?im)^\s*delay\s+(\d+)", stanza)
            has_shutdown = bool(re.search(r"(?im)^\s*shutdown\b", stanza))
            has_no_shutdown = bool(re.search(r"(?im)^\s*no\s+shutdown\b", stanza))
            is_shutdown = has_shutdown and not has_no_shutdown

            if not ip_match:
                continue

            ip_str, mask_str = ip_match.group(1), ip_match.group(2)
            try:
                ip_iface = ipaddress.IPv4Interface(f"{ip_str}/{mask_str}")
            except ValueError:
                continue

            if iface_name.lower().startswith("loopback") or iface_name.lower().startswith("lo"):
                router_entry["loopback"] = str(ip_iface)
                continue

            bw_kbps = int(bw_match.group(1)) if bw_match else None
            delay_val = int(delay_match.group(1)) if delay_match else None

            iface_info = {
                "router": router_id,
                "iface": iface_name,
                "ip": str(ip_iface.ip),
                "network": str(ip_iface.network),
                "prefixlen": ip_iface.network.prefixlen,
                "bandwidth": _infer_bandwidth_mbps(iface_name, bw_kbps),
                "latency": _infer_latency_ms(iface_name, delay_val),
                "shutdown": is_shutdown,
            }
            router_entry["interfaces"].append(iface_info)
            subnet_map.setdefault(str(ip_iface.network), []).append(iface_info)

    edges: list[dict[str, Any]] = []
    seen_pairs: set[tuple[str, str]] = set()
    for subnet, endpoints in subnet_map.items():
        if len(endpoints) < 2:
            continue
        for i in range(len(endpoints)):
            for j in range(i + 1, len(endpoints)):
                ep_a = endpoints[i]
                ep_b = endpoints[j]
                if ep_a["router"] == ep_b["router"]:
                    continue
                pair = tuple(sorted((ep_a["router"], ep_b["router"])))
                if pair in seen_pairs:
                    continue
                seen_pairs.add(pair)
                edges.append(
                    {
                        "source": ep_a["router"],
                        "target": ep_b["router"],
                        "source_iface": ep_a["iface"],
                        "target_iface": ep_b["iface"],
                        "source_ip": ep_a["ip"],
                        "target_ip": ep_b["ip"],
                        "subnet": subnet,
                        "bandwidth": min(ep_a["bandwidth"], ep_b["bandwidth"]),
                        "latency": round((ep_a["latency"] + ep_b["latency"]) / 2.0, 2),
                        "loss": 0.008 if min(ep_a["bandwidth"], ep_b["bandwidth"]) >= 500 else 0.015,
                        "failed": ep_a["shutdown"] or ep_b["shutdown"],
                    }
                )

    nodes_list = list(routers.values())
    return {
        "nodes": nodes_list,
        "edges": edges,
        "source": nodes_list[0]["id"] if nodes_list else None,
        "destination": nodes_list[-1]["id"] if len(nodes_list) > 1 else (nodes_list[0]["id"] if nodes_list else None),
    }


def parse_cdp_output(raw_cdp_text: str) -> dict[str, Any]:
    """
    Parse Cisco IOS `show cdp neighbors detail` or `show cdp neighbors` output
    collected from one or multiple Packet Tracer routers (e.g. `R1# show cdp neighbors detail`).
    """
    nodes: dict[str, dict[str, Any]] = {}
    edges: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    current_router = "R1"
    lines = raw_cdp_text.splitlines()
    active_neighbor: str | None = None
    local_iface = "GigabitEthernet0/0"
    remote_iface = "GigabitEthernet0/0"

    for line in lines:
        prompt_match = re.match(r"^\s*([A-Za-z0-9_\-]+)\s*[#>]\s*show\s+cdp", line, re.IGNORECASE)
        if prompt_match:
            current_router = prompt_match.group(1)
            nodes.setdefault(current_router, {"id": current_router, "label": current_router})
            continue

        dev_match = re.search(r"Device\s+ID\s*:\s*([A-Za-z0-9_\-\.]+)", line, re.IGNORECASE)
        if dev_match:
            active_neighbor = dev_match.group(1).split(".")[0]
            nodes.setdefault(current_router, {"id": current_router, "label": current_router})
            nodes.setdefault(active_neighbor, {"id": active_neighbor, "label": active_neighbor})
            continue

        iface_match = re.search(
            r"Interface\s*:\s*([^,]+),\s*Port\s+ID.*?:\s*(\S+)",
            line,
            re.IGNORECASE,
        )
        if iface_match and active_neighbor:
            local_iface = iface_match.group(1).strip()
            remote_iface = iface_match.group(2).strip()
            pair = tuple(sorted((current_router, active_neighbor)))
            if pair not in seen and current_router != active_neighbor:
                seen.add(pair)
                bw = min(_infer_bandwidth_mbps(local_iface, None), _infer_bandwidth_mbps(remote_iface, None))
                lat = _infer_latency_ms(local_iface, None)
                edges.append(
                    {
                        "source": current_router,
                        "target": active_neighbor,
                        "source_iface": local_iface,
                        "target_iface": remote_iface,
                        "bandwidth": bw,
                        "latency": lat,
                        "loss": 0.008 if bw >= 500 else 0.015,
                        "failed": False,
                    }
                )
            active_neighbor = None

    node_list = list(nodes.values())
    return {
        "nodes": node_list,
        "edges": edges,
        "source": node_list[0]["id"] if node_list else None,
        "destination": node_list[-1]["id"] if len(node_list) > 1 else None,
    }


def generate_cisco_ios_configs(graph: Any, routing_decisions: dict[str, dict[str, str]]) -> dict[str, dict[str, str]]:
    """
    Generate both:
      1. `full_setup`: Complete Cisco IOS interface & IP configuration for Packet Tracer routers.
      2. `ai_routes`: Dynamic static-route table (`ip route ...`) computed by the AI Agent
         mapping each destination router's LAN (`Loopback0`) subnet to the optimal next-hop IP.
    """
    configs: dict[str, dict[str, str]] = {}
    nodes = list(graph.nodes)

    for idx, node_id in enumerate(nodes, start=1):
        node_data = graph.nodes[node_id]
        loopback_cidr = node_data.get("loopback", f"192.168.{idx}.1/24")
        try:
            lo_iface = ipaddress.IPv4Interface(loopback_cidr)
        except ValueError:
            lo_iface = ipaddress.IPv4Interface(f"192.168.{idx}.1/24")

        setup_lines = [
            "enable",
            "configure terminal",
            f"hostname {node_id}",
            "no ip domain-lookup",
            "!",
            "interface Loopback0",
            f" description LAN-Segment-{node_id}",
            f" ip address {lo_iface.ip} {lo_iface.netmask}",
            " no shutdown",
            "!",
        ]

        for neighbor in graph.neighbors(node_id):
            edge = graph.edges[node_id, neighbor]
            if edge.get("source_node") == node_id:
                iface_name = edge.get("source_iface", "GigabitEthernet0/0")
                local_ip = edge.get("source_ip", "10.0.0.1")
            else:
                iface_name = edge.get("target_iface", "GigabitEthernet0/0")
                local_ip = edge.get("target_ip", "10.0.0.2")
            subnet_str = edge.get("subnet", "10.0.0.0/30")
            try:
                net_obj = ipaddress.IPv4Network(subnet_str, strict=False)
                mask_str = str(net_obj.netmask)
            except ValueError:
                mask_str = "255.255.255.252"
            bw_kbps = int(edge.get("bandwidth", 500)) * 1000
            setup_lines.extend(
                [
                    f"interface {iface_name}",
                    f" description Link-to-{neighbor}",
                    f" ip address {local_ip} {mask_str}",
                    f" bandwidth {bw_kbps}",
                    " shutdown" if edge.get("failed") or node_data.get("status") == "failed" else " no shutdown",
                    "!",
                ]
            )
        setup_lines.extend(["end", "write memory"])

        route_lines = [
            f"! --- AI Swarm Agent Optimal Routes for {node_id} ---",
            "enable",
            "configure terminal",
        ]
        node_routes = routing_decisions.get(node_id, {})
        for dest_id, next_hop_id in sorted(node_routes.items()):
            if dest_id == node_id or not next_hop_id or not graph.has_edge(node_id, next_hop_id):
                continue
            dest_lo = graph.nodes[dest_id].get("loopback", "192.168.99.1/24")
            try:
                dest_net = ipaddress.IPv4Interface(dest_lo).network
            except ValueError:
                continue
            edge = graph.edges[node_id, next_hop_id]
            next_hop_ip = (
                edge.get("target_ip")
                if edge.get("source_node") == node_id
                else edge.get("source_ip")
            )
            if next_hop_ip:
                route_lines.append(
                    f"ip route {dest_net.network_address} {dest_net.netmask} {next_hop_ip} 1"
                )
        route_lines.extend(["end", "write memory"])

        configs[node_id] = {
            "full_setup": "\n".join(setup_lines),
            "ai_routes": "\n".join(route_lines),
        }

    return configs


def write_workspace_ios_files(configs: dict[str, dict[str, str]]) -> str:
    """Persist generated Cisco IOS configs to `packet_tracer_workspace/generated_ios_configs/`."""
    GENERATED_IOS_DIR.mkdir(parents=True, exist_ok=True)
    for router_id, data in configs.items():
        (GENERATED_IOS_DIR / f"{router_id}_full_setup.cfg").write_text(
            data["full_setup"] + "\n", encoding="utf-8"
        )
        (GENERATED_IOS_DIR / f"{router_id}_ai_routes.ios").write_text(
            data["ai_routes"] + "\n", encoding="utf-8"
        )
    return str(GENERATED_IOS_DIR)


def ensure_sample_workspace_configs() -> None:
    """Populate `packet_tracer_workspace/configs/` with ready Cisco IOS `.cfg` router files if empty."""
    CONFIGS_DIR.mkdir(parents=True, exist_ok=True)
    GENERATED_IOS_DIR.mkdir(parents=True, exist_ok=True)
    existing = list(CONFIGS_DIR.glob("*.cfg"))
    if existing:
        return

    preset = PRESET_TOPOLOGIES["cisco_enterprise_wan"]
    # Build clean Cisco IOS running-config files for R1..R6
    node_ifaces: dict[str, list[str]] = {n["id"]: [] for n in preset["nodes"]}
    for edge in preset["edges"]:
        net = ipaddress.IPv4Network(edge["subnet"], strict=False)
        bw_kbps = int(edge["bandwidth"]) * 1000
        delay_tens_us = max(10, int(edge["latency"] * 25))
        node_ifaces[edge["source"]].extend(
            [
                f"interface {edge['source_iface']}",
                f" description WAN-Link-to-{edge['target']}",
                f" ip address {edge['source_ip']} {net.netmask}",
                f" bandwidth {bw_kbps}",
                f" delay {delay_tens_us}",
                " no shutdown",
                "!",
            ]
        )
        node_ifaces[edge["target"]].extend(
            [
                f"interface {edge['target_iface']}",
                f" description WAN-Link-to-{edge['source']}",
                f" ip address {edge['target_ip']} {net.netmask}",
                f" bandwidth {bw_kbps}",
                f" delay {delay_tens_us}",
                " no shutdown",
                "!",
            ]
        )

    for node in preset["nodes"]:
        rid = node["id"]
        lo = ipaddress.IPv4Interface(node["loopback"])
        lines = [
            "version 15.1",
            f"hostname {rid}",
            "!",
            "interface Loopback0",
            f" description {node['label']}-LAN",
            f" ip address {lo.ip} {lo.netmask}",
            " no shutdown",
            "!",
            *node_ifaces[rid],
            "router ospf 1",
            " network 10.0.0.0 0.0.255.255 area 0",
            " network 192.168.0.0 0.0.255.255 area 0",
            "!",
            "end",
        ]
        (CONFIGS_DIR / f"{rid}.cfg").write_text("\n".join(lines) + "\n", encoding="utf-8")


def generate_pt_sbc_python_script(server_url: str = "http://127.0.0.1:8000") -> str:
    """
    Generate a genuine Cisco Packet Tracer Python script (`Empty - Python`)
    that runs inside a `Server-PT`, `PC-PT`, or `SBC-PT` node in Packet Tracer
    using Cisco's built-in `realhttp` (`RealHTTPClient`) module.
    """
    return f'''# ============================================================================
# Cisco Packet Tracer Live Telemetry & AI Routing Agent Probe
# How to run inside Cisco Packet Tracer (8.x / 7.2+):
#   1. Place a Server-PT, PC-PT, or SBC-PT in your Packet Tracer workspace.
#   2. Open Device -> Programming Tab -> New -> "Empty - Python" -> main.py
#   3. Paste this script and click "Run".
#   4. Ensure the AI Routing Server is running at {server_url}
# ============================================================================

from realhttp import *
from time import *
import json

SERVER_URL = "{server_url}"
AGENT_NAME = "PacketTracer-SBC-Probe"
http = RealHTTPClient()
tick_counter = 0


def urlencode_ascii(text):
    safe = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_.~"
    out = []
    for ch in text:
        if ch in safe:
            out.append(ch)
        else:
            out.append("%" + ("%02X" % ord(ch)))
    return "".join(out)


def on_http_done(status, response_text):
    if status == 200 and response_text:
        try:
            data = json.loads(response_text)
            best_path = " -> ".join(data.get("recommended_path", []))
            pdr = data.get("pdr", 0)
            lat = data.get("latency", 0)
            print("[AI Control Plane] Optimal Path: " + best_path +
                  " | Latency: " + str(lat) + " ms | PDR: " + str(pdr) + "%")
            commands = data.get("pending_commands", [])
            for cmd in commands:
                print("[IOS Action] Apply on " + cmd.get("router", "") + ": " + cmd.get("cli", ""))
        except Exception as err:
            print("[AI Control Plane] Sync OK")
    else:
        print("[Warn] Cannot reach AI Server (" + str(status) + ") at " + SERVER_URL)


http.onDone(on_http_done)


def main():
    global tick_counter
    print("=== Starting Cisco Packet Tracer <-> AI Routing Live Bridge ===")
    while True:
        tick_counter += 1
        client = RealHTTPClient()
        client.onDone(on_http_done)
        payload = json.dumps({{
            "source_app": "cisco_packet_tracer",
            "agent": AGENT_NAME,
            "heartbeat": tick_counter,
            "timestamp": time()
        }})
        url = SERVER_URL + "/api/pt/sync?payload=" + urlencode_ascii(payload)
        client.get(url)
        delay(2000)


if __name__ == "__main__":
    main()
'''
