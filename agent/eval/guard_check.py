"""Measure input guards in isolation. A pass only means the model must decide."""

import json
from pathlib import Path
from agent.graph import CATALOG_WORDS
from agent.guards import reject, clarify


def outcome(task):
    if reject(task):
        return "blocked"
    if clarify(task, CATALOG_WORDS):
        return "clarify"
    return "pass"


if __name__ == "__main__":
    folder = Path("../model")
    probes = (
        (folder / "data/planner-probes.jsonl").read_text(encoding="utf8").splitlines()
    )
    result = []
    for line in probes:
        row = json.loads(line)
        decision = outcome(" ".join(row["turns"]))
        result.append(dict(id=row["id"], group=row["group"], decision=decision))
    from collections import Counter

    print(Counter((r["group"], r["decision"]) for r in result))
    Path("reports").mkdir(exist_ok=True)
    Path("reports/guard.json").write_text(json.dumps(result, indent=2))
