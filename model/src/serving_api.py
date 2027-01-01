import json
import logging
import os
import time
from typing import Literal

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from src.policy import adaptive, checked, extract
from src.rag_engine import retrieve
from src.schemas import QA_SYSTEM, Answer, Policy, compact

app = FastAPI(title="Commerce inference")
log = logging.getLogger("uvicorn.error")
URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11439") + "/v1/chat/completions"
MODELS = {
    "local_base": os.getenv("BASE_MODEL", "qwen2.5:3b-instruct-q4_K_M"),
    "local_ft": os.getenv("FT_MODEL", "commerce-q4"),
    "ft_q8": "commerce-q8",
    "ft_fp16": "commerce-f16",
}


class Chat(BaseModel):
    messages: list[dict] = Field(min_length=1, max_length=64)
    model: str = "local_ft"
    stream: bool = False
    temperature: float = Field(default=0, ge=0, le=2)
    max_tokens: int = Field(default=512, ge=1, le=2048)
    response_format: dict | None = None
    tools: list[dict] | None = None


class Query(Policy):
    model: str = "local_ft"
    mode: Literal["dense", "hybrid"] = "hybrid"
    generate: bool = True
    strategy: Literal["fixed", "adaptive", "extractive"] = "fixed"
    k: Literal[1, 3, 5] = 5


def payload(req):
    if req.model not in MODELS:
        raise HTTPException(422, "Unknown model alias")
    data = req.model_dump(exclude_none=True)
    data["model"] = MODELS[req.model]
    if req.stream:
        data["stream_options"] = {"include_usage": True}
    return data


async def complete(req):
    start = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=120) as client:
            res = await client.post(URL, json=payload(req))
            res.raise_for_status()
            data = res.json()
            log.info(
                "model=%s latency_ms=%.1f usage=%s",
                req.model,
                1000 * (time.perf_counter() - start),
                data.get("usage"),
            )
            return data
    except (httpx.HTTPError, ValueError) as exc:
        log.warning("inference failed %s", type(exc).__name__)
        raise HTTPException(502, "Check Ollama and installed model alias") from exc


async def chunks(body):
    start = time.perf_counter()
    usage = None
    try:
        async with httpx.AsyncClient(timeout=120) as client:
            async with client.stream("POST", URL, json=body) as res:
                res.raise_for_status()
                async for line in res.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    value = line[5:].strip()
                    if value == "[DONE]":
                        yield "data: [DONE]\n\n"
                        return
                    usage = json.loads(value).get("usage") or usage
                    yield line + "\n\n"
                raise ValueError("Truncated stream")
    except (httpx.HTTPError, ValueError) as exc:
        log.warning("stream failed %s", type(exc).__name__)
        yield 'data: {"error":"Inference stream failed"}\n\n'
    finally:
        log.info(
            "model=%s latency_ms=%.1f usage=%s",
            body["model"],
            1000 * (time.perf_counter() - start),
            usage,
        )


@app.post("/v1/chat")
async def chat(req: Chat):
    req.stream = False
    return await complete(req)


@app.post("/v1/chat/stream")
async def stream(req: Chat):
    req.stream = True
    return StreamingResponse(chunks(payload(req)), media_type="text/event-stream")


@app.post("/v1/chat/completions")
async def compatible(req: Chat):
    return await stream(req) if req.stream else await chat(req)


@app.post("/v1/rag/query")
async def rag(req: Query):
    if req.strategy == "fixed":
        docs = (await run_in_threadpool(retrieve, req.question, req.topic, req.mode))[
            : req.k
        ]
    else:
        if req.mode != "hybrid" or req.topic != "all":
            raise HTTPException(
                422, "Adaptive scores require hybrid search over all topics"
            )
        docs = adaptive(
            await run_in_threadpool(retrieve, req.question, req.topic, req.mode, True)
        )
        if req.strategy == "extractive":
            docs = docs[:1]
        if req.generate and (not docs or req.strategy == "extractive"):
            return {
                **extract(docs).model_dump(),
                "evidence": docs,
                "usage": None,
                "decision": "extract" if docs else "threshold",
                "rejected_generation": False,
            }
    if not req.generate:
        return {"evidence": docs}
    data = await complete(
        Chat(
            model=req.model,
            max_tokens=128,
            response_format={
                "type": "json_schema",
                "json_schema": {"name": "answer", "schema": Answer.model_json_schema()},
            },
            messages=[
                {"role": "system", "content": QA_SYSTEM},
                {
                    "role": "user",
                    "content": compact(dict(question=req.question, evidence=docs)),
                },
            ],
        )
    )
    try:
        text = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        text = None
    ans, decision = checked(text, docs, repair=req.strategy == "adaptive")
    ok = decision not in ("invalid", "rejected")
    return {
        **ans.model_dump(),
        "decision": decision,
        "evidence": docs,
        "rejected_generation": not ok,
        "usage": data.get("usage"),
    }


@app.get("/v1/models")
async def installed():
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            res = await client.get(
                URL.removesuffix("/v1/chat/completions") + "/api/tags"
            )
            res.raise_for_status()
            names = {
                item["name"].removesuffix(":latest") for item in res.json()["models"]
            }
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        raise HTTPException(502, "Cannot list installed Ollama models") from exc
    return {
        "object": "list",
        "data": [
            {"id": alias, "object": "model", "owned_by": "local"}
            for alias, model in MODELS.items()
            if model.removesuffix(":latest") in names
        ],
    }
