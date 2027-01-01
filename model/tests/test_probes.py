import json
from pathlib import Path
import pytest
from src.policy import adaptive, checked, FALLBACK, MIN_SCORE
from src.eval_context import evaluate
from src.eval_probes import grade
from src.eval_policy import calibrate
from scripts.check_adapter import validate


def lines(path):
    return [
        json.loads(line) for line in Path(path).read_text(encoding="utf8").splitlines()
    ]


def test_policy():
    doc = {"id": "a", "text": "Only this.", "score": 1}
    assert adaptive([{**doc, "score": -20}]) == []
    assert len(adaptive([doc, {**doc, "score": -3}])) == 1
    text = '{"answer":"Only this.","sources":["wrong"]}'
    assert checked(text, [doc])[0] == FALLBACK
    assert checked(text, [doc], True)[0].sources == ["a"]
    assert checked(text, [doc, doc], True)[0] == FALLBACK
    assert checked("invalid", [doc], True)[0] == FALLBACK


def test_private_adapter_wrong_config(tmp_path):
    (tmp_path / "adapter_config.json").write_text("{}")
    with pytest.raises(ValueError, match="configuration"):
        validate(tmp_path, "0" * 64)


def test_planner_evidence():
    probes = lines("data/planner-probes.jsonl")
    original = {
        r["question"].strip().casefold()
        for p in Path("data/dataset").glob("*.jsonl")
        for r in lines(p)
    }
    assert len(probes) == len({r["turns"][-1] for r in probes}) == 150
    assert not original.intersection(
        t.strip().casefold() for r in probes for t in r["turns"]
    )
    for model in ("local_base", "local_ft"):
        records = lines(f"evidence/robustness/probes-{model}.jsonl")
        for row, r in zip(probes, records, strict=True):
            assert row["id"] == r["id"] and r["model"] == model
            assert grade(r["response"], row["expected"]) == r["grade"]


def test_policy_evidence():
    data = json.loads(Path("evidence/robustness/ranking.json").read_text())
    assert calibrate(data["dev"]) == MIN_SCORE
    questions = json.loads(Path("data/policy-probes.json").read_text(encoding="utf8"))
    assert len(questions) == len({r["question"] for r in questions}) == 50
    assert not {r["question"] for r in questions}.intersection(
        r["question"] for r in data["dev"]
    )
    for prompt, row, record in zip(
        questions, data["held"], lines("evidence/robustness/policy.jsonl"), strict=True
    ):
        assert prompt == dict(question=row["question"], source=row["source"])
        assert (
            evaluate(row, lambda q, d: record["raw"][str(len(d))])["results"]
            == record["results"]
        )
