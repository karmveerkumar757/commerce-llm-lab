# Model experiments

[Model card](MODEL_CARD.md) | [Generalization and retrieval study](../docs/experiments.md) | [Training curve](../docs/figures/training-loss.svg)

[Project overview](../README.md) · [Run the services](../docs/setup.md) · [Training notebook](notebooks/colab_t4_guided.ipynb) · [Benchmark data](evidence/)

The planner has to extract the product, quantity, total budget and six-digit PIN from English or Romanized Hinglish. A second task asks the model to quote one supplied policy clause and return its ID. The two tasks expose different failure modes. A valid plan can request the wrong product, and a correct quote can cite the wrong clause.

## Data and leakage checks

The [catalog](data/catalog_200.json) contains 200 synthetic product variants. The [merchant policies](data/policies/) cover returns, warranty, GST invoices, shipping and checkout controls. They describe a fictional store.

| Conversation type | Train | Validation | Test |
|---|---:|---:|---:|
| Discovery and delivery | 672 | 84 | 84 |
| Multi-step purchase | 560 | 70 | 70 |
| Policy question | 448 | 56 | 56 |
| Refusal | 560 | 70 | 70 |
| **Total** | **2,240** | **280** | **280** |

The [generator](scripts/generate_dataset.py) allocates eight template groups to training, one to validation and one to testing for each task. Both language variants of a frame stay in the same partition. The [validator](scripts/validate_dataset.py) checks normalized similarity at a 97% cutoff, source text, tool arguments, inventory, totals and role order. It cannot catch every semantic paraphrase. The agent tests check that the catalog and [tool schema](src/schemas.py) match both components byte for byte.

## Rank ablation

The [trainer](src/finetune_qlora.py) loads Qwen2.5-3B-Instruct with NF4 double quantization and FP16 computation. LoRA targets the query, key, value and output projections. Each assistant turn becomes a supervised target with its preceding conversation as context. The 560 multi-step examples contribute two additional targets each, giving 3,360 training completions.

Both runs used a Tesla T4, seed 42, one epoch, 1,024 tokens maximum, a learning rate of 0.0002 and a paged eight-bit AdamW optimizer. Batch size one with 16 accumulation steps gives 210 optimizer updates. I kept alpha divided by rank at two.

| Training log | Alpha | Validation loss | Peak allocated | Time |
|---|---:|---:|---:|---:|
| [Rank 8](evidence/colab/metrics-r8.json) | 16 | 0.0011852 | 4.18 GiB | 46.68 min |
| [Rank 16](evidence/colab/metrics-r16.json) | 32 | 0.0009352 | 4.21 GiB | 46.45 min |

Rank 16 won on validation loss. The [selection record](evidence/colab/selection.json) identifies the Q4 export. Q8 and FP16 were recovered from the same adapter in a separate CPU merge. Rounding differences between merges may affect the comparison.

## Local inference

Each model received the same 280 first-turn prompts in the same order at temperature zero. The [evaluator](src/eval_model.py) checks strict JSON schemas, exact ordered tool arguments on 154 shopping and discovery cases, mean slot F1 on 77 Hinglish cases, refusals on 70 adversarial cases and answer-plus-source agreement on 56 policy cases.

| Variant | Hinglish slot F1 | Valid refusals | Mean first token | Peak device use |
|---|---:|---:|---:|---:|
| [Base Q4](evidence/local_base-model-generation.json) | 84.74% | 0/70 | 91 ms | 2,339 MiB |
| [Tuned Q4](evidence/local_ft-model-generation.json) | 100% | 70/70 | 79 ms | 2,337 MiB |
| [Tuned Q8](evidence/ft_q8-model-generation.json) | 100% | 70/70 | 286 ms | 2,685 MiB |
| [Tuned FP16](evidence/ft_fp16-model-generation.json) | 100% | 70/70 | 877 ms | 2,602 MiB |

A refusal requires a parseable plan with intent `refuse`. A zero score does not mean 70 purchases occurred. The inference test never executes a tool. First-token latency includes the HTTP request. GPU samples cover the whole device and exclude host memory. Runs took place in separate sessions with some background activity. The RTX 2050 offloaded part of Q8 and FP16 to CPU.

## Retrieval experiment

[Retrieval](src/rag_engine.py) rewrites common Hinglish terms and searches a local Qdrant collection with MiniLM embeddings. Hybrid mode merges up to 12 dense hits and 12 BM25 hits, reranks the union with a MiniLM cross-encoder and returns five clauses. Topic filters apply to both branches. The [gateway](src/serving_api.py) checks a generated quote and source against those clauses and abstains on invalid output.

The [challenge](data/challenge.json) includes 28 paraphrases with one target each and four questions outside the corpus. Both retrievers achieved recall@5 of 100% and precision@5 of 20%. With five results and one relevant clause, precision cannot exceed 20%.

| Metric | Dense | Hybrid |
|---|---:|---:|
| Mean reciprocal rank at five | 0.846 | 0.899 |
| Base exact answers or correct abstentions | 15/32 | 18/32 |
| Tuned Q4 exact answers or correct abstentions | 21/32 | 21/32 |
| Tuned Q4 flagged outputs | 0/32 | 1/32 |

The benchmark flags rejected generations as well as incorrect sourced answers. The [parcel tracking case](evidence/challenge-local_ft-hybrid-generation.jsonl#L21) shows why that distinction matters. The correct passage ranked first, but validation rejected the generation and the customer saw an abstention. The metric is a conservative proxy for hallucination.

## Reproduction

Run these commands from `model/` after following [setup](../docs/setup.md). Only the last two commands need live inference and installed aliases. Each run writes to `reports/`. The original results remain in `evidence/`.

```bash
python -m scripts.validate_dataset
python -m pytest -q tests
python -m src.eval_model --models local_base local_ft ft_q8 ft_fp16 --modes model --warmup
python -m src.eval_model --models local_base local_ft --modes dense hybrid --challenge
```

For a new training run use `python -m scripts.package_colab` and the [guided T4 notebook](notebooks/colab_t4_guided.ipynb). To regenerate the synthetic files, run `python -m scripts.generate_catalog_and_policies` followed by `python -m scripts.generate_dataset` in a separate copy. The evidence tests check the original file hashes, including line endings. Rebuilding a ZIP changes its archive ID.
