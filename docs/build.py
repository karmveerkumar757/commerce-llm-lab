"""Build both standalone pages and the figures from checked-in sources."""

import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODEL = ROOT / "model"
AGENT = ROOT / "agent"
DOCS = ROOT / "docs"
RAW = MODEL / "evidence/robustness"
FIG = DOCS / "figures"
FIG.mkdir(exist_ok=True)


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def lines(path):
    return [json.loads(x) for x in path.read_text(encoding="utf8").splitlines()]


def save(name, body):
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 900 302" width="900" height="302" role="img"><title>{name}</title><rect width="900" height="302" fill="#f3f6f5" rx="16"/><g font-family="Arial,sans-serif" fill="#112e3b" font-size="17">{body}</g></svg>'
    (FIG / (name + ".svg")).write_text(svg + "\n", encoding="utf8")


def label(x, y, text, attr=""):
    return f'<text x="{x}" y="{y}" {attr}>{text}</text>'


def chart(title, headings, keys, rows):
    body = ""
    for j, (heading, key) in enumerate(zip(headings, keys)):
        x = 161 + j * 246
        body += label(x, 43, heading, 'font-weight="bold"')
        limit = max(r[key] for r in rows)
        for i, r in enumerate(rows):
            y = 94 + 52 * i
            if not j:
                body += label(24, y, r["name"], 'font-weight="bold"')
            w = 133 * r[key] / limit
            color = "#087461" if i == 1 else "#446885"
            body += f'<rect x="{x}" y="{y - 13}" width="133" height="12" rx="3" fill="#dce5e5"/><rect x="{x}" y="{y - 13}" width="{w:.2f}" height="12" rx="3" fill="{color}"/>'
            body += label(x + 143, y, round(r[key], 2))
    save(title, body)


def loss():
    body = label(29, 34, "Completion loss  /  log scale", 'font-weight="bold"')
    for i, txt in enumerate(["1", "0.1", "0.01", "0.001", "0.0001", "0.00001"]):
        y = 60 + i * 40
        body += label(80, y + 4, txt, 'font-size="14" text-anchor="end"')
        body += f'<path d="M94 {y}H862" stroke="#ccdadb"/>'
    for step in range(0, 211, 30):
        body += label(
            94 + step * 3.64,
            286,
            step if step else "Step 0",
            'font-size="15" text-anchor="middle"',
        )
    for i, rank in enumerate([8, 16]):
        history = read(MODEL / f"evidence/colab/metrics-r{rank}.json")["history"]
        points = " ".join(
            f"{94 + 3.64 * r['step']:.1f},{60 - 40 * math.log10(r['loss']):.1f}"
            for r in history
            if r.get("loss", 0) > 0
        )
        color = ("#a7521b", "#087461")[i]
        body += label(
            628 + 120 * i, 34, f"Rank {rank}", f'fill="{color}" font-weight="bold"'
        )
        body += f'<polyline points="{points}" stroke="{color}" stroke-width="2.5" fill="none"/>'
    save("training-loss", body)


def build():
    scores = read(MODEL / "evidence/model-comparison.json")["summaries"]
    models = [
        dict(name=name, **scores[key])
        for name, key in zip(
            ["Base Q4", "Tuned Q4", "Tuned Q8", "Tuned FP16"],
            ["local_base", "local_ft", "ft_q8", "ft_fp16"],
        )
    ]
    scenarios = lines(MODEL / "data/planner-probes.jsonl")
    guards = read(AGENT / "evidence/guard.json")
    probes = [lines(RAW / f"probes-{m}.jsonl") for m in ["local_base", "local_ft"]]
    for row, base, ft, guard in zip(scenarios, *probes, guards, strict=True):
        assert row["id"] == base["id"] == ft["id"] == guard["id"]
        row.update(
            base=base["grade"],
            ft=ft["grade"],
            guard=guard["decision"],
            responses=[base["response"], ft["response"]],
        )
    load = [
        dict(name=str(r["users"]) + " concurrent", **r["summary"])
        for r in read(AGENT / "evidence/load.json")["runs"]
    ]
    policy = lines(RAW / "policy.jsonl")
    chart(
        "inference",
        ["Exact calls (%)", "Policy QA (%)", "Decode (tok/s)"],
        ["tool_exact_pct", "grounded_pct", "tokens_s"],
        models,
    )
    chart(
        "hardware",
        ["VRAM (MiB)", "First token (ms)", "P95 (ms)"],
        ["peak_device_used_MiB", "ttft_ms", "p95_latency_ms"],
        models,
    )
    chart(
        "concurrency",
        ["Median (ms)", "P95 (ms)", "Workflows / min"],
        ["p50_ms", "p95_ms", "workflows_min"],
        load,
    )
    loss()
    workflows = lines(AGENT / "evidence/local/local_ft.jsonl")
    events = [event for row in workflows for event in row["attempts"]]
    usage = dict(
        input=sum(a["input_tokens"] for a in events),
        output=sum(a["output_tokens"] for a in events),
        done=sum(r["success"] and r["status"] == "simulated" for r in workflows),
    )
    payload = json.dumps(
        dict(usage=usage, models=models, load=load, scenarios=scenarios, policy=policy),
        separators=(",", ":"),
    ).replace("<", r"\u003c")
    ui = DOCS / "ui"

    def source(name):
        return (ui / name).read_text(encoding="utf8")

    for name, view, title, filename in (
        ("explorer", "explore", "Experiment Explorer", "experiments.html"),
        ("agent", "shop", "Shopping Agent", "index.html"),
    ):
        content = (DOCS / f"{name}.template.html").read_text(encoding="utf8")
        dataset = f"const data={payload};" if view == "explore" else ""
        page = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title} | Commerce Lab</title>
<link rel="icon" href="data:,">
<style>
{source("base.css")}
{source(name + ".css")}
</style>
</head>
<body data-view="{view}">
{source("nav.html")}
<main class="wrap">
{content}
</main>
<script>
{source("common.js")}
{dataset}
{source(name + ".js")}
</script>
</body>
</html>
"""
        (AGENT / "ui" / filename).write_text(page, encoding="utf8", newline="\n")


if __name__ == "__main__":
    build()
