"""Exercise the loopback demo only. Every shopper cancels at review."""

import argparse
import json
import math
import secrets
import shutil
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx


def ram_mib():
    import sys

    if sys.platform == "win32":
        import ctypes as ct

        class Memory(ct.Structure):
            _fields_ = [
                ("length", ct.c_uint32),
                ("percent", ct.c_uint32),
                ("values", ct.c_uint64 * 7),
            ]

        info = Memory()
        info.length = ct.sizeof(info)
        if ct.windll.kernel32.GlobalMemoryStatusEx(ct.byref(info)):
            return round((info.values[0] - info.values[1]) / 2**20)
    path = Path("/proc/meminfo")
    if path.is_file():
        stats = {
            r.split(":")[0]: int(r.split()[1]) for r in path.read_text().splitlines()
        }
        return round((stats["MemTotal"] - stats["MemAvailable"]) / 1024)
    return None


TASK = "Order 1 x mouse under INR 1500 to PIN 110001"


def sample(stop, samples):
    gpu = shutil.which("nvidia-smi")
    while not stop.is_set():
        row = {"ram_mib": ram_mib()}
        if gpu:
            try:
                value = subprocess.check_output(
                    [
                        gpu,
                        "--query-gpu=memory.used",
                        "--format=csv,noheader,nounits",
                        "-i",
                        "0",
                    ],
                    timeout=4,
                    text=True,
                )
                row["vram_mib"] = int(value.strip())
            except (OSError, subprocess.SubprocessError, ValueError):
                gpu = None
        samples.append(row)
        stop.wait(0.5)


def shopper(client, index):
    headers = {"X-Session": secrets.token_hex(24)}
    start = time.perf_counter()
    result = dict(index=index, complete=False, isolated=None, output_tokens=0)
    try:
        events = (
            client.post("/chat", headers=headers, json=dict(task=TASK, mode="local_ft"))
            .raise_for_status()
            .json()
        )
        review = events[-1]
        attempts = next(e["attempts"] for e in reversed(events) if e.get("attempts"))
        result["output_tokens"] = sum(a["output_tokens"] for a in attempts)
        if review["node"] != "review":
            raise ValueError("No review")
        thread = review["thread"]
        cart = review["mandate"]
        decision = dict(
            thread=thread, mandate_id=cart["id"], action="cancel", approved=False
        )
        final = (
            client.post("/chat/resume", headers=headers, json=decision)
            .raise_for_status()
            .json()[-1]["report"]
        )
        audit = "/audit/" + thread
        rows = client.get(audit, headers=headers).raise_for_status().json()
        result["isolated"] = (
            client.get(audit, headers={"X-Session": secrets.token_hex(24)}).status_code
            == 404
        )
        result["complete"] = (
            result["isolated"]
            and cart["total_inr"] == 549
            and cart["quantity"] == 1
            and final["status"] == "cancelled"
            and final["thread"] == thread
            and final["payment"] is None
            and rows[-1]["details"]["report"] == final
            and not any(
                e["kind"] in ("create_order", "create_payment_link") for e in rows
            )
        )
    except (
        httpx.HTTPError,
        ValueError,
        StopIteration,
        TypeError,
        IndexError,
        KeyError,
    ) as exc:
        result["error"] = type(exc).__name__
    result["elapsed_ms"] = round((time.perf_counter() - start) * 1000, 2)
    return result


def summary(rows, seconds, samples):
    times = sorted(r["elapsed_ms"] for r in rows)
    values = {
        f"p{q}_ms": times[math.ceil(q * len(times) / 100) - 1] for q in (50, 95, 99)
    }
    for field in ("ram_mib", "vram_mib"):
        values["peak_" + field] = max(
            (s[field] for s in samples if s.get(field) is not None), default=None
        )
    return dict(
        **values,
        n=len(rows),
        passed=sum(r["complete"] for r in rows),
        isolated=sum(r["isolated"] is True for r in rows),
        timeouts=sum("Timeout" in r.get("error", "") for r in rows),
        errors=sum("error" in r for r in rows),
        http_requests_min=round(240 * len(rows) / seconds, 2)
        if all(r["complete"] for r in rows)
        else None,
        workflows_min=round(60 * len(rows) / seconds, 2),
        output_tokens_s=round(sum(r["output_tokens"] for r in rows) / seconds, 2),
    )


def main():
    p = argparse.ArgumentParser()
    p.add_argument(
        "--count", type=int, default=16, choices=range(8, 129), metavar="8..128"
    )
    p.add_argument("--port", type=int, choices=(8013, 8113), default=8013)
    args = p.parse_args()
    out = Path("reports/load.json")
    out.parent.mkdir(exist_ok=True)
    data = {"model": "local_ft", "task": TASK, "runs": []}
    with httpx.Client(
        base_url=f"http://127.0.0.1:{args.port}", timeout=150, trust_env=False
    ) as client:
        profile = client.get("/dashboard").raise_for_status().json()
        if not all(
            profile.get(k) is True for k in ("local_demo", "simulation", "ft_ready")
        ):
            raise RuntimeError(
                "Use the isolated LOCAL_DEMO service with local_ft installed"
            )
        if not shopper(client, -1)["complete"]:
            raise RuntimeError("Warmup failed")
        for level in (1, 2, 4, 8):
            stop = threading.Event()
            samples = []
            monitor = threading.Thread(target=sample, args=(stop, samples), daemon=True)
            monitor.start()
            try:
                start = time.perf_counter()
                with ThreadPoolExecutor(max_workers=level) as pool:
                    rows = list(
                        pool.map(lambda i: shopper(client, i), range(args.count))
                    )
                seconds = time.perf_counter() - start
            finally:
                stop.set()
                monitor.join()
            stats = summary(rows, seconds, samples)
            print(level, stats, flush=True)
            data["runs"].append(
                dict(
                    users=level,
                    seconds=seconds,
                    summary=stats,
                    rows=rows,
                    samples=samples,
                )
            )
            out.write_text(json.dumps(data, indent=2), encoding="utf8")
            if stats["passed"] != len(rows):
                raise RuntimeError(
                    "Stopped ramp after a failed workload. Inspect reports/load.json."
                )


if __name__ == "__main__":
    main()
