"""Private stdio server. Never expose payment tools to model-generated calls."""

import hashlib
import hmac
import json
import os
import re

import httpx
from mcp.server.fastmcp import FastMCP

from agent.store import db

mcp = FastMCP("razorpay-test")


def credentials():
    if os.getenv("LOCAL_DEMO") == "1":
        raise ValueError("Payment provider disabled in local demo")
    key, secret = os.getenv("RAZORPAY_KEY_ID", ""), os.getenv("RAZORPAY_KEY_SECRET", "")
    if not key.startswith("rzp_test_") or not secret:
        raise ValueError("Razorpay test credentials required")
    return key, secret


def post_once(path, body, key):
    auth = credentials()
    if not re.fullmatch(r"[a-zA-Z0-9_-]{8,40}", key):
        raise ValueError("Invalid idempotency key")
    fingerprint = hashlib.sha256(json.dumps([auth[0], path, body], sort_keys=True).encode()).hexdigest()
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT fingerprint,result FROM operations WHERE key=?", (key,)).fetchone()
        if row:
            if row[0] != fingerprint or row[1] is None:
                raise ValueError("Conflicting or pending payment request. Reconcile before retrying.")
            return json.loads(row[1])
        conn.execute("INSERT INTO operations VALUES(?,?,NULL)", (key, fingerprint))
    # Keep pending on ambiguous network failure. A second POST could charge twice.
    res = httpx.post(
        "https://api.razorpay.com/v1/" + path,
        auth=auth,
        headers={"Idempotency-Key": key},
        json=body,
        timeout=10,
    )
    res.raise_for_status()
    obj = res.json()
    result = {
        "id": obj["id"],
        "amount": obj["amount"],
        "status": obj["status"],
        "url": obj.get("short_url"),
    }
    if result["amount"] != body["amount"]:
        raise ValueError("Amount mismatch")
    with db() as conn:
        conn.execute("UPDATE operations SET result=? WHERE key=?", (json.dumps(result), key))
    return result


def paise(amount_inr):
    if type(amount_inr) != int or not 1 <= amount_inr <= 10000:
        raise ValueError("Outside permitted amount")
    return amount_inr * 100


@mcp.tool()
def create_order(amount_inr: int, key: str) -> dict:
    return post_once("orders", dict(amount=paise(amount_inr), currency="INR", receipt=key), key)


@mcp.tool()
def create_payment_link(amount_inr: int, key: str) -> dict:
    return post_once(
        "payment_links",
        dict(
            amount=paise(amount_inr),
            currency="INR",
            reference_id=key,
            description="Test checkout",
            notify={"sms": False, "email": False},
        ),
        key,
    )


@mcp.tool()
def verify_signature(order_id: str, payment_id: str, signature: str) -> dict:
    secret = credentials()[1]
    expected = hmac.new(secret.encode(), f"{order_id}|{payment_id}".encode(), "sha256").hexdigest()
    return {"verified": hmac.compare_digest(expected, signature)}


@mcp.tool()
def test_refund(payment_id: str, amount_inr: int, key: str) -> dict:
    if not re.fullmatch("pay_[A-Za-z0-9]+", payment_id):
        raise ValueError("Invalid test payment ID")
    return post_once(f"payments/{payment_id}/refund", dict(amount=paise(amount_inr)), key)


if __name__ == "__main__":
    mcp.run()
