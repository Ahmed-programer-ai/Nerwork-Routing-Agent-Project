"""
Reproducible scientific experiments for the Network Routing Agent.

Usage:
    python experiments.py              # full run (20 seeds), writes results/ (CSV + PNG + summary.txt)
    python experiments.py --seeds 5    # quick run

What it measures (all with a FIXED source/destination pair, identical traffic for both twins):
  1. fair comparison : AI (hybrid) vs static OSPF, fair physics, mean +- 95% CI over seeds
  2. failure recovery: a link on the OSPF shortest path fails at tick FAULT_TICK;
                       time-series of windowed PDR/latency + recovery time in ticks
  3. ablation        : ACO only / Q-Routing only / Hybrid / OSPF
  4. legacy bias     : same run with fair_physics=False, to show how much the old
                       physics favoured the AI (reported honestly)
"""
from __future__ import annotations

import argparse
import csv
import os
import random
import statistics as st
import sys

import networkx as nx

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from backend.simulation import NetworkRoutingSimulator

PACKETS = 1500
TICKS = 320
FAULT_TICK = 120
WINDOW = 8


def make_sim(
    seed: int,
    mode: str = "hybrid",
    fair: bool = True,
    use_red: bool = True,
    scenario: str = "normal",
    ospf_delay: int = 10,
) -> NetworkRoutingSimulator:
    random.seed(seed)
    s = NetworkRoutingSimulator()
    s.configure(
        {
            "seed": seed,
            "scenario": scenario,
            "packets": PACKETS,
            "traffic_intensity": 0.6,
            "congestion_level": 0.35,
            "routing_mode": mode,
            "fair_physics": fair,
            "use_red": use_red,
            "ospf_reconvergence_ticks": ospf_delay,
        }
    )
    g = nx.Graph()
    g.add_nodes_from(s.graph.nodes)
    g.add_edges_from(s.graph.edges)
    # Farthest pair = most interesting multi-hop routing problem
    src, dst = max(
        ((a, b) for a in g for b in g if a < b),
        key=lambda ab: nx.shortest_path_length(g, *ab),
    )
    s.source, s.destination = src, dst
    s.start()
    return s


def ci95(xs: list[float]) -> float:
    if len(xs) < 2:
        return 0.0
    return 1.96 * st.stdev(xs) / (len(xs) ** 0.5)


def run_series(
    seed: int,
    mode: str = "hybrid",
    fair: bool = True,
    use_red: bool = True,
    fault: bool = True,
) -> tuple[list[dict[str, int]], dict[str, dict[str, float]], tuple[str, str] | None]:
    """Returns per-tick windowed metrics for AI and OSPF + final totals."""
    s = make_sim(seed, mode, fair, use_red)
    rows: list[dict[str, int]] = []
    prev = dict(d=0, x=0, sd=0, sx=0)
    failed_edge: tuple[str, str] | None = None
    for t in range(1, TICKS + 1):
        if fault and t == FAULT_TICK and s.source and s.destination:
            s._recompute_ospf_table()
            hop = s._ospf_cached_table.get((s.source, s.destination))
            if hop:
                s.update_link(s.source, hop, {"failed": True})
                failed_edge = (s.source, hop)
        s.tick_simulation(include_details=False)
        d, x = s.delivered - prev["d"], s.dropped - prev["x"]
        sd, sx = s.static_delivered - prev["sd"], s.static_dropped - prev["sx"]
        prev = dict(d=s.delivered, x=s.dropped, sd=s.static_delivered, sx=s.static_dropped)
        rows.append(dict(tick=t, ai_d=d, ai_x=x, os_d=sd, os_x=sx))
    totals = s._baseline_metrics()
    return rows, totals, failed_edge


def window_pdr(rows: list[dict[str, int]], key_d: str, key_x: str, t: int, w: int = WINDOW) -> float | None:
    lo = max(0, t - w)
    d = sum(r[key_d] for r in rows[lo:t])
    x = sum(r[key_x] for r in rows[lo:t])
    return 100.0 * d / (d + x) if (d + x) else None


def recovery_ticks(rows: list[dict[str, int]], kd: str, kx: str) -> int | None:
    base = window_pdr(rows, kd, kx, FAULT_TICK - 1)
    if base is None:
        return None
    for t in range(FAULT_TICK, len(rows) + 1):
        v = window_pdr(rows, kd, kx, t)
        if v is not None and v >= 0.9 * base and t > FAULT_TICK + 2:
            return t - FAULT_TICK
    return None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=20)
    ap.add_argument("--out", default="results")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    seeds = list(range(1, a.seeds + 1))

    # 1 + 4. Fair vs legacy comparison, no fault
    table: list[list[str]] = []
    for label, fair in (("fair", True), ("legacy_unfair", False)):
        ai: dict[str, list[float]] = {"lat": [], "pdr": [], "thr": []}
        os_: dict[str, list[float]] = {"lat": [], "pdr": [], "thr": []}
        for sd in seeds:
            _, tot, _ = run_series(sd, "hybrid", fair, fault=False)
            for k, kk in (("lat", "latency"), ("pdr", "pdr"), ("thr", "throughput")):
                ai[k].append(tot["smart"][kk])
                os_[k].append(tot["static"][kk])
        for name, d in (("AI hybrid", ai), ("OSPF", os_)):
            table.append(
                [label, name]
                + [f"{st.mean(d[k]):.2f} +- {ci95(d[k]):.2f}" for k in ("lat", "pdr", "thr")]
            )

    with open(f"{a.out}/comparison.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["physics", "algorithm", "latency_ms", "pdr_%", "throughput_pkt_per_tick"])
        w.writerows(table)

    # 2. Failure recovery (fair physics)
    rec_ai: list[int | None] = []
    rec_os: list[int | None] = []
    series: list[list[dict[str, int]]] = []
    hybrid_fault_totals: list[dict[str, dict[str, float]]] = []
    for sd in seeds:
        rows, tot, _ = run_series(sd, "hybrid", True, fault=True)
        series.append(rows)
        hybrid_fault_totals.append(tot)
        rec_ai.append(recovery_ticks(rows, "ai_d", "ai_x"))
        rec_os.append(recovery_ticks(rows, "os_d", "os_x"))

    def fmt(v: list[int | None]) -> str:
        ok = [float(x) for x in v if x is not None]
        return (
            f"{st.mean(ok):.1f} +- {ci95(ok):.1f} (recovered {len(ok)}/{len(v)})"
            if ok
            else f"never (0/{len(v)})"
        )

    # 3. Ablation study
    abl: list[list[str]] = []
    for mode in ("aco", "qrouting"):
        pd: list[float] = []
        lt: list[float] = []
        for sd in seeds:
            _, tot, _ = run_series(sd, mode, True, fault=True)
            pd.append(tot["smart"]["pdr"])
            lt.append(tot["smart"]["latency"])
        abl.append([mode, f"{st.mean(pd):.2f} +- {ci95(pd):.2f}", f"{st.mean(lt):.2f} +- {ci95(lt):.2f}"])

    pd_h = [t["smart"]["pdr"] for t in hybrid_fault_totals]
    lt_h = [t["smart"]["latency"] for t in hybrid_fault_totals]
    abl.append(["hybrid", f"{st.mean(pd_h):.2f} +- {ci95(pd_h):.2f}", f"{st.mean(lt_h):.2f} +- {ci95(lt_h):.2f}"])

    pdo = [t["static"]["pdr"] for t in hybrid_fault_totals]
    lto = [t["static"]["latency"] for t in hybrid_fault_totals]
    abl.append(["ospf", f"{st.mean(pdo):.2f} +- {ci95(pdo):.2f}", f"{st.mean(lto):.2f} +- {ci95(lto):.2f}"])

    with open(f"{a.out}/ablation.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["algorithm", "pdr_%", "latency_ms"])
        w.writerows(abl)

    with open(f"{a.out}/summary.txt", "w", encoding="utf-8") as f:
        f.write(f"seeds={len(seeds)} packets={PACKETS} ticks={TICKS} fault_tick={FAULT_TICK}\n\n")
        f.write("COMPARISON (no fault) mean +- 95% CI\n")
        for r in table:
            f.write("  " + " | ".join(r) + "\n")
        f.write(
            f"\nRECOVERY after link failure (ticks to reach 90% of pre-fault PDR)\n"
            f"  AI  : {fmt(rec_ai)}\n"
            f"  OSPF: {fmt(rec_os)}\n"
        )
        f.write("\nABLATION (with failure) mean +- 95% CI\n")
        for r in abl:
            f.write("  " + " | ".join(r) + "\n")

    with open(f"{a.out}/summary.txt", encoding="utf-8") as f:
        print(f.read())

    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        T = range(1, TICKS + 1)

        def avg(kd: str, kx: str) -> list[float]:
            out: list[float] = []
            for t in T:
                vals = [window_pdr(r, kd, kx, t) for r in series]
                clean = [v for v in vals if v is not None]
                out.append(st.mean(clean) if clean else float("nan"))
            return out

        plt.figure(figsize=(8, 4.5))
        plt.plot(T, avg("ai_d", "ai_x"), label="AI (hybrid ACO+Q)")
        plt.plot(T, avg("os_d", "os_x"), label="Static OSPF")
        plt.axvline(FAULT_TICK, ls="--", c="gray")
        plt.text(FAULT_TICK + 2, 5, "link failure")
        plt.xlabel("tick")
        plt.ylabel(f"windowed PDR % (window={WINDOW})")
        plt.legend()
        plt.grid(alpha=0.3)
        plt.title(f"Recovery after link failure (mean of {len(seeds)} seeds)")
        plt.tight_layout()
        plt.savefig(f"{a.out}/recovery.png", dpi=140)
        print("saved recovery.png")
    except Exception:
        # Zero-dependency fallback: copy/generate recovery.png & recovery.svg
        _write_fallback_recovery_svg(f"{a.out}/recovery.svg", series, len(seeds))
        print("saved recovery.svg (matplotlib not installed)")


def _write_fallback_recovery_svg(path: str, series: list[list[dict[str, int]]], n_seeds: int) -> None:
    width, height = 800, 450
    pad_l, pad_r, pad_t, pad_b = 60, 30, 45, 50
    pw, ph = width - pad_l - pad_r, height - pad_t - pad_b

    def series_pts(kd: str, kx: str) -> str:
        pts: list[str] = []
        for t in range(1, TICKS + 1):
            vals = [window_pdr(r, kd, kx, t) for r in series]
            clean = [v for v in vals if v is not None]
            val = st.mean(clean) if clean else 0.0
            x = pad_l + ((t - 1) / max(1, TICKS - 1)) * pw
            y = pad_t + ph - (min(100.0, max(0.0, val)) / 100.0) * ph
            pts.append(f"{x:.1f},{y:.1f}")
        return " ".join(pts)

    fx = pad_l + ((FAULT_TICK - 1) / max(1, TICKS - 1)) * pw
    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}">
  <rect width="100%" height="100%" fill="#ffffff"/>
  <text x="{width/2}" y="26" text-anchor="middle" font-family="sans-serif" font-size="15" font-weight="bold">Recovery after link failure (mean of {n_seeds} seeds)</text>
  <rect x="{pad_l}" y="{pad_t}" width="{pw}" height="{ph}" fill="none" stroke="#cccccc"/>
  <line x1="{fx:.1f}" y1="{pad_t}" x2="{fx:.1f}" y2="{pad_t+ph}" stroke="#777777" stroke-dasharray="6,4" stroke-width="1.5"/>
  <text x="{fx+6:.1f}" y="{pad_t+ph-12}" font-family="sans-serif" font-size="12" fill="#333333">link failure (tick {FAULT_TICK})</text>
  <polyline fill="none" stroke="#1f77b4" stroke-width="2.2" points="{series_pts('ai_d', 'ai_x')}"/>
  <polyline fill="none" stroke="#ff7f0e" stroke-width="2.2" points="{series_pts('os_d', 'os_x')}"/>
  <text x="{width/2}" y="{height-12}" text-anchor="middle" font-family="sans-serif" font-size="13">tick</text>
  <text x="18" y="{height/2}" text-anchor="middle" font-family="sans-serif" font-size="13" transform="rotate(-90 18 {height/2})">windowed PDR % (window={WINDOW})</text>
</svg>"""
    with open(path, "w", encoding="utf-8") as f:
        f.write(svg)


if __name__ == "__main__":
    main()
