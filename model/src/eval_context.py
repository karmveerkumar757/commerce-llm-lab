"""Generate once per unique context. Store raw replies and scores, including abstentions."""

import json
from pathlib import Path
import httpx

from src.policy import adaptive, checked, extract, FALLBACK, MIN_SCORE
from src.schemas import Answer, QA_SYSTEM, compact


def generate(client, question, docs):
    response = client.post(
        "/v1/chat/completions",
        json=dict(
            model="local_ft",
            max_tokens=128,
            temperature=0,
            response_format={
                "type": "json_schema",
                "json_schema": {"name": "answer", "schema": Answer.model_json_schema()},
            },
            messages=[
                dict(role="system", content=QA_SYSTEM),
                dict(
                    role="user", content=compact(dict(question=question, evidence=docs))
                ),
            ],
        ),
    )
    data = response.raise_for_status().json()
    return data["choices"][0]["message"]["content"]


def evaluate(row, request):
    ranked = row["ranked"]
    full = [{k: v for k, v in d.items() if k != "score"} for d in ranked]
    raw, results = {}, {}
    for name in ("1", "3", "5", "adaptive", "extractive"):
        docs = full[: int(name)] if name.isnumeric() else adaptive(ranked)
        if name == "extractive":
            docs = docs[:1]
            answer, reason = extract(docs), "extract" if docs else "threshold"
        elif not docs:
            answer, reason = FALLBACK, "threshold"
        else:
            if len(docs) not in raw:
                raw[len(docs)] = request(row["question"], docs)
            answer, reason = checked(raw[len(docs)], docs, repair=name == "adaptive")
        source = next(iter(answer.sources), None)
        results[name] = dict(
            k=len(docs), source=source, decision=reason, correct=source == row["source"]
        )
    return dict(
        question=row["question"], source=row["source"], raw=raw, results=results
    )


if __name__ == "__main__":
    ranking = json.loads(Path("reports/ranking.json").read_text())
    if abs(ranking["threshold"] - MIN_SCORE) > 1e-4:
        raise ValueError("Recheck the reranker calibration before evaluating")
    with (
        httpx.Client(
            base_url="http://127.0.0.1:8012", trust_env=False, timeout=120
        ) as client,
        Path("reports/policy.jsonl").open("w", encoding="utf8") as f,
    ):
        for i, row in enumerate(ranking["held"], 1):
            print(
                json.dumps(evaluate(row, lambda q, d: generate(client, q, d))),
                file=f,
                flush=True,
            )
            if i % 5 == 0:
                print("Policy", i, flush=True)
