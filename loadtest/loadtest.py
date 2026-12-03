"""Load test for the deployed /ask endpoint. Standard library only.

Sends a fixed number of POST /ask requests at each concurrency level and
records status codes, client-side latency percentiles and throughput. Every
request is counted; the script refuses to start if the cumulative total
(kept in loadtest/request-ledger.txt) would exceed MAX_TOTAL_REQUESTS, and
no request is ever retried.

Usage:
    python loadtest/loadtest.py                 # default levels
    python loadtest/loadtest.py --levels 1:3    # concurrency:requests pairs
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

URL = "https://hrag-api-kt56pse6fa-lz.a.run.app"
MAX_TOTAL_REQUESTS = 1000  # hard cost cap across every run, debugging included (raised from 600 for the post-fix re-measurement)
MAX_CONCURRENCY = 40
MAX_REQUESTS_PER_LEVEL = 300
MAX_LEVELS = 5
REQUEST_TIMEOUT_S = 60
DEFAULT_LEVELS = [(1, 20), (10, 100), (40, 200)]

HERE = Path(__file__).resolve().parent
LEDGER = HERE / "request-ledger.txt"
GOLDEN = HERE.parent / "eval" / "golden.jsonl"


def ledger_total() -> int:
    if not LEDGER.exists():
        return 0
    total = 0
    for line in LEDGER.read_text().splitlines():
        parts = line.split()
        if parts and parts[0].isdigit():
            total += int(parts[0])
    return total


def questions() -> list[str]:
    lines = GOLDEN.read_text(encoding="utf-8").splitlines()
    qs = [json.loads(line)["question"] for line in lines if line.strip()]
    if not qs:
        raise SystemExit("no golden questions found")
    return qs


def one_request(question: str) -> dict:
    body = json.dumps({"question": question, "channel": "loadtest", "language": "en"}).encode()
    req = urllib.request.Request(
        URL + "/ask", data=body, headers={"Content-Type": "application/json"}, method="POST"
    )
    start = time.perf_counter()
    server_total_ms = None
    try:
        with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT_S) as resp:
            status = resp.status
            payload = json.loads(resp.read())
            server_total_ms = payload.get("latency_ms", {}).get("total")
    except urllib.error.HTTPError as e:
        status = e.code
    except Exception as e:  # timeout, connection reset: recorded, never retried
        return {"status": -1, "ms": (time.perf_counter() - start) * 1000, "err": type(e).__name__}
    return {"status": status, "ms": (time.perf_counter() - start) * 1000, "server_total_ms": server_total_ms}


def pct(sorted_vals: list[float], p: float) -> float:
    idx = min(len(sorted_vals) - 1, max(0, round(p * (len(sorted_vals) - 1))))
    return sorted_vals[idx]


def run_level(concurrency: int, n: int, qs: list[str]) -> dict:
    started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    inputs = [qs[i % len(qs)] for i in range(n)]
    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        results = list(pool.map(one_request, inputs))
    wall = time.perf_counter() - t0
    ended_at = datetime.now(timezone.utc).isoformat(timespec="seconds")

    ok = [r for r in results if r["status"] == 200]
    errors: dict[str, int] = {}
    for r in results:
        if r["status"] != 200:
            key = str(r["status"]) if r["status"] != -1 else "client:" + r.get("err", "error")
            errors[key] = errors.get(key, 0) + 1
    lat = sorted(r["ms"] for r in ok)
    srv = [r["server_total_ms"] for r in ok if r.get("server_total_ms") is not None]
    return {
        "concurrency": concurrency,
        "requests_sent": len(results),
        "successes": len(ok),
        "errors_by_status": errors,
        "p50_ms": round(pct(lat, 0.5)) if lat else None,
        "p95_ms": round(pct(lat, 0.95)) if lat else None,
        "max_ms": round(lat[-1]) if lat else None,
        "min_ms": round(lat[0]) if lat else None,
        "server_total_p50_ms": round(statistics.median(srv)) if srv else None,
        "wall_s": round(wall, 2),
        "throughput_rps": round(len(results) / wall, 2),
        "started_at_utc": started_at,
        "ended_at_utc": ended_at,
    }


def parse_levels(spec: str | None) -> list[tuple[int, int]]:
    if not spec:
        return DEFAULT_LEVELS
    levels = []
    for part in spec.split(",")[:MAX_LEVELS]:
        c, n = part.split(":")
        levels.append((int(c), int(n)))
    return levels


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--levels", help="comma list of concurrency:requests, e.g. 1:20,10:100")
    ap.add_argument("--out", help="write JSON results to this path")
    args = ap.parse_args()

    levels = parse_levels(args.levels)
    for c, n in levels:
        if not (1 <= c <= MAX_CONCURRENCY and 1 <= n <= MAX_REQUESTS_PER_LEVEL):
            raise SystemExit(f"level {c}:{n} outside MAX_CONCURRENCY/MAX_REQUESTS_PER_LEVEL")
    planned = sum(n for _, n in levels)
    already = ledger_total()
    if already + planned > MAX_TOTAL_REQUESTS:
        raise SystemExit(
            f"refusing: ledger {already} + planned {planned} > MAX_TOTAL_REQUESTS {MAX_TOTAL_REQUESTS}"
        )
    # Written before sending so a crash can only over-count, never under-count.
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with LEDGER.open("a") as f:
        f.write(f"{planned} planned {stamp} levels={args.levels or 'default'}\n")

    qs = questions()
    out = []
    for c, n in levels:
        res = run_level(c, n, qs)
        out.append(res)
        print(json.dumps(res), flush=True)
    if args.out:
        Path(args.out).write_text(json.dumps({"url": URL, "levels": out}, indent=2) + "\n")
    print(f"ledger total now {ledger_total()} of {MAX_TOTAL_REQUESTS}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
