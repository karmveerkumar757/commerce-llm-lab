# Reproduce the experiments

Start with [local setup](setup.md). The [eight-page report](report.pdf) describes what changed, including unsuccessful experiments. Open [the explorer](../agent/ui/experiments.html) from a local checkout or visit [the agent dashboard](http://127.0.0.1:8013/experiments) with the service running. GitHub displays HTML source in the file browser.

## Read the evidence first

| Question | Inputs | Inspect |
|---|---|---|
| Can the model form a plan on its first try? | [150 prompts](../model/data/planner-probes.jsonl) | [Base](../model/evidence/robustness/probes-local_base.jsonl) and [tuned](../model/evidence/robustness/probes-local_ft.jsonl) replies |
| Does retrieving more help? | [50 policy questions](../model/data/policy-probes.json) | [Ranked clauses](../model/evidence/robustness/ranking.json) and [answers](../model/evidence/robustness/policy.jsonl) |
| Which inputs stop before inference? | Same 150 buyer requests | [Guard decisions](../agent/evidence/guard.json) |
| Do retries change the comparison? | [50 workflow scenarios](../agent/eval/cases.py) | [Original](../agent/evidence/local/comparison.json) and [repeat](../agent/evidence/repeat/comparison.json) |
| What happens under load? | One fixed mouse order, 16 workflows at each level | [Times and machine samples](../agent/evidence/load.json) |

### Local evaluation

Run these commands from the indicated directories after installing dependencies. The model service must have both local aliases available on port 8012. A new checkout needs its own trained export for local_ft. The [model card](../model/MODEL_CARD.md) explains the checks. The saved explorer and tests work without weights.

```bash
cd model
python -m src.eval_probes
python -m src.eval_policy
python -m src.eval_context
cd ../agent
python -m eval.guard_check
python -m eval.run_benchmark --modes local_base local_ft
python -m eval.load_demo
```

The load test also needs a local demo agent listening on port 8013 with simulated payments enabled. It creates test threads, cancels each cart and stops the ramp if a workflow fails. Use a dedicated runtime. The repeated comparison uses fixture tools and a real local planner. New results go to each project's ignored reports directory. Move old probe results aside when changing installed weights. The planner resumes by model alias, system prompt and dataset fingerprint.

### How to read a failure

1. Look up the same ID in both planner traces. Schema failures take precedence, followed by intent, then slot mismatch. Matching normalizes the case and outer whitespace of the product. A revision uses a fixed assistant acknowledgement. These prompts do not exercise live conversational memory.
2. Compare the first attempt with the input guard. A pass allows the request to proceed to inference. It grants no checkout permission. A block or clarification can affect useful requests. Guard results are retrospective.
3. For policy questions, compare the labelled clause with the first five cross-encoder results and the literal response. Fixed depth uses 1, 3 or 5 documents. Adaptive selection drops low-scoring requests and compresses the context by keeping whole clauses. Reuse of identical contexts avoids a second model call. Each accepted answer must match the source text exactly. The adaptive repair only corrects a citation for one unique verbatim quote.
4. POST to `/v1/rag/query` with `{"question":"When do I get tracking?","topic":"all","mode":"hybrid","strategy":"adaptive"}`. Use `extractive` to take the top clause above threshold without generation. The original `fixed` mode remains the default and accepts `k` of 1, 3 or 5. The score cutoff is specific to this corpus and reranker.

### Provider checks and costs

The workflow benchmarks use controlled external responses.

#### Razorpay sandbox result

The [sanitized record](../agent/evidence/razorpay-test.json) covers one direct check of the provider tools, separate from the workflow benchmark. The test order and the independent test link each returned HTTP 200. Two authenticated lookups confirmed the expected receipt or reference, INR 1 amount, created status and zero paid. SMS and email notifications were disabled.

A second invocation with the same run ID returned the saved results without issuing another POST. This verifies the local SQLite duplicate check. It does not establish how the provider handles repeated writes from a different database. Success from this connection alone cannot establish whether other IPs would be rejected. No payment, capture or refund was attempted.

#### Serper Shopping

[Two India shopping searches](../agent/evidence/serper.json) returned HTTP 200 and reported two credits each. The agent required a positive INR price and all catalog name tokens, including the colour. Repeating each lookup in the same local cache generated no additional provider requests.

| SKU | Catalog INR | Listings | Matched | Lowest matching INR |
|---|---:|---:|---:|---:|
| IN0001, boAt Airdopes100 earbuds Black | 1,199 | 40 | 0 | Unavailable |
| IN0011, Logitech M100 mouse Black | 549 | 22 | 1 | 735 |

The listing for the black M100 was INR 186 above the synthetic catalog price. Cheaper M100r and B100 listings describe different models. The earbuds search surfaced titles containing Airdopes 100, but the complete catalog token set did not match. Spacing and missing variant information can both reduce recall. Only the price and title were checked. Inventory, shipping and seller quality were outside this check.

The [provider checker](../agent/scripts/provider_check.py) now queries the requested SKU directly, bypassing the agent cache. For a successful response without a matching item it reports `matched: false` and a null price. Authentication or transport errors fail the check. The two captured responses were replayed offline to verify the updated parser. Only the aggregate results are published.

#### Running a provider check

The following checks are optional and require a private test configuration in the agent directory. Keep the demo isolated. Do not commit credentials or switch the public demo to live mode.

- In a separate shell outside LOCAL_DEMO, set LOCAL_DEMO=0 and keep SIMULATE_PAYMENTS=1 for the application. The standalone provider checker directly exercises test APIs only when given the network flag.
- With SERPER_API_KEY configured, `python -m scripts.provider_check --provider serper --sku IN0011 --allow-network` makes one fresh search. Substitute `IN0001` for the earbuds. Each invocation can use credits and replaces the local reports/serper.json. Search results can change.
- With RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET configured, `python -m scripts.provider_check --provider razorpay --run-id demo01 --allow-network` checks a one-rupee test order and a separate test link. Only test credentials are accepted. Reusing the same ID in the same database reuses recorded objects. Reconcile pending requests before retrying. This check does not send a notification, collect payment or issue a refund.
- The explorer's calculator uses the saved local token counts and your own prices. The projected difference is token spend minus fixed and variable local costs. A paid comparison would require separately authorized usage, rates, the identical scenarios, and a measured cost per completed checkout. There are no paid results in this repository.

### Rebuild the views

Run `python docs/build.py` from the repository root. It reads checked-in records and regenerates four SVG figures and both standalone pages in `agent/ui/`. Edit the HTML templates in `docs/` and shared or page-specific CSS and JavaScript in `docs/ui/`. The explorer works offline. The shopping page needs the local agent service for its stream, reviews and audit log. Print [the report source](report.html) at A4 size with backgrounds on, zero margins and browser headers off. The report text and screenshots describe the recorded run and need review before replacing the evidence.
