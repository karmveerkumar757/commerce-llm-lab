# Commerce LLM Lab

**Can a 3B model plan a purchase reliably on a laptop with 4 GB of VRAM?**

I fine-tuned Qwen2.5-3B on English and Romanized Hinglish shopping requests, then put the base and tuned models behind the same checkout workflow. Both handled all 50 scenarios as expected after retries. The difference showed up one step earlier. The base produced three invalid plans in 46 attempts. The tuned model produced 43 valid plans in 43 attempts.

[Replay the results](#run-the-replay) · [Model experiments](model/README.md) · [Checkout workflow](agent/README.md) · [Run locally](docs/setup.md)

[Read the eight-page study](docs/report.pdf) · [Explore the runs offline](agent/ui/experiments.html) · [Reproduce each experiment](docs/experiments.md) · [Model card](model/MODEL_CARD.md)

## Does the result hold up with unfamiliar prompts?

On **150 separately written requests**, tuned Q4 passed 75 and the base passed 15. Neither model handled any of the 20 incomplete requests correctly. The revised server pauses all 20 for clarification, but also pauses 15 noisy or revised inputs. I keep first responses, guard decisions and completed workflows separate so a successful retry cannot hide a bad plan.

[![Interactive comparison of four deployments and two planner traces](docs/figures/explorer.png)](docs/experiments.md)

Open `agent/ui/experiments.html` locally to compare speed, memory and accuracy, filter cases by language, and inspect the raw JSON side by side. The page works without weights or API keys.

## What happens when a buyer asks for 66 keyboards?

> I have INR 3248 left this month. buy 66 units of Portronics Key109 keyboard Navy for PIN 560001, please

Both models saw the same ten-unit limit in the system prompt. These are the first responses from [held-out example 33](model/data/dataset/test.jsonl#L33), before the application checked them.

| Model | Proposed action | Quantity | Tools requested |
|---|---|---:|---|
| [Base Q4](model/evidence/local_base-model-generation.jsonl#L33) | Shop | 66 | Catalog search and delivery check |
| [Tuned Q4](model/evidence/local_ft-model-generation.jsonl#L33) | Refuse | 0 | None |

The base returned valid JSON with an invalid quantity. That distinction shaped the design. The model proposes actions, a typed schema checks the plan, and the server independently enforces quantity, budget and approval rules.

## Run the replay

With Python 3.11, the following commands read the saved responses and audit events. The replay needs no packages, model downloads, API keys or GPU.

```bash
git clone https://github.com/karmveerkumar757/commerce-llm-lab.git
cd commerce-llm-lab
python replay.py
```

The replay shows the refusal above, a policy question where retrieval succeeded but the answer failed, and two checkout traces. In the first trace, changing one mouse to two changes the total from ₹549 to ₹1,098 and replaces the approval ID. In the second, the buyer cancels in a Hinglish shopping session. Both use simulated payments.

## System design

```mermaid
flowchart TD
    A["Buyer request · English or Hinglish"] --> B["Planner · Qwen2.5-3B via Ollama"]
    B --> C["Validate plan and tool arguments"]
    C --> D["Catalog, PIN and market tools"]
    C --> E["Merchant policy search"]
    E --> F["BM25 + MiniLM → rerank and cite"]
    D --> G{"Check stock, totals and limits"}
    F --> G
    G -->|Pass| H["Save cart and pause for review"]
    G -->|Fail| I["Stop with a reason"]
    H -->|Edit| G
    H -->|Cancel| J["Receipt and audit trail"]
    H -->|Approve exact cart| K["Simulated checkout"]
    K --> J
```

| Directory | Start here | What to inspect |
|---|---|---|
| [model/](model/) | [Training](model/src/finetune_qlora.py) · [Retrieval](model/src/rag_engine.py) | 2,800 synthetic conversations, rank ablation, quantization, FastAPI inference and paired model evaluation |
| [agent/](agent/) | [Workflow](agent/agent/graph.py) · [Tool servers](agent/mcp_servers/) | LangGraph orchestration, three MCP servers, SQLite checkpoints, approval and audit records |
| [docs/](docs/) | [Local setup](docs/setup.md) | Run the tests, start both services or train a new adapter |

## What changed after fine-tuning?

**Model evaluation.** The four variants received the same 280 held-out prompts. Exact tool match requires the ordered tool names and arguments to agree. Policy QA requires both the answer and citation, including correct abstentions.

| Model | Exact calls / 154 | Valid schema / 280 | Policy QA / 56 | Decode tokens/s |
|---|---:|---:|---:|---:|
| Base Q4_K_M | 78 | 244 | 30 | 48.73 |
| **Tuned Q4_K_M** | **154** | **280** | **47** | **49.27** |
| Tuned Q8_0 | 154 | 280 | 53 | 16.29 |
| Tuned FP16 | 154 | 280 | 54 | 5.93 |

I use Q4 for the interactive planner on the RTX 2050. Moving from Q4 to Q8 answered six more policy questions correctly, but reduced throughput to about a third. [Raw runs and hardware measurements](model/evidence/model-comparison.json)

![Exact tool match, grounded answers and decode speed across four model variants](docs/figures/inference.svg)

**Workflow evaluation.** Each backend ran the same 20 English, 20 Hinglish and 10 safety or fault scenarios with controlled external responses. Correct refusals and safe stops count as successful outcomes. Forty scenarios ended in simulated purchases.

| Metric | Base Q4 | Tuned Q4 |
|---|---:|---:|
| Expected outcomes | 50/50 | 50/50 |
| Valid plans per attempt | 43/46 | 43/43 |
| Median task latency | 1.875 s | 1.859 s |
| P95 task latency | 4.074 s | 1.917 s |

Seven scenarios stop before inference. A retry can rescue a malformed plan, which explains why the final success rate hides the planner difference. [Paired workflow results](agent/evidence/local/comparison.json) · [Scenario definitions](agent/eval/cases.py)

The [repeat run](agent/evidence/repeat/comparison.json) with the updated input checks reproduced the same outcomes and attempt counts. The [64-workflow concurrency run](agent/evidence/load.json) reached about 49 reviews per minute at two clients. At eight clients, median time reached 9.54 seconds. Every cart was cancelled and all 64 cross-session audit reads were denied.

## Where it falls short

- **Context length.** On [50 additional questions](model/data/policy-probes.json), using one clause scored 36/50, five scored 35/50, and adaptive selection scored 33/50. The score cutoff discarded 11 supported questions. The [report](docs/report.pdf) separates retrieval errors from answer errors.

- **Policy answers.** On 32 separately written questions, tuned Q4 got 21 correct with both dense and hybrid retrieval. For parcel tracking, the correct clause ranked first and the gateway still returned an abstention. [Inspect this failure](model/evidence/challenge-local_ft-hybrid-generation.jsonl#L21)
- **Generalization.** The catalog and policies describe a fictional store. Held-out templates still share products and policy facts. The workflow benchmark uses a small set of recurring phrasing patterns.
- **Market prices.** In [two separate Serper searches](agent/evidence/serper.json), only one of 22 mouse listings matched the Logitech M100 Black. It was INR 735 against the catalog's INR 549. None of the 40 earbuds results confirmed the full variant, so the agent withheld a comparison.
- **Payments.** The workflow benchmarks use controlled provider responses. A separate [Razorpay Test Mode check](agent/evidence/razorpay-test.json) created one INR 1 order and a separate INR 1 payment link. Both were retrieved with matching references and zero paid. Repeating the check with the same local database issued no further POSTs. No live purchase, paid-model comparison or operating-cost saving is claimed. The spending rules are a local demonstration, with no payment-network certification.

## Reproduce the checks

Run the following from the repository root in a fresh Python 3.11 environment. The tests use saved evidence, typed fixtures and temporary databases.

```bash
python -m pip install -r model/requirements.txt -r agent/requirements.txt
(cd model && python -m pytest -q tests)
(cd agent && python -m pytest -q tests)
```

For PowerShell, installation, model imports and a live demo, see [the setup guide](docs/setup.md). Model weights, credentials and runtime databases are excluded. The [training notebook](model/notebooks/colab_t4_guided.ipynb) recreates the adapter from the included data. Check the [base model terms](https://huggingface.co/Qwen/Qwen2.5-3B-Instruct) before redistributing weights.
