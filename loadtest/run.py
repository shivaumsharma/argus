"""
Runs the load test and saves data/processed/load_test.json.

Run (with the API up): python loadtest/run.py [--host http://localhost:8000]
Two levels: a steady 100 requests per second, then 16 clients sending as fast as they can.
"""

import argparse
import csv
import json
import os
import platform
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "processed" / "load_test.json"
LEVELS = [("steady", 10, 10), ("flat out", 16, 0)]  # name, users, requests per second per user


def run_level(host: str, users: int, rate: float, seconds: int) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run([sys.executable, "-m", "locust", "-f", str(ROOT / "loadtest" / "locustfile.py"), "--headless",
                        "--host", host, "-u", str(users), "-r", str(users), "-t", f"{seconds}s", "--reset-stats",
                        "--rps-per-user", str(rate), "--csv", str(Path(tmp) / "r"), "--only-summary",
                        "--exit-code-on-error", "0"], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        with open(Path(tmp) / "r_stats.csv", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
    return {(r["Name"] if r["Name"] != "Aggregated" else "all"): {
        "requests": int(r["Request Count"]), "failures": int(r["Failure Count"]),
        "requests_per_second": round(float(r["Requests/s"]), 1),
        "p50_ms": float(r["50%"]), "p95_ms": float(r["95%"]), "p99_ms": float(r["99%"]),
    } for r in rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="http://localhost:8000")
    parser.add_argument("--seconds", type=int, default=25)
    args = parser.parse_args()

    with urllib.request.urlopen(f"{args.host}/ready", timeout=10) as r:
        snapshot = json.load(r)["snapshot"]
    report = {"snapshot_events": snapshot["events"], "seconds_per_level": args.seconds,
              "machine": f"{platform.system()} laptop, {os.cpu_count()} logical CPUs, load generator on the same machine",
              "levels": []}
    for name, users, rate in LEVELS:
        result = run_level(args.host, users, rate, args.seconds)
        report["levels"].append({"name": name, "clients": users, "target_rps": users * rate or None, **result})
        a = result["all"]
        print(f"{name}: {a['requests_per_second']} req/s, p50 {a['p50_ms']} ms, p95 {a['p95_ms']} ms, "
              f"p99 {a['p99_ms']} ms, {a['failures']} failures of {a['requests']}", flush=True)
    OUT.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {OUT}")
    return 1 if any(level["all"]["failures"] for level in report["levels"]) else 0


if __name__ == "__main__":
    sys.exit(main())
