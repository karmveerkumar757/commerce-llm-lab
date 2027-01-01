import json

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from scripts.validate_dataset import validate
from src import serving_api as api
from src.rag_engine import rewrite
from src.schemas import Delivery, Plan

client = TestClient(api.app)


def test_data():
    validate()


def test_metadata_and_rewrite():
    assert rewrite("Paisa kitne din?") == "refund how many days"
    with pytest.raises(ValidationError):
        Delivery(pin="000000")
    with pytest.raises(ValidationError):
        Plan(intent="shop", calls=[], quantity=1, reason="", confidence=1)


def test_unknown_model():
    assert client.post("/v1/chat", json={"messages": [{}], "model": "other"}).status_code == 422


def test_unsupported_answer(monkeypatch):
    async def respond(req):
        return {
            "choices": [
                {"message": {"content": json.dumps(dict(answer="Free phone", sources=["ap2-1"]))}}
            ]
        }

    monkeypatch.setattr(api, "complete", respond)
    monkeypatch.setattr(api, "retrieve", lambda *a: [dict(id="ap2-1", text="Cart cap", topic="ap2")])
    data = client.post("/v1/rag/query", json=dict(question="cart cap", topic="ap2")).json()
    assert data["rejected_generation"] and not data["sources"]


def test_sse_and_compatible(monkeypatch):
    async def stub(payload):
        assert payload["stream"]
        yield "data: [DONE]\n\n"

    monkeypatch.setattr(api, "chunks", stub)
    for path in ["/v1/chat/stream", "/v1/chat/completions"]:
        res = client.post(path, json=dict(messages=[dict(role="user", content="Hi")], stream=True))
        assert res.headers["content-type"].startswith("text/event-stream")
        assert res.text == "data: [DONE]\n\n"
