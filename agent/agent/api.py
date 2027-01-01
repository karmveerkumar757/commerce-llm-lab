import asyncio
import hashlib
import hmac
import json
import logging
import os
import re
import sqlite3
import threading
import time
import uuid
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from langgraph.types import Command
from pydantic import Field, ValidationError

from agent.clients import connections
from agent.graph import Decision, build
from agent.llm_router import Mode
from agent.schemas import Strict
from agent.store import ROOT, audit, db

log = logging.getLogger(__name__)
locks = [threading.Lock() for _ in range(64)]


def local_demo():
    return os.getenv("LOCAL_DEMO") == "1"


def simulated():
    return local_demo() or os.getenv("SIMULATE_PAYMENTS") == "1"


@asynccontextmanager
async def lifespan(app):
    async with connections() as call:

        def dispatch(name, args):
            if simulated() and name in {
                "create_order",
                "create_payment_link",
            }:
                return dict(
                    id="sim_" + args["key"],
                    amount=args["amount_inr"] * 100,
                    url=None,
                    simulated=True,
                )
            return call(name, args)

        app.state.graph = build(dispatch)
        yield


app = FastAPI(title="Cart review", lifespan=lifespan)


class Task(Strict):
    task: str = Field(min_length=3, max_length=1000)
    mode: Mode = "local_ft"


class Resume(Decision):
    thread: str = Field(pattern="^[a-f0-9]{32}$")


def buyer(token):
    if not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", token):
        raise HTTPException(401, "Use a random session token of at least 32 characters")
    return hashlib.sha256(token.encode()).hexdigest()


def config(thread):
    return {"configurable": {"thread_id": thread}}


def state_for(thread, owner):
    snap = app.state.graph.get_state(config(thread))
    if snap.values.get("buyer") != owner:
        raise HTTPException(404, "Unknown session")
    return snap


def stream_events(thread, start):
    t = time.perf_counter()
    yield {"node": "start", "thread": thread}
    for update in app.state.graph.stream(start, config(thread), stream_mode="updates"):
        for node, data in update.items():
            event = {"node": node, "thread": thread, "ms": round(1000 * (time.perf_counter() - t))}
            if node == "__interrupt__":
                event.update(node="review", mandate=data[0].value)
            else:
                for key in ("steps", "tools", "attempts", "report", "markdown", "approved", "hint"):
                    if key in data:
                        event[key] = data[key]
            audit(thread, event["node"], event)
            yield event


def sse(thread, start):
    try:
        for event in stream_events(thread, start):
            yield "data: " + json.dumps(event) + "\n\n"
    except (RuntimeError, ValueError, sqlite3.Error, TimeoutError) as exc:
        log.error("Workflow failed: %s", type(exc).__name__)
        yield 'data: {"node":"error","message":"Workflow stopped. Check the audit."}\n\n'


def start_task(task, owner):
    if local_demo() and task.mode not in ("local_base", "local_ft"):
        raise HTTPException(403, "Local demo accepts local models only")
    return dict(thread=uuid.uuid4().hex, buyer=owner, task=task.task, mode=task.mode)


@app.get("/experiments")
def experiments():
    return FileResponse(ROOT / "ui/experiments.html")


@app.get("/")
def index():
    return FileResponse(ROOT / "ui/index.html")


@app.post("/chat/stream")
def chat_stream(task: Task, x_session: str = Header()):
    start = start_task(task, buyer(x_session))
    return StreamingResponse(
        sse(start["thread"], start),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@app.post("/chat")
def chat(task: Task, x_session: str = Header()):
    start = start_task(task, buyer(x_session))
    return list(stream_events(start["thread"], start))


@app.post("/chat/resume")
def resume(req: Resume, x_session: str = Header()):
    with locks[int(req.thread[:2], 16) % len(locks)]:
        snap = state_for(req.thread, buyer(x_session))
        if not snap.interrupts or snap.interrupts[0].value["id"] != req.mandate_id:
            raise HTTPException(409, "Mandate expired or already handled")
        decision = req.model_dump(exclude={"thread"})
        audit(req.thread, "decision", decision)
        return list(stream_events(req.thread, Command(resume=decision)))


@app.get("/audit/{thread}")
def events(thread: str, x_session: str = Header()):
    state_for(thread, buyer(x_session))
    with db() as conn:
        return [
            dict(id=r["id"], at=r["at"], kind=r["kind"], details=json.loads(r["details"]))
            for r in conn.execute("SELECT * FROM events WHERE thread=? ORDER BY id", (thread,))
        ]


def tuned_available():
    if os.getenv("FT_READY") in {"0", "1"}:
        return os.environ["FT_READY"] == "1"
    url = os.getenv("INFERENCE_URL", "http://127.0.0.1:8012")
    try:
        response = httpx.get(url.rstrip("/") + "/v1/models", timeout=3)
        response.raise_for_status()
        return any(row["id"] == "local_ft" for row in response.json()["data"])
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        log.warning("Model discovery failed: %s", type(exc).__name__)
        return False


@app.get("/dashboard")
def dashboard():
    file = ROOT / "reports/comparison.json"
    return {
        "simulation": simulated(),
        "local_demo": local_demo(),
        "benchmark": json.loads(file.read_text()) if file.exists() else None,
        "ft_ready": tuned_available(),
        "paid_ready": not local_demo() and bool(os.getenv("PAID_API_KEY") and os.getenv("PAID_MODEL")),
        "market_ready": not local_demo() and bool(os.getenv("SERPER_API_KEY")),
        "test_payments": not local_demo() and bool(
            os.getenv("RAZORPAY_KEY_ID", "").startswith("rzp_test_")
            and os.getenv("RAZORPAY_KEY_SECRET")
        ),
    }


@app.get("/.well-known/agent-commerce.json")
def discovery():
    return {
        "execute": "/interop/execute",
        "signature": "HMAC-SHA256(timestamp + '.' + nonce + '.' + raw body)",
        "headers": ["X-Timestamp", "X-Nonce", "X-Signature"],
        "permissions": ["plan", "research"],
        "currency": "INR",
    }


@app.post("/interop/execute")
async def external(
    request: Request,
    x_timestamp: str = Header(),
    x_nonce: str = Header(),
    x_signature: str = Header(),
):
    secret = os.getenv("INTEROP_SECRET", "")
    raw = await request.body()
    if (
        len(secret) < 32
        or not re.fullmatch("[0-9]{10}", x_timestamp)
        or abs(time.time() - int(x_timestamp)) > 300
    ):
        raise HTTPException(401, "Disabled or expired")
    if not re.fullmatch("[A-Za-z0-9_-]{16,80}", x_nonce) or not re.fullmatch(
        "[a-f0-9]{64}", x_signature
    ):
        raise HTTPException(401, "Malformed signature")
    expected = hmac.new(
        secret.encode(), f"{x_timestamp}.{x_nonce}.".encode() + raw, "sha256"
    ).hexdigest()
    if not hmac.compare_digest(expected, x_signature):
        raise HTTPException(401, "Invalid signature")
    try:
        task = Task.model_validate_json(raw)
    except ValidationError as exc:
        raise HTTPException(422, "Invalid task") from exc
    if task.mode not in ("local_base", "local_ft"):
        raise HTTPException(403, "External requests are local only")
    with db() as conn:
        try:
            conn.execute("INSERT INTO nonces VALUES(?,?)", (x_nonce, time.time()))
        except sqlite3.IntegrityError as exc:
            raise HTTPException(409, "Repeated request") from exc
    start = start_task(task, "external:" + x_nonce)
    return await asyncio.to_thread(lambda: list(stream_events(start["thread"], start)))
