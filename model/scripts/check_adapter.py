"""Verify the private rank-16 adapter locally. This command has no upload step."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import struct

PROJECTIONS = {"q_proj", "k_proj", "v_proj", "o_proj"}


def validate(folder, expected):
    config = json.loads((folder / "adapter_config.json").read_text(encoding="utf8"))
    if not (
        config.get("r") == 16
        and config.get("lora_alpha") == 32
        and config.get("peft_type") == "LORA"
        and set(config.get("target_modules", [])) == PROJECTIONS
        and config.get("base_model_name_or_path") == "Qwen/Qwen2.5-3B-Instruct"
    ):
        raise ValueError("Unexpected adapter configuration")
    if not re.fullmatch("[a-f0-9]{64}", expected) or not expected.startswith(
        "5dd8928033e8"
    ):
        raise ValueError("Supply the full SHA-256 from the original CPU export")
    with (folder / "adapter_model.safetensors").open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
        if digest != expected:
            raise ValueError("Adapter checksum mismatch")
        f.seek(0)
        n = struct.unpack("<Q", f.read(8))[0]
        if not 1 <= n <= 2**20:
            raise ValueError("Invalid header length")
        header = json.loads(f.read(n))
    header.pop("__metadata__", None)
    names = {
        f"base_model.model.model.layers.{i}.self_attn.{p}.lora_{side}.weight"
        for i in range(36)
        for p in PROJECTIONS
        for side in "AB"
    }
    if set(header) != names:
        raise ValueError("Expected 288 attention adapter matrices")
    for name, tensor in header.items():
        shape = tensor["shape"]
        if len(shape) != 2 or shape[0 if "lora_A" in name else 1] != 16:
            raise ValueError("Unexpected rank")
    return dict(rank=16, matrices=len(names), sha256=digest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--sha256", required=True)
    args = parser.parse_args()
    print(json.dumps(validate(args.folder, args.sha256), indent=2))
