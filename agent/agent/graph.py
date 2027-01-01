import hashlib
import logging
import re
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Literal, TypedDict

import httpx
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from pydantic import Field, TypeAdapter, model_validator

from agent.guards import clarify, budgets, mismatch, normalize, reject
from agent.llm_router import route
from agent.schemas import Delivery, Evidence, Plan, Product, Strict, validate_call
from agent.store import HOME, allowed, audit
from mcp_servers.catalog_market_mcp import ITEMS, words

log = logging.getLogger(__name__)
CATALOG_WORDS = set().union(
    *(words(p.name + " " + p.sku + " " + p.category) for p in ITEMS.values())
)


class Address(Delivery):
    serviceable: bool
    source: Literal["India Post", "unavailable", "fixture"]


class Quote(Strict):
    sku: str
    lowest_inr: float | None = Field(gt=0)
    beats_market: bool | None
    source: Literal["Serper", "unavailable", "fixture"]


class Decision(Strict):
    mandate_id: str
    action: Literal["approve", "edit", "cancel"]
    approved: bool
    quantity: int | None = Field(default=None, ge=1, le=10)

    @model_validator(mode="after")
    def consistent(self):
        if self.approved != (self.action == "approve") or (
            self.quantity is not None
        ) != (self.action == "edit"):
            raise ValueError("Decision fields disagree")
        return self


class Mandate(Delivery):
    id: str = Field(pattern=r"^[a-f0-9]{24}$")
    sku: str = Field(pattern=r"^IN[0-9]{4}$")
    name: str
    quantity: int = Field(ge=1, le=10)
    unit_inr: int = Field(gt=0)
    total_inr: int = Field(gt=0, le=10000)
    market: Quote

    @model_validator(mode="after")
    def totals(self):
        if (
            self.market.sku != self.sku
            or self.unit_inr * self.quantity != self.total_inr
        ):
            raise ValueError("Cart amounts or SKU disagree")
        return self


class Payment(Strict):
    order_id: str = Field(min_length=1)
    link_id: str = Field(min_length=1)
    url: str | None


class Report(Strict):
    thread: str
    status: Literal[
        "payment_pending",
        "simulated",
        "cancelled",
        "blocked",
        "failed",
        "clarify",
        "found",
        "policy",
    ]
    summary: str
    mandate: Mandate | None
    payment: Payment | None
    tools: list[str]
    evidence: list[Evidence]


class State(TypedDict, total=False):
    thread: str
    buyer: str
    task: str
    mode: str
    hint: str
    plan: dict
    steps: list[str]
    attempts: list[dict]
    tools: list[str]
    evidence: list[dict]
    mandate: dict
    approved: bool
    edits: int
    report: dict
    markdown: str


def finish(s, status, summary, payment=None):
    result = Report(
        thread=s["thread"],
        status=status,
        summary=summary,
        mandate=s.get("mandate"),
        payment=payment,
        tools=s.get("tools", []),
        evidence=s.get("evidence", []),
    )
    receipt = [
        f"## {status.replace('_', ' ').title()}",
        summary,
        f"Audit ID {s['thread']}",
    ]
    if result.mandate:
        m = result.mandate.model_dump()
        receipt += [
            f"{m['quantity']} x {m['name']} at INR {m['unit_inr']} each",
            f"Total INR {m['total_inr']} | PIN {m['pin']}",
            f"Mandate {m['id']}",
        ]
    if payment:
        receipt += [f"Test order {payment['order_id']} | Link {payment['link_id']}"]
    receipt.extend(f"{d.id} | {d.text}" for d in result.evidence)
    receipt.append("Tools used: " + ", ".join(result.tools))
    return dict(report=result.model_dump(), markdown="\n\n".join(receipt))


def cart(s, product, pin, qty, quote, edits=0):
    total = product.price_inr * qty
    budget = s["plan"]["calls"][0]["arguments"]["budget_inr"]
    if qty > product.stock or not 1 <= qty <= 10 or total > min(budget, 10000):
        raise ValueError("Cart exceeds stock, quantity or budget")
    identity = f"{s['thread']}:{edits}:{product.sku}:{pin}:{qty}:{total}"
    return Mandate(
        id=hashlib.sha256(identity.encode()).hexdigest()[:24],
        sku=product.sku,
        name=product.name,
        pin=pin,
        quantity=qty,
        unit_inr=product.price_inr,
        total_inr=total,
        market=quote,
    ).model_dump()


def build(call, planner=route, path=None):
    saver = SqliteSaver(
        sqlite3.connect(path or HOME / "checkpoints.sqlite", check_same_thread=False)
    )

    def plan(s):
        reason = reject(s["task"])
        if reason:
            return finish(s, "blocked", reason)
        if question := clarify(s["task"], CATALOG_WORDS):
            return finish(s, "clarify", question)
        match = re.search(r"\bpin\s*(\d+)\b", normalize(s["task"]))
        if match and not re.fullmatch("[1-9][0-9]{5}", match[1]):
            return finish(s, "clarify", "Enter a valid six-digit delivery PIN.")
        try:
            p, attempts = planner(s["task"], s["mode"], s.get("hint", ""))
        except (
            RuntimeError,
            httpx.HTTPError,
            ValueError,
            KeyError,
            IndexError,
            TypeError,
        ) as exc:
            log.warning("Planner unavailable: %s", type(exc).__name__)
            return {
                **finish(
                    s, "failed", "Check model configuration and inference service."
                ),
                "attempts": s.get("attempts", []),
            }
        update = {"attempts": s.get("attempts", []) + attempts}
        if not p:
            if not s.get("hint"):
                return {
                    **update,
                    "hint": "The plan was invalid. Return the complete JSON object from the example, including quantity, reason and confidence. Use 10000 if no budget is provided.",
                }
            return {**update, **finish(s, "failed", "Invalid planner output")}
        if p.intent in ("refuse", "clarify"):
            return {
                **update,
                **finish(s, "blocked" if p.intent == "refuse" else "clarify", p.reason),
            }
        if p.intent in ("shop", "discover"):
            if reason := mismatch(s["task"], p):
                return {**update, **finish(s, "clarify", reason)}
            limits = budgets(s["task"])
            if limits:
                search = p.calls[0].arguments
                search.budget_inr = min(search.budget_inr, *map(int, limits))
                if search.budget_inr < 1:
                    return {
                        **update,
                        **finish(s, "blocked", "Budget must be positive."),
                    }
        steps = [c.name for c in p.calls]
        if p.intent == "shop":
            steps += [
                "compare_market_price",
                "check_store_policy",
                "review cart",
                "await approval",
                "test checkout",
            ]
        return {**update, "steps": steps, "plan": p.model_dump()}

    def invoke(thread, tool):
        for attempt in range(3):
            start = time.perf_counter()
            try:
                data = call(tool.name, tool.arguments.model_dump())
            except (RuntimeError, TimeoutError, httpx.HTTPError) as exc:
                audit(
                    thread,
                    "tool_error",
                    dict(tool=tool.name, attempt=attempt + 1, error=type(exc).__name__),
                )
                if attempt == 2:
                    raise
                time.sleep(0.1 * (attempt + 1))
            else:
                audit(
                    thread,
                    "tool",
                    dict(
                        tool=tool.name,
                        ms=round((time.perf_counter() - start) * 1000, 1),
                    ),
                )
                return data

    def research(s):
        calls = Plan.model_validate(s["plan"]).calls
        names = s.get("tools", []) + [c.name for c in calls]
        state = {**s, "tools": names}

        def run(tool):
            return invoke(s["thread"], tool)

        def missing(message):
            if s.get("hint"):
                return {"tools": names, **finish(state, "clarify", message)}
            return {
                "tools": names,
                "hint": message
                + " Use only details in the original request, otherwise clarify.",
            }

        try:
            if s["plan"]["intent"] == "policy":
                docs = TypeAdapter(list[Evidence]).validate_python(
                    run(calls[0])["evidence"]
                )
                if not docs:
                    return missing("No policy evidence")
                state["evidence"] = [docs[0].model_dump()]
                return {
                    "tools": names,
                    **finish(
                        state, "policy", "Closest policy passage. Check applicability."
                    ),
                }
            query, pin = [c.arguments for c in calls]
            if pin.pin not in re.findall(r"\b[1-9][0-9]{5}\b", s["task"]):
                return missing("Enter a valid six-digit delivery PIN.")
            qty = s["plan"]["quantity"]
            explicit = re.search(
                r"\b(\d+)\s*(?:units?|pieces?|pcs|x\b)", normalize(s["task"])
            )
            if explicit and int(explicit[1]) != qty:
                return missing("Confirm the requested quantity.")
            with ThreadPoolExecutor(max_workers=2) as pool:
                found, location = pool.map(run, calls)
            addr = Address.model_validate(location)
            if (
                addr.pin != pin.pin
                or not addr.serviceable
                or addr.source == "unavailable"
            ):
                return {
                    "tools": names,
                    **finish(state, "blocked", "Delivery could not be verified."),
                }
            products = TypeAdapter(list[Product]).validate_python(found["items"])
            terms = words(query.query)
            if any(
                ITEMS.get(p.sku) != p
                or not terms
                or not terms <= words(p.name + " " + p.sku)
                or p.price_inr > query.budget_inr
                for p in products
            ):
                raise ValueError("Catalog item does not match the request")
            if not terms or not terms <= words(s["task"]):
                return missing("Confirm the requested product.")
            options = [p for p in products if p.stock >= qty]
            if not options:
                return missing("No matching in-stock product.")
            p = min(options, key=lambda item: item.price_inr)
            if p.price_inr * qty > min(10000, query.budget_inr):
                return {
                    "tools": names,
                    **finish(state, "blocked", "Cart exceeds budget or policy cap."),
                }
            if s["plan"]["intent"] == "discover":
                return {
                    "tools": names,
                    **finish(
                        state,
                        "found",
                        f"{p.name} | INR {p.price_inr} each | Delivery to {pin.pin}",
                    ),
                }
            more = [
                validate_call(
                    {"name": "compare_market_price", "arguments": {"sku": p.sku}}
                ),
                validate_call(
                    {
                        "name": "check_store_policy",
                        "arguments": {"question": "cart cap", "topic": "ap2"},
                    }
                ),
            ]
            names.extend(c.name for c in more)
            quote = Quote.model_validate(run(more[0]))
            if quote.sku != p.sku or quote.beats_market != (
                None if quote.lowest_inr is None else p.price_inr < quote.lowest_inr
            ):
                raise ValueError("Market price mismatch")
            docs = TypeAdapter(list[Evidence]).validate_python(run(more[1])["evidence"])
            cap = [d for d in docs if d.id == "ap2-1"]
            if (
                len(cap) != 1
                or cap[0].topic != "ap2"
                or cap[0].text
                != ("The cart total must not exceed INR 10000 including GST.")
            ):
                raise ValueError("Required policy unavailable")
            return dict(
                mandate=cart(s, p, pin.pin, qty, quote.model_dump()),
                tools=names,
                evidence=[
                    d.model_dump() for d in docs if d.id in ("ap2-1", "ap2-2", "ap2-3")
                ],
            )
        except (
            ValueError,
            KeyError,
            TypeError,
            RuntimeError,
            TimeoutError,
            httpx.HTTPError,
        ) as exc:
            log.warning("Research error: %s", type(exc).__name__)
            return {
                "tools": names,
                **finish(
                    state, "failed", "Tool error or invalid evidence. Checkout stopped."
                ),
            }

    def gate(s):
        m = s["mandate"]
        product = ITEMS[m["sku"]]
        if not allowed(s["buyer"], s["thread"]):
            return finish(s, "blocked", "Session checkout limit reached.")
        if (
            cart(s, product, m["pin"], m["quantity"], m["market"], s.get("edits", 0))
            != m
        ):
            return finish(s, "blocked", "Mandate changed")
        decision = Decision.model_validate(interrupt(m))
        if decision.mandate_id != m["id"] or decision.action == "cancel":
            return finish(s, "cancelled", "No checkout requested.")
        if decision.action == "edit":
            edits = s.get("edits", 0) + 1
            try:
                changed = cart(
                    s, product, m["pin"], decision.quantity, m["market"], edits
                )
            except ValueError as exc:
                return finish(s, "blocked", str(exc))
            return dict(approved=False, edits=edits, mandate=changed)
        return {"approved": decision.approved}

    def checkout(s):
        if s.get("approved") is not True or not allowed(
            s["buyer"], s["thread"], reserve=True
        ):
            return finish(s, "blocked", "Approval or velocity check failed.")
        m = s["mandate"]
        names = s["tools"].copy()
        results = []
        try:
            for tool, suffix in (
                ("create_order", "order"),
                ("create_payment_link", "link"),
            ):
                names.append(tool)
                result = call(
                    tool, dict(amount_inr=m["total_inr"], key=m["id"] + "-" + suffix)
                )
                if (
                    not isinstance(result, dict)
                    or type(result.get("amount")) is not int
                    or result["amount"] != m["total_inr"] * 100
                    or not isinstance(result.get("id"), str)
                    or not result["id"]
                ):
                    raise ValueError("Payment mismatch")
                audit(s["thread"], tool, {"id": result["id"], "mandate": m["id"]})
                results.append(result)
            order, link = results
            simulated = link.get("simulated") is True
            if (order.get("simulated") is True) != simulated:
                raise ValueError("Mixed checkout modes")
            if not simulated and not str(link.get("url", "")).startswith("https://"):
                raise ValueError("Missing payment link")
            payment = Payment(
                order_id=order["id"], link_id=link["id"], url=link["url"]
            ).model_dump()
            return finish(
                {**s, "tools": names},
                "simulated" if simulated else "payment_pending",
                "Simulation only."
                if simulated
                else "Test link created. Payment is unconfirmed.",
                payment,
            )
        except (
            RuntimeError,
            TimeoutError,
            ValueError,
            KeyError,
            TypeError,
            httpx.HTTPError,
        ) as exc:
            log.warning("Checkout error: %s", type(exc).__name__)
            audit(
                s["thread"],
                "checkout_error",
                {"tool": names[-1], "error": type(exc).__name__},
            )
            return finish(
                {**s, "tools": names},
                "failed",
                "Check the payment audit before retrying.",
            )

    graph = StateGraph(State)
    for key, node in [
        ("planner", plan),
        ("research", research),
        ("gate", gate),
        ("checkout", checkout),
    ]:
        graph.add_node(key, node)
    graph.add_edge(START, "planner")
    graph.add_conditional_edges(
        "planner",
        lambda s: (
            END if s.get("report") else "research" if s.get("plan") else "planner"
        ),
    )
    graph.add_conditional_edges(
        "research",
        lambda s: END if s.get("report") else "gate" if s.get("mandate") else "planner",
    )
    graph.add_conditional_edges(
        "gate",
        lambda s: (
            END
            if s.get("report")
            else "checkout"
            if s.get("approved") is True
            else "gate"
        ),
    )
    graph.add_edge("checkout", END)
    return graph.compile(checkpointer=saver)
