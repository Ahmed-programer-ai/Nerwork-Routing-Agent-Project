# ============================================================================
# Cisco Packet Tracer Live Telemetry & AI Routing Agent Probe
# How to run inside Cisco Packet Tracer (8.x / 7.2+):
#   1. Place a Server-PT, PC-PT, or SBC-PT in your Packet Tracer workspace.
#   2. Open Device -> Programming Tab -> New -> "Empty - Python" -> main.py
#   3. Paste this script and click "Run".
#   4. Ensure the AI Routing Server is running at http://127.0.0.1:8000
# ============================================================================

from realhttp import *
from time import *
import json

SERVER_URL = "http://127.0.0.1:8000"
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
        payload = json.dumps({
            "source_app": "cisco_packet_tracer",
            "agent": AGENT_NAME,
            "heartbeat": tick_counter,
            "timestamp": time()
        })
        url = SERVER_URL + "/api/pt/sync?payload=" + urlencode_ascii(payload)
        client.get(url)
        delay(2000)


if __name__ == "__main__":
    main()
