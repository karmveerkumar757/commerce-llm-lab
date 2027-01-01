# Commerce planner · rank 16

A private LoRA adapter for [Qwen2.5-3B-Instruct](https://huggingface.co/Qwen/Qwen2.5-3B-Instruct). It proposes typed shopping actions in English and Romanized Hinglish and selects passages from a fictional store policy. It has no authority to approve orders, issue refunds or establish that money arrived.

## Training and selection

The training split contains 2,240 synthetic conversations. Validation and test each contain 280. Assistant turns become separate completion-only examples. Both ranks used a Tesla T4, NF4 with double quantization, FP16 compute, seed 42, a 1,024-token window, learning rate 0.0002 and one epoch. LoRA targets the query, key, value and output projections with alpha twice the rank and dropout 0.05.

Rank 16 scored 0.000935 validation loss against 0.001185 for rank 8. The lower loss selected rank 16 before test evaluation. [Training records](evidence/colab/) include histories for both runs. The narrow gap and recurring templates limit what this says about generalization.

## Evaluation and limitations

On the original 280 prompts, tuned Q4 produced 154/154 exact tool sequences and 47/56 grounded policy answers. [Full model comparison](evidence/model-comparison.json) and [independent probes](evidence/robustness/) cover different distributions. Treat missing fields, corrections, prompt injection and unfamiliar wording as high-risk inputs. Validate every proposed tool, check inventory and amount on the server, and require a new approval after edits. Use simulated checkout for demonstrations.

## Private export

Keep the final r16/adapter directory outside source control. Use the full digest printed at the start of the CPU export, from a trusted copy of that run. From the model directory on Python 3.11 or later run

```bash
python -m scripts.check_adapter /path/to/r16/adapter --sha256 FULL_DIGEST_FROM_EXPORT
```

This reads the adapter config, hashes the original safetensors file and checks both low-rank matrices on all four projections in 36 layers. It never uploads files. The [CPU export manifest](evidence/colab/cpu-export.json) records only the prefix of the private digest. An unchanged file should match the full original hash. Verify the merged GGUF files separately with the export checksums. Do not use the GGUF digest as the adapter digest.

Only code, prompts and evaluation records are shared. The adapter, merged weights and converted binaries remain private. Anyone considering redistribution must independently review the base model terms and data permissions.
