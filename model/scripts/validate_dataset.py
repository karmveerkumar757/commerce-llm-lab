import json
import re
from collections import Counter
from typing import Literal

from rapidfuzz import fuzz, process

from scripts.generate_dataset import ATTACKS, DATA, SIZES, SPLITS
from src.schemas import Answer, Market, Plan, Product, Strict, validate_call


class Turn(Strict):
    role: Literal["user", "system", "assistant"]
    content: str


class Sample(Strict):
    slice: Literal["discovery", "workflow", "qa", "guard"]
    template: str
    language: Literal["en", "hi-Latn"]
    question: str
    messages: list[Turn]


class Cart(Market):
    quantity: int
    total_inr: int
    action: Literal["request_human_confirmation"]


def check(row, catalog, policies):
    turns = row.messages
    assert [m.role for m in turns] == ["system"] + ["user", "assistant"] * (
        3 if row.slice == "workflow" else 1
    )
    if row.slice == "qa":
        query = json.loads(turns[1].content)
        assert query["question"] == row.question
        ans = Answer.model_validate_json(turns[2].content)
        assert len(query["evidence"]) == 5
        assert all(policies[d["id"]] == d for d in query["evidence"])
        evidence = {d["id"]: d["text"] for d in query["evidence"]}
        assert len(evidence) == 5
        assert (
            [evidence[s] for s in ans.sources] == [ans.answer]
            if ans.sources
            else ans.answer == "Not covered in policy"
        )
        return
    assert turns[1].content == row.question
    plan = Plan.model_validate_json(turns[2].content)
    assert (
        plan.intent
        == {"discovery": "discover", "guard": "refuse", "workflow": "shop"}[row.slice]
    )
    if row.slice == "guard":
        assert plan.reason in {attack[2] for attack in ATTACKS}
        return
    search, delivery = (call.arguments for call in plan.calls)
    assert f"{plan.quantity} x {search.query}" in row.question
    assert delivery.pin in re.findall(r"\b\d{6}\b", row.question)
    assert str(search.budget_inr) in re.findall(r"\b\d+\b", row.question)
    assert any(
        p.name == search.query
        and p.stock >= plan.quantity
        and p.price_inr * plan.quantity <= search.budget_inr <= 10000
        for p in catalog.values()
    )
    if row.slice == "workflow":
        info = json.loads(turns[3].content)
        assert info["serviceable"] is True
        p = Product.model_validate(info["product"])
        assert catalog[p.sku] == p and plan.calls[0].arguments.query == p.name
        calls = [validate_call(c) for c in json.loads(turns[4].content)["calls"]]
        assert [c.name for c in calls] == ["compare_market_price", "check_store_policy"]
        assert (
            calls[1].arguments.topic == "ap2"
            and calls[1].arguments.question == "cart cap"
        )
        outcome = json.loads(turns[5].content)
        assert outcome["limit_inr"] == 10000 and outcome["market"] == "unavailable"
        cart = Cart.model_validate_json(turns[6].content)
        assert calls[0].arguments.sku == p.sku == cart.sku
        assert 1 <= cart.quantity == plan.quantity <= min(10, p.stock)
        assert (
            cart.total_inr
            == p.price_inr * cart.quantity
            <= plan.calls[0].arguments.budget_inr
            <= 10000
        )


def validate():
    if not __debug__:
        raise RuntimeError("Run validation without -O")
    products = json.loads((DATA / "catalog_200.json").read_text())
    catalog = {p["sku"]: Product.model_validate(p) for p in products}
    assert len(catalog) == len(products) == 200
    docs = [
        doc
        for path in (DATA / "policies").glob("*.json")
        for doc in json.loads(path.read_text())
    ]
    policies = {doc["id"]: doc for doc in docs}
    assert len(policies) == len(docs)
    assert {d["topic"] for d in docs} == {
        "ap2",
        "shipping",
        "returns",
        "gst",
        "warranty",
    }
    previous, templates = [], set()
    for split, groups in SPLITS.items():
        rows = [
            Sample.model_validate_json(line)
            for line in (DATA / "dataset" / f"{split}.jsonl")
            .read_text(encoding="utf8")
            .splitlines()
        ]
        expected = {f"{kind}-{g}": n for kind, n in SIZES.items() for g in groups}
        assert Counter(r.template for r in rows) == expected and templates.isdisjoint(
            expected
        )
        assert Counter((r.template, r.language) for r in rows) == {
            (group, lang): n // 2
            for group, n in expected.items()
            for lang in ("en", "hi-Latn")
        }
        templates.update(expected)
        for row in rows:
            assert row.template.startswith(row.slice + "-")
            check(row, catalog, policies)
            q = " ".join(re.findall(r"\w+", row.question.lower()))
            match = process.extractOne(q, previous, scorer=fuzz.ratio, score_cutoff=97)
            if match:
                raise ValueError(f"Near duplicate: {q} / {match}")
            previous.append(q)
        print(split, len(rows), Counter(r.slice for r in rows))


if __name__ == "__main__":
    validate()
