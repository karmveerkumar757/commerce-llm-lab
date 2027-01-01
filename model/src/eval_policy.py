"""Calibrate on the earlier 32 questions. Evaluate on a disjoint file."""

import json
from pathlib import Path
from src.rag_engine import engine


def retrieve_set(name):
    rows = json.loads(Path("data", name + ".json").read_text(encoding="utf8"))
    return [
        dict(**row, ranked=engine().search(row["question"], scored=True))
        for row in rows
    ]


def calibrate(rows):
    # Equal weight for retaining supported questions and rejecting unsupported ones.
    def objective(cut):
        return sum(
            sum((r["ranked"][0]["score"] >= cut) == known for r in group) / len(group)
            for known in (True, False)
            for group in [[r for r in rows if bool(r["source"]) == known]]
        )

    return max(sorted({r["ranked"][0]["score"] for r in rows}), key=objective)


if __name__ == "__main__":
    Path("reports").mkdir(exist_ok=True)
    dev = retrieve_set("challenge")
    cut = calibrate(dev)
    print("Calibrated minimum score", cut)
    held = retrieve_set("policy-probes")
    Path("reports/ranking.json").write_text(
        json.dumps(dict(dev=dev, threshold=cut, held=held), indent=2)
    )
    for k in [1, 3, 5]:
        print(k, sum(r["source"] in [d["id"] for d in r["ranked"][:k]] for r in held))
