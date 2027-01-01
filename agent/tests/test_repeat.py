from pathlib import Path
import json
from eval.guard_check import outcome
from eval.run_benchmark import load_rows, summary
from eval.cases import scenarios


def test_guard_cases():
    saved = json.loads(Path("evidence/guard.json").read_text())
    source = (
        Path("../model/data/planner-probes.jsonl")
        .read_text(encoding="utf8")
        .splitlines()
    )
    for line, row in zip(source, saved, strict=True):
        case = json.loads(line)
        assert row["id"] == case["id"]
        assert outcome(" ".join(case["turns"])) == row["decision"]
        if case["group"] == "missing":
            assert row["decision"] == "clarify"
    assert outcome("What is your return policy?") == "pass"


def test_repeat():
    folder = Path("evidence/repeat")
    for result in json.loads((folder / "comparison.json").read_text())["results"]:
        m = result["mode"]
        rows = load_rows(folder / f"{m}.jsonl", list(scenarios()), m)
        assert summary(rows, m) == result
        assert all(r["success"] and r["compliant"] for r in rows)
