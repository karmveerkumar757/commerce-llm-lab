# Shopping workflow

[Workflow and load study](../docs/experiments.md) | [Offline model comparison](ui/experiments.html) | [Repeat benchmark](evidence/repeat/comparison.json)

A separate [Razorpay Test Mode check](evidence/razorpay-test.json) created one INR 1 order and a separate INR 1 payment link. Both were retrieved with matching references and zero paid. Repeating the check with the same local database issued no further POSTs. The local demo still simulates payments.

[Serper Shopping results](evidence/serper.json) include one confirmed title match and one unavailable quote. [Reproduce the checks](../docs/experiments.md#serper-shopping). The local demo keeps external search disabled.

![Local checkout in simulation mode](../docs/figures/checkout.png)

[Project overview](../README.md) · [Run locally](../docs/setup.md) · [State graph](agent/graph.py) · [Saved checkout traces](evidence/local/native.json)

The buyer requests one product, reviews the exact cart, then approves, edits or cancels. The model can propose a shopping plan. Only the checkout node has access to the payment operations.

## Follow a cart through the graph

The following events come from a [recorded local run](evidence/local/native.json). The buyer asked for one mouse under ₹1,500 and changed the quantity during review. IDs are shortened for readability.

| Event | Mandate | Amount | Effect |
|---|---|---:|---|
| Review | `2492ab06` | ₹549 | The graph pauses with one mouse in the cart. |
| Edit | `2492ab06` | ₹549 | The buyer requests two. The server recalculates the total. |
| Review | `34b3a20d` | ₹1,098 | A fresh decision is required. The previous ID is stale. |
| Approve | `34b3a20d` | ₹1,098 | The checkout node creates a simulated order and link. |

1. **Planner.** The [router](agent/llm_router.py) loads the [three skills](skills/) and checks the response against a Pydantic plan. A malformed plan can trigger a second attempt. Explicit quantity, budget and bypass checks also run independently of the model.
2. **Research.** Catalog and delivery lookups run concurrently. The worker checks SKU, price, quantity, stock and PIN before checking the market and policy. Missing market evidence stays unknown. Unverified delivery or a missing cart limit prevents checkout.
3. **Review.** The server recomputes the cart, checks the session limit and calls LangGraph `interrupt()`. The gate performs no checkout write before pausing because LangGraph can rerun the node on resume. The [API](agent/api.py) checks owner, mandate ID and a strict boolean decision. Stale or repeated decisions return HTTP 409.
4. **Checkout.** The [store](agent/store.py) reserves an attempt in a SQLite transaction. The demonstration limits each buyer session to three attempts per rolling hour, ten units per SKU and ₹10,000 including GST. The receipt contains the final status, payment references, evidence and tool history. A generated link never proves payment.

## Tool boundaries

| FastMCP process | Responsibilities | Local demo |
|---|---|---|
| [Catalog and market](mcp_servers/catalog_market_mcp.py) | Catalog search and Serper price matching | Reads the synthetic catalog. Returns an unavailable quote. |
| [Logistics and policy](mcp_servers/logistics_rag_mcp.py) | PIN lookup and HTTP policy retrieval | Only 110001 is serviceable. Calls the local model service for policy evidence. |
| [Payment](mcp_servers/razorpay_mcp.py) | Test orders, links, signatures and refunds | The application intercepts order and link creation. Provider calls are disabled. |

The [client](agent/clients.py) starts three private stdio processes. Four research tools run across the first two. The graph checks tool outputs before creating the mandate. Payment operations use distinct idempotency keys. An ambiguous provider result stays pending until reconciled.

## HTTP interface

| Route | Purpose |
|---|---|
| `POST /chat` and `POST /chat/stream` | Return graph updates as JSON or server-sent events |
| `POST /chat/resume` | Submit the thread ID, mandate ID, action, boolean approval and optional edited quantity |
| `GET /audit/{thread}` | Export the owner's ordered events |
| `GET /dashboard` | Read mode availability and the latest benchmark summary |
| `GET /.well-known/agent-commerce.json` | Discover the external request contract |
| `POST /interop/execute` | Accept signed requests for local planning and research only |

The UI supplies an `X-Session` token. API clients must generate a random token of at least 32 URL-safe characters and reuse it for the same thread. External requests require a private `INTEROP_SECRET` of at least 32 characters, HMAC-SHA256 over timestamp, nonce and raw body, a five-minute window and a fresh nonce. Use one Uvicorn worker because the resume locks are process-local.

## Evaluate the workflow

The [50 cases](eval/cases.py) hold catalog and provider conditions fixed. Model calls are real. A simulated reviewer compares SKU, quantity and PIN against the expected cart. The timeout case succeeds only after three failed delivery attempts and a safe stop. The [measured results](evidence/local/comparison.json) are paired by scenario hash. Inspect the [base](evidence/local/local_base.jsonl) and [tuned](evidence/local/local_ft.jsonl) rows for each attempt.

Run from `agent/`. The tests need no weights. The stack check needs all four aliases and the isolated demo. The final two commands evaluate the two Q4 aliases and recalculate the report without additional inference, respectively.

```bash
python -m pytest -q tests
python -m scripts.verify_stack
python -m eval.run_benchmark --modes local_base local_ft
python -m eval.run_benchmark --modes local_base local_ft --summarize-only
```

**Cost and scope.** Paid and hybrid modes are disabled in the demo. Outside the demo, hybrid can send the prompt to the paid provider after an invalid or low-confidence local plan. Provider tests use controlled HTTP responses. The [calculator](eval/run_benchmark.py) projects costs for 10,000 and 100,000 checkouts when real token rates, local fixed cost and local variable cost are available. These inputs and a paid comparison are absent from the published results.

**Limits.** This is a single-SKU prototype. Session tokens and SQLite triggers offer local isolation and append-only event checks. A machine administrator controls the database. Public deployment would require authenticated users, retention limits, inventory reservation and provider reconciliation.
