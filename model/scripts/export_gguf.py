"""Run in a fresh Colab process so no training state occupies GPU memory."""

import argparse
import json
import subprocess
import sys
from pathlib import Path


def export(root, rank):
    import torch
    import yaml
    from peft import PeftModel
    from transformers import AutoModelForCausalLM, AutoTokenizer

    if rank is None:
        rank = min(
            [8, 16],
            key=lambda r: json.loads(Path(f"checkpoints/r{r}/metrics.json").read_text())["validation"][
                "eval_loss"
            ],
        )
    base = yaml.safe_load(Path("configs/config.yaml").read_text())["base"]
    out = Path(f"checkpoints/r{rank}")
    merged = out / "merged"
    converter = root / "convert_hf_to_gguf.py"
    quant = root / "build/bin/llama-quantize"
    if not converter.is_file() or not quant.is_file():
        raise FileNotFoundError("Build llama-quantize and install converter requirements first")
    model = AutoModelForCausalLM.from_pretrained(base, torch_dtype=torch.float16, device_map={"": 0})
    tuned = PeftModel.from_pretrained(model, str(out / "adapter"))
    tuned.merge_and_unload().save_pretrained(merged, max_shard_size="2GB")
    AutoTokenizer.from_pretrained(base).save_pretrained(merged)
    fp16 = out / "commerce-f16.gguf"
    subprocess.run(
        [sys.executable, converter, merged, "--outfile", fp16, "--outtype", "f16"], check=True
    )
    for kind, suffix in [("Q8_0", "q8"), ("Q4_K_M", "q4")]:
        subprocess.run([quant, fp16, out / f"commerce-{suffix}.gguf", kind], check=True)
    for name in ["f16", "q8", "q4"]:
        (out / f"Modelfile.{name}").write_text(f"FROM ./commerce-{name}.gguf\nPARAMETER num_ctx 2048\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--llama", type=Path, required=True)
    parser.add_argument("--rank", type=int, choices=[8, 16])
    args = parser.parse_args()
    export(args.llama, args.rank)
