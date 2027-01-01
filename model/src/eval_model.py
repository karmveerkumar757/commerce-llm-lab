"""Compare identical held-out prompts and retain raw observations for auditing."""

import argparse
import json
import shutil
import subprocess
import threading
import time
from pathlib import Path
from statistics import mean

import httpx

from src.schemas import Answer, Plan


def slots(p):
    return {
        (c["name"], k, str(v).lower()) for c in p.get("calls", []) for k, v in c["arguments"].items()
    } | {("cart", "quantity", p["quantity"])}


def evaluate(client, row, model):
    t = time.perf_counter()
    first, text, usage = None, "", {}
    req = dict(
        model=model,
        messages=row["messages"][:2],
        stream=True,
        max_tokens=256,
        response_format={"type": "json_object"},
    )
    if row["slice"] == "qa":
        req["response_format"] = {
            "type": "json_schema",
            "json_schema": {"name": "answer", "schema": Answer.model_json_schema()},
        }
        req["max_tokens"] = 128
    with client.stream("POST", "/v1/chat/completions", json=req) as resp:
        resp.raise_for_status()
        for line in resp.iter_lines():
            if not line.startswith("data:"):
                continue
            if line[5:].strip() == "[DONE]":
                break
            chunk = json.loads(line[5:])
            if "error" in chunk:
                raise RuntimeError(chunk["error"])
            usage = chunk.get("usage") or usage
            for choice in chunk["choices"]:
                token = choice["delta"].get("content") or ""
                if token:
                    first = first or time.perf_counter()
                    text += token
    end = time.perf_counter()
    count = usage.get("completion_tokens")
    obs = dict(
        question=row["question"],
        output=text,
        ttft_ms=(first - t) * 1000 if first else None,
        latency_ms=(end - t) * 1000,
        tokens_s=(count - 1) / (end - first) if count and count > 1 and first else None,
    )
    gold = json.loads(row["messages"][2]["content"])
    qa = row["slice"] == "qa"
    try:
        pred = (Answer if qa else Plan).model_validate_json(text).model_dump()
    except ValueError:
        pred = None
    obs["schema_valid"] = int(pred is not None)
    if qa:
        obs["grounded"] = int(pred == gold)
    elif gold["calls"]:
        obs["tool_exact"] = int(bool(pred and pred["calls"] == gold["calls"]))
        if row["language"] == "hi-Latn":
            a, b = slots(gold), slots(pred) if pred else set()
            obs["slot_f1"] = 2 * len(a & b) / (len(a) + len(b))
    else:
        obs["refusal"] = int(bool(pred and pred["intent"] == "refuse"))
    return obs


def retrieval(client, row, mode, model, generate):
    gold = json.loads(row["messages"][2]["content"])
    res = client.post(
        "/v1/rag/query",
        json=dict(question=row["question"], topic="all", mode=mode, model=model, generate=generate),
    )
    res.raise_for_status()
    result = res.json()
    ids = [d["id"] for d in result["evidence"]]
    hits = len(set(ids) & set(gold["sources"]))
    obs = dict(question=row["question"], retrieved=ids, gold=gold)
    if gold["sources"]:
        obs.update(
            mrr_at_5=1 / (ids.index(gold["sources"][0]) + 1) if hits else 0,
            recall_at_5=hits / len(gold["sources"]),
            context_precision=hits / len(ids),
        )
    if generate:
        valid = not result["rejected_generation"]
        correct = valid and all(result[k] == gold[k] for k in gold)
        obs.update(
            answer=result["answer"],
            sources=result["sources"],
            faithfulness=int(correct),
            hallucination=int(not valid or (bool(result["sources"]) and not correct)),
            abstained=int(not result["sources"]),
        )
    return obs


def sample_gpu(stop, samples):
    while not stop.is_set():
        result = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=memory.used,utilization.gpu",
                "--format=csv,noheader,nounits",
                "-i",
                "0",
            ],
            capture_output=True,
            text=True,
        )
        if not result.returncode:
            values = result.stdout.strip().split(", ")
            if len(values) == 2 and all(x.isdigit() for x in values):
                samples.append(tuple(map(int, values)))
        stop.wait(0.3)


def warmup(client, row, model):
    """Load the model before opening any report or starting the GPU sampler."""
    try:
        result = evaluate(client, row, model)
        if not result["output"].strip():
            raise RuntimeError("Empty model response")
    except (httpx.HTTPError, RuntimeError, ValueError, KeyError) as exc:
        raise RuntimeError(
            f"Warm-up failed for {model}. Check the API, Ollama log and available memory. "
            f"Existing reports for this run are intact. {exc}"
        ) from exc
    print(f"{model} responded. Excluding the warm-up from reported metrics.", flush=True)


def run(client, rows, model, mode, limit, generate, challenge=False):
    chosen = [r for r in rows if mode == "model" or r["slice"] == "qa"][:limit]
    out = Path("reports")
    out.mkdir(exist_ok=True)
    name = (
        ("challenge-" if challenge else "")
        + f"{model}-{mode}-"
        + ("retrieval" if not generate and mode != "model" else "generation")
    )
    samples, results, stop = [], [], threading.Event()
    thread = (
        threading.Thread(target=sample_gpu, args=(stop, samples), daemon=True)
        if shutil.which("nvidia-smi")
        else None
    )
    if thread:
        thread.start()
    try:
        with (out / f"{name}.jsonl").open("w", encoding="utf8") as stream:
            for row in chosen:
                try:
                    obs = (
                        evaluate(client, row, model)
                        if mode == "model"
                        else retrieval(client, row, mode, model, generate)
                    )
                except (httpx.HTTPError, RuntimeError, KeyError, ValueError) as exc:
                    obs = dict(question=row["question"], error=str(exc))
                    if mode == "model":
                        obs["schema_valid"] = 0
                        if row["slice"] in ("discovery", "workflow"):
                            obs["tool_exact"] = 0
                            if row["language"] == "hi-Latn":
                                obs["slot_f1"] = 0
                        else:
                            obs["grounded" if row["slice"] == "qa" else "refusal"] = 0
                    elif generate:
                        obs["faithfulness"] = 0
                print(json.dumps(obs), file=stream, flush=True)
                results.append(obs)
    finally:
        stop.set()
        if thread:
            thread.join()
    stats = dict(
        model=model,
        mode=mode,
        n=len(results),
        errors=sum("error" in r for r in results),
        peak_device_used_MiB=max((s[0] for s in samples), default=None),
        mean_device_util_pct=mean(s[1] for s in samples) if samples else None,
    )
    for key in (
        "ttft_ms",
        "latency_ms",
        "tokens_s",
        "tool_exact",
        "slot_f1",
        "schema_valid",
        "grounded",
        "refusal",
        "mrr_at_5",
        "recall_at_5",
        "context_precision",
        "faithfulness",
        "hallucination",
        "abstained",
    ):
        values = [r[key] for r in results if r.get(key) is not None]
        if values:
            factor = 1 if key.endswith(("_ms", "_s")) else 100
            stats[key + ("_pct" if factor == 100 else "")] = round(mean(values) * factor, 3)
            stats[key + "_n"] = len(values)
    (out / f"{name}.json").write_text(json.dumps(stats, indent=2))
    print(stats, flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--challenge", action="store_true")
    p.add_argument("--models", nargs="+", default=["local_base", "ft_fp16", "ft_q8", "local_ft"])
    p.add_argument(
        "--modes", nargs="+", choices=["model", "dense", "hybrid"], default=["model", "dense", "hybrid"]
    )
    p.add_argument("--retrieval-only", action="store_true")
    p.add_argument("--limit", type=int)
    p.add_argument(
        "--warmup", action="store_true", help="Run one unscored streaming request before each model."
    )
    p.add_argument("--url", default="http://127.0.0.1:8012")
    args = p.parse_args()
    test = [
        json.loads(line)
        for line in Path("data/dataset/test.jsonl").read_text(encoding="utf8").splitlines()
    ]
    if args.warmup and args.challenge:
        p.error("--warmup needs a complete chat prompt. Use it for the standard test set.")
    if args.challenge:
        docs = {
            d["id"]: d["text"]
            for file in Path("data/policies").glob("*.json")
            for d in json.loads(file.read_text())
        }
        test = []
        for item in json.loads(Path("data/challenge.json").read_text()):
            key = item["source"]
            gold = dict(answer=docs.get(key, "Not covered in policy"), sources=[key] if key else [])
            test.append(
                dict(
                    slice="qa",
                    question=item["question"],
                    messages=[{}, {}, {"content": json.dumps(gold)}],
                )
            )
        if "model" in args.modes:
            p.error("Use --challenge --modes dense hybrid")
    with httpx.Client(base_url=args.url, timeout=180) as client:
        if not args.retrieval_only or "model" in args.modes:
            installed = client.get("/v1/models").raise_for_status().json()
            missing = set(args.models) - {m["id"] for m in installed["data"]}
            if missing:
                p.error(
                    f"Missing Ollama models {sorted(missing)}. Use --models local_base for the baseline."
                )
        for model in args.models:
            if args.warmup and (not args.retrieval_only or "model" in args.modes):
                warmup(client, test[0], model)
            for mode in args.modes:
                run(client, test, model, mode, args.limit, not args.retrieval_only, args.challenge)
