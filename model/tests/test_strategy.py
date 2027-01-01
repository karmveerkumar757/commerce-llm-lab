from pathlib import Path
import json
from fastapi.testclient import TestClient

from src import serving_api as service


def test_opt_in_retrieval(monkeypatch):
    doc = dict(id="returns-1", text="One clause.", topic="returns", score=2.0)
    monkeypatch.setattr(service, "retrieve", lambda *args: [doc])
    client = TestClient(service.app)
    payload = dict(question="Can I return this?", topic="all", strategy="extractive")
    reply = client.post("/v1/rag/query", json=payload).json()
    assert reply["decision"] == "extract" and reply["sources"] == ["returns-1"]
    assert "score" not in reply["evidence"][0]
    assert (
        client.post("/v1/rag/query", json={**payload, "mode": "dense"}).status_code
        == 422
    )
    doc["score"] = -15
    assert client.post("/v1/rag/query", json=payload).json()["decision"] == "threshold"


def test_retrieval_metrics():
    data = json.loads(Path("evidence/robustness/ranking.json").read_text())
    supported = [r for r in data["held"] if r["source"]]
    assert len(supported) == 38
    assert [
        sum(r["source"] in [d["id"] for d in r["ranked"][:k]] for r in supported)
        for k in [1, 3, 5]
    ] == [30, 37, 37]
