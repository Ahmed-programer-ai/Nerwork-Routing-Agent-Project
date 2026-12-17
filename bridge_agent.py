from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


ROOT_DIR = Path(__file__).resolve().parent
DEFAULT_WATCH_DIR = ROOT_DIR / "packet_tracer_workspace" / "configs"
DEFAULT_OUT_DIR = ROOT_DIR / "packet_tracer_workspace" / "generated_ios_configs"


def http_json(url: str, method: str = "GET", payload: dict[str, Any] | None = None) -> dict[str, Any]:
    data_bytes = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data_bytes is not None else {}
    req = urllib.request.Request(url, data=data_bytes, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=5.0) as resp:
        return json.loads(resp.read().decode("utf-8"))


def scan_config_files(watch_dir: Path) -> tuple[str, list[dict[str, str]]]:
    watch_dir.mkdir(parents=True, exist_ok=True)
    files_payload: list[dict[str, str]] = []
    digest = hashlib.sha256()
    for ext in ("*.cfg", "*.ios", "*.txt"):
        for file_path in sorted(watch_dir.glob(ext)):
            raw = file_path.read_text(encoding="utf-8", errors="ignore")
            digest.update(file_path.name.encode("utf-8"))
            digest.update(raw.encode("utf-8"))
            files_payload.append({"filename": file_path.name, "content": raw})
    return digest.hexdigest(), files_payload


def probe_host_ping_ms(ip_addr: str) -> float | None:
    """Optional real OS ICMP ping probe when connecting to GNS3 / Loopback / PT Multiuser tap."""
    try:
        cmd = (
            ["ping", "-n", "1", "-w", "350", ip_addr]
            if sys.platform.startswith("win")
            else ["ping", "-c", "1", "-W", "1", ip_addr]
        )
        completed = subprocess.run(cmd, capture_output=True, text=True, timeout=1.0)
        if completed.returncode != 0:
            return None
        for token in completed.stdout.replace("<", "=").split():
            if token.lower().startswith("time="):
                num = token.split("=", 1)[1].lower().replace("ms", "")
                return max(0.5, float(num))
    except Exception:
        return None
    return None


def push_topology(server_url: str, files_payload: list[dict[str, str]]) -> dict[str, Any]:
    return http_json(
        f"{server_url}/api/pt/import",
        method="POST",
        payload={
            "mode": "ios",
            "files": files_payload,
            "origin": "bridge_agent",
        },
    )


def pull_and_write_ios_routes(server_url: str, out_dir: Path) -> list[str]:
    res = http_json(f"{server_url}/api/pt/ios-configs", method="GET")
    out_dir.mkdir(parents=True, exist_ok=True)
    routers = res.get("routers", {})
    for router_id, blocks in routers.items():
        (out_dir / f"{router_id}_ai_routes.ios").write_text(
            blocks.get("ai_routes", "") + "\n", encoding="utf-8"
        )
        (out_dir / f"{router_id}_full_setup.cfg").write_text(
            blocks.get("full_setup", "") + "\n", encoding="utf-8"
        )
    return res.get("recommended_path", [])


def run_bridge(
    server_url: str,
    watch_dir: Path,
    out_dir: Path,
    interval: float = 2.5,
    once: bool = False,
    auto_start_sim: bool = False,
    ping_target: str | None = None,
) -> int:
    server_url = server_url.rstrip("/")
    print("=" * 70)
    print("  External Cisco Packet Tracer <-> AI Routing Bridge Agent")
    print(f"  Control Plane Server : {server_url}")
    print(f"  Watching IOS Configs : {watch_dir}")
    print(f"  Generated IOS Output : {out_dir}")
    print("=" * 70)

    last_hash = ""
    last_path: list[str] = []

    while True:
        try:
            current_hash, files_payload = scan_config_files(watch_dir)
            if files_payload and current_hash != last_hash:
                result = push_topology(server_url, files_payload)
                last_hash = current_hash
                print(
                    f"[Topology Sync] Loaded {len(files_payload)} Cisco IOS files -> "
                    f"{result.get('routers')} routers, {result.get('links')} links pushed to AI Server"
                )
                if auto_start_sim:
                    http_json(f"{server_url}/api/simulation/start", method="POST", payload={})
                    print("[Simulation] Triggered live SimPy routing simulation on server")

            telemetry: dict[str, Any] = {
                "source_app": "bridge_agent",
                "watched_dir": str(watch_dir),
                "synced_routers": len(files_payload),
                "timestamp": time.time(),
            }
            if ping_target:
                rtt = probe_host_ping_ms(ping_target)
                if rtt is not None:
                    telemetry["live_icmp_rtt_ms"] = rtt

            sync_resp = http_json(f"{server_url}/api/pt/sync", method="POST", payload=telemetry)
            rec_path = sync_resp.get("recommended_path", [])
            if rec_path != last_path:
                pull_and_write_ios_routes(server_url, out_dir)
                last_path = rec_path
                route_str = " -> ".join(rec_path) if rec_path else "N/A"
                print(
                    f"[AI Route Update] Optimal Path: {route_str} | "
                    f"Utility: {sync_resp.get('path_utility', 0)} | "
                    f"Latency: {sync_resp.get('latency', 0)} ms | PDR: {sync_resp.get('pdr', 0)}%"
                )

            for cmd in sync_resp.get("pending_commands", []):
                print(f"[Fault/IOS Event] Router {cmd.get('router')}: {cmd.get('cli')}")

            if once:
                return 0
        except urllib.error.URLError as err:
            print(f"[Waiting] Cannot reach AI Server at {server_url} ({err.reason}). Retrying...")
            if once:
                return 1
        except KeyboardInterrupt:
            print("\n[Bridge Agent] Stopped cleanly.")
            return 0
        except Exception as exc:
            print(f"[Error] {exc}")
            if once:
                return 1

        time.sleep(interval)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="External Cisco Packet Tracer & IOS Topology Bridge Agent"
    )
    parser.add_argument("--server", default="http://127.0.0.1:8000", help="AI Control Plane URL")
    parser.add_argument("--watch", default=str(DEFAULT_WATCH_DIR), help="Folder containing router .cfg files")
    parser.add_argument("--out", default=str(DEFAULT_OUT_DIR), help="Folder for AI-generated Cisco IOS routes")
    parser.add_argument("--interval", type=float, default=2.5, help="Sync interval in seconds")
    parser.add_argument("--once", action="store_true", help="Run a single sync cycle and exit")
    parser.add_argument("--start-sim", action="store_true", help="Auto-start simulation after topology upload")
    parser.add_argument("--ping", default=None, help="Optional live IP host to measure real ICMP RTT")
    args = parser.parse_args()
    raise SystemExit(
        run_bridge(
            server_url=args.server,
            watch_dir=Path(args.watch),
            out_dir=Path(args.out),
            interval=args.interval,
            once=args.once,
            auto_start_sim=args.start_sim,
            ping_target=args.ping,
        )
    )


if __name__ == "__main__":
    main()
