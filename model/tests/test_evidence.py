"""Recompute the recorded comparison from the supplied responses without model calls."""

import hashlib
import json
import math
from pathlib import Path
from statistics import mean

import pytest

from src.eval_model import slots
from src.schemas import Answer, Plan

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "evidence"


def read(name):
    return json.loads((EVIDENCE / name).read_bytes())


def lines(path):
    return [json.loads(line) for line in path.read_bytes().splitlines()]


def test_training_inputs_and_selection():
    manifest = read("colab/deployment.json")
    for name, expected in manifest["input_sha256"].items():
        if name != "commerce.zip":
            assert hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == expected
    runs = {rank: read(f"colab/metrics-r{rank}.json") for rank in (8, 16)}
    assert runs[8]["config"] == runs[16]["config"]
    for rank, run in runs.items():
        assert run["rank"] == rank and run["train"]["epoch"] == 1
        assert (
            math.isfinite(run["validation"]["eval_loss"])
            and run["peak_allocated_bytes"] > 0
        )
    winner = min(runs, key=lambda r: runs[r]["validation"]["eval_loss"])
    assert (
        winner
        == read("colab/selection.json")["rank"]
        == read("colab/cpu-export.json")["rank"]
    )


@pytest.mark.parametrize("alias", ["local_base", "local_ft", "ft_q8", "ft_fp16"])
def test_paired_outputs(alias):
    test = lines(ROOT / "data/dataset/test.jsonl")
    assert len(test) == len({row["question"] for row in test}) == 280
    stats = read(f"{alias}-model-generation.json")
    raw = lines(EVIDENCE / f"{alias}-model-generation.jsonl")
    assert stats["model"] == alias and stats["n"] == len(raw) == len(test)
    assert stats["errors"] == 0 and stats["mode"] == "model"
    cpu = read("colab/cpu-export.json")["models"]
    if alias in cpu:
        info = read(f"{alias}-deployment.json")
        assert (
            info["test_sha256"]
            == read("colab/deployment.json")["input_sha256"]["data/dataset/test.jsonl"]
        )
        assert info["model"]["digest"] == cpu[alias]["ollama_digest"]
    for row, ref in zip(raw, test):
        assert "error" not in row and row["question"] == ref["question"]
        gold = json.loads(ref["messages"][2]["content"])
        qa = ref["slice"] == "qa"
        try:
            pred = (
                (Answer if qa else Plan).model_validate_json(row["output"]).model_dump()
            )
        except ValueError:
            pred = None
        assert row["schema_valid"] == (pred is not None)
        if qa:
            assert row["grounded"] == (pred == gold)
        elif gold["calls"]:
            assert row["tool_exact"] == bool(pred and gold["calls"] == pred["calls"])
            if ref["language"] == "hi-Latn":
                g = slots(gold)
                p = slots(pred) if pred else set()
                assert math.isclose(row["slot_f1"], 2 * len(g & p) / (len(g) + len(p)))
        else:
            assert row["refusal"] == bool(pred and pred["intent"] == "refuse")
    for k, n in [
        ("schema_valid", 280),
        ("tool_exact", 154),
        ("slot_f1", 77),
        ("grounded", 56),
        ("refusal", 70),
        ("ttft_ms", 280),
        ("latency_ms", 280),
        ("tokens_s", 280),
    ]:
        key = k if k.endswith(("_ms", "_s")) else k + "_pct"
        values = [v[k] for v in raw if k in v]
        assert len(values) == n == stats[k + "_n"]
        assert round(mean(values) * (1 if key == k else 100), 3) == stats[key]
    assert (
        stats["peak_device_used_MiB"] > 0 and 0 <= stats["mean_device_util_pct"] <= 100
    )


@pytest.mark.parametrize("model", ["local_base", "local_ft"])
@pytest.mark.parametrize("mode", ["dense", "hybrid"])
def test_retrieval(model, mode):
    name = f"challenge-{model}-{mode}-generation"
    stats = read(name + ".json")
    rows = lines(EVIDENCE / (name + ".jsonl"))
    assert len(rows) == stats["n"] == 32 and stats["errors"] == 0
    reference = lines(EVIDENCE / "challenge-local_base-dense-generation.jsonl")
    for row, ref in zip(rows, reference, strict=True):
        assert (row["question"], row["gold"]) == (ref["question"], ref["gold"])
        targets, ids = row["gold"]["sources"], row["retrieved"]
        if targets:
            hits = len(set(ids) & set(targets))
            assert len(ids) <= 5
            assert row["recall_at_5"] == hits / len(targets)
            assert row["context_precision"] == hits / len(ids)
    for key in (
        "recall_at_5",
        "context_precision",
        "faithfulness",
        "hallucination",
        "abstained",
    ):
        vals = [r[key] for r in rows if key in r]
        assert len(vals) == stats[key + "_n"]
        assert round(mean(vals) * 100, 3) == stats[key + "_pct"]
