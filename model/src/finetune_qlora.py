import argparse
import json
from pathlib import Path

import torch
import yaml
from datasets import Dataset
from peft import LoraConfig, prepare_model_for_kbit_training
from transformers import (
    AutoModelForCausalLM,
    AutoTokenizer,
    BitsAndBytesConfig,
    set_seed,
)
from trl import SFTConfig, SFTTrainer

CFG = yaml.safe_load(Path("configs/config.yaml").read_text())


def samples(split, tok):
    for line in Path(f"data/dataset/{split}.jsonl").read_text(encoding="utf8").splitlines():
        turns = json.loads(line)["messages"]
        for i, msg in enumerate(turns):
            if msg["role"] == "assistant":
                if len(tok.apply_chat_template(turns[: i + 1])) > CFG["max_length"]:
                    raise ValueError("Increase max_length or shorten the example before training")
                yield {"prompt": turns[:i], "completion": [msg]}


def check_nf4():
    import bitsandbytes as bnb

    print(
        f"GPU {torch.cuda.get_device_name(0)} | CUDA {torch.version.cuda} | bitsandbytes {bnb.__version__}",
        flush=True,
    )
    probe = torch.linspace(-1, 1, 4096, device="cuda:0", dtype=torch.float16).reshape(64, 64)
    packed, state = bnb.functional.quantize_4bit(probe, quant_type="nf4", compress_statistics=True)
    restored = bnb.functional.dequantize_4bit(packed, quant_state=state)
    if restored.shape != probe.shape or not torch.isfinite(restored).all().item():
        raise RuntimeError("NF4 preflight returned invalid weights")
    print("NF4 double quantization passed", flush=True)


def train(rank, steps, resume):
    if not torch.cuda.is_available() or torch.cuda.get_device_properties(0).total_memory < 14 * 1024**3:
        raise RuntimeError("Use a Colab T4 or larger GPU")
    check_nf4()
    set_seed(CFG["seed"])
    output = Path(f"checkpoints/r{rank}" + ("-smoke" if steps > 0 else ""))
    output.mkdir(parents=True, exist_ok=True)
    tok = AutoTokenizer.from_pretrained(CFG["base"], padding_side="right")
    datasets = [Dataset.from_list(list(samples(split, tok))) for split in ("train", "val")]
    quant = BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_quant_type="nf4",
        bnb_4bit_use_double_quant=True,
        bnb_4bit_compute_dtype=torch.float16,
    )
    model = AutoModelForCausalLM.from_pretrained(
        CFG["base"],
        device_map={"": 0},
        quantization_config=quant,
        torch_dtype=torch.float16,
        attn_implementation="sdpa",
    )
    model.config.use_cache = False
    model = prepare_model_for_kbit_training(
        model, gradient_checkpointing_kwargs={"use_reentrant": False}
    )
    lora = LoraConfig(
        r=rank,
        lora_alpha=2 * rank,
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj"],
        lora_dropout=0.05,
        task_type="CAUSAL_LM",
    )
    cfg = SFTConfig(
        output_dir=str(output),
        max_length=CFG["max_length"],
        seed=CFG["seed"],
        per_device_train_batch_size=1,
        per_device_eval_batch_size=1,
        gradient_accumulation_steps=16,
        fp16=True,
        bf16=False,
        gradient_checkpointing=True,
        gradient_checkpointing_kwargs={"use_reentrant": False},
        optim="paged_adamw_8bit",
        learning_rate=float(CFG["learning_rate"]),
        num_train_epochs=1,
        warmup_ratio=0.03,
        max_steps=steps,
        completion_only_loss=True,
        packing=False,
        logging_steps=5,
        save_steps=50,
        save_total_limit=2,
        eval_strategy="no",
        prediction_loss_only=True,
        report_to="none",
    )
    trainer = SFTTrainer(
        model=model,
        args=cfg,
        processing_class=tok,
        train_dataset=datasets[0],
        eval_dataset=datasets[1].select(range(4)) if steps > 0 else datasets[1],
        peft_config=lora,
    )
    result = trainer.train(resume_from_checkpoint=resume)
    trainer.save_model(str(output / "adapter"))
    tok.save_pretrained(output / "adapter")
    stats = {
        "config": CFG,
        "rank": rank,
        "steps": steps,
        "gpu": torch.cuda.get_device_name(),
        "train": result.metrics,
        "history": trainer.state.log_history,
        "validation": trainer.evaluate(),
        "peak_allocated_bytes": torch.cuda.max_memory_allocated(),
    }
    (output / "metrics.json").write_text(json.dumps(stats, indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--rank", type=int, choices=[8, 16], required=True)
    p.add_argument("--steps", type=int, default=-1)
    p.add_argument("--resume", action="store_true")
    args = p.parse_args()
    train(args.rank, args.steps, args.resume)
