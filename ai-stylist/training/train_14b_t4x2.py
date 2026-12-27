"""
Giai đoạn 5 & 7: Huấn luyện 2 bước SFT (rsLoRA + NEFTune) -> DPO/RPO trên Kaggle 2x T4
cho Qwen2.5-14B-Instruct.

Áp dụng đầy đủ các bản vá chống lỗi thực chiến trên Kaggle T4 từ `ducmanh-jr/Multi-Agent_RAG`
(`experiment/training-round-2/kaggle/retrain_lora_t4x2.py`):
1. `PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True` chống phân mảnh VRAM 16GB T4.
2. `prepare_model_for_kbit_training` + `enable_input_require_grads()` + `attn_implementation="sdpa"`.
3. Ép tham số LoRA trainable về `float32`, tham số `bfloat16` đóng băng về `float16`,
   và đặt `fp16=False, bf16=False` trong SFTConfig/DPOConfig để TRÁNH lỗi
   `ValueError: Attempting to unscale FP16 gradients` trên T4.
4. `_filter_kwargs()` theo `inspect.signature` để không bao giờ vỡ khi Kaggle đổi bản TRL/Transformers
   (`max_length` vs `max_seq_length`, `processing_class` vs `tokenizer`, `eval_strategy` vs `evaluation_strategy`).
5. Kiểm tra `{% generation %}` trước khi bật `assistant_only_loss`.
"""

from __future__ import annotations

import argparse
import gc
import hashlib
import inspect
import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

BASE_MODEL_ID = os.getenv("BASE_MODEL", "Qwen/Qwen2.5-14B-Instruct")
SERVE_AWQ_MODEL_ID = os.getenv("SERVE_AWQ_MODEL", "Qwen/Qwen2.5-14B-Instruct-AWQ")

TARGET_MODULES = [
    "q_proj", "k_proj", "v_proj", "o_proj",
    "gate_proj", "up_proj", "down_proj",
]


@dataclass(frozen=True)
class TrainSpec:
    base_model: str = BASE_MODEL_ID
    r: int = 64
    lora_alpha: int = 128
    lora_dropout: float = 0.05
    use_rslora: bool = True
    neftune_noise_alpha: float = 5.0
    sft_lr: float = 1e-4
    sft_epochs: int = 2
    dpo_lr: float = 2e-5
    dpo_beta: float = 0.1
    rpo_alpha: float = 0.1
    dpo_epochs: int = 1
    max_seq_len: int = 4096
    eval_split: float = 0.1


def _filter_kwargs(cls: Any, kwargs: dict[str, Any]) -> dict[str, Any]:
    """Chỉ giữ các tham số hợp lệ với phiên bản TRL/Transformers đang cài trên Kaggle."""
    sig = inspect.signature(cls.__init__)
    return {k: v for k, v in kwargs.items() if k in sig.parameters}


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def validate_inputs(sft_path: Path, dpo_path: Path) -> dict[str, object]:
    if not sft_path.exists():
        raise FileNotFoundError(f"Thiếu file SFT: {sft_path}")
    if not dpo_path.exists():
        raise FileNotFoundError(f"Thiếu file DPO: {dpo_path}")

    sft_count = sum(1 for line in sft_path.open("r", encoding="utf-8") if line.strip())
    dpo_count = sum(1 for line in dpo_path.open("r", encoding="utf-8") if line.strip())
    return {
        "sftPath": str(sft_path),
        "sftCount": sft_count,
        "sftSha256": _sha256(sft_path),
        "dpoPath": str(dpo_path),
        "dpoCount": dpo_count,
        "dpoSha256": _sha256(dpo_path),
    }


def _prepare_t4_trainable_dtypes(model: Any) -> None:
    """Vá lỗi GradScaler FP16 trên Kaggle T4 (từ retrain_lora_t4x2.py)."""
    import torch

    model.enable_input_require_grads()
    for _name, param in model.named_parameters():
        if param.requires_grad and param.dtype != torch.float32:
            param.data = param.data.to(torch.float32)
        elif not param.requires_grad and param.dtype == torch.bfloat16:
            param.data = param.data.to(torch.float16)


def run_training_kaggle(
    spec: TrainSpec,
    sft_path: Path,
    dpo_path: Path,
    out_dir: Path,
    stage: str = "both",
    resume_adapter: Path | None = None,
) -> None:
    os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")

    import torch
    from datasets import load_dataset
    from peft import LoraConfig, PeftModel, get_peft_model, prepare_model_for_kbit_training
    from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig
    from trl import DPOConfig, DPOTrainer, SFTConfig, SFTTrainer

    if not torch.cuda.is_available():
        raise RuntimeError("Cần GPU CUDA để train. Hãy dùng --dry-run trên CPU.")

    sft_out = out_dir / "stage1_sft_lora"
    dpo_out = out_dir / "stage2_dpo_lora"
    sft_out.mkdir(parents=True, exist_ok=True)
    dpo_out.mkdir(parents=True, exist_ok=True)

    tokenizer = AutoTokenizer.from_pretrained(spec.base_model, use_fast=True, trust_remote_code=True)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token

    bnb_config = BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_quant_type="nf4",
        bnb_4bit_compute_dtype=torch.float16,
        bnb_4bit_use_double_quant=True,
    )

    base_model = AutoModelForCausalLM.from_pretrained(
        spec.base_model,
        quantization_config=bnb_config,
        device_map="auto",  # Tự chia Qwen2.5-14B lên 2x T4 (32GB VRAM)
        torch_dtype=torch.float16,
        attn_implementation="sdpa",
        trust_remote_code=True,
    )
    base_model = prepare_model_for_kbit_training(base_model, use_gradient_checkpointing=True)
    base_model.config.use_cache = False

    if resume_adapter and resume_adapter.exists():
        model = PeftModel.from_pretrained(base_model, str(resume_adapter), is_trainable=True)
    else:
        lora_cfg = LoraConfig(
            r=spec.r,
            lora_alpha=spec.lora_alpha,
            lora_dropout=spec.lora_dropout,
            use_rslora=spec.use_rslora,
            bias="none",
            task_type="CAUSAL_LM",
            target_modules=TARGET_MODULES,
        )
        model = get_peft_model(base_model, lora_cfg)

    _prepare_t4_trainable_dtypes(model)

    # --- Stage 1: SFT (rsLoRA + NEFTune) ---
    if stage in ("sft", "both"):
        raw_sft = load_dataset("json", data_files=str(sft_path), split="train")
        if spec.eval_split > 0.0 and len(raw_sft) >= 20:
            split = raw_sft.train_test_split(test_size=spec.eval_split, seed=42)
            sft_train, sft_eval = split["train"], split["test"]
        else:
            sft_train, sft_eval = raw_sft, None

        has_gen_tag = "{% generation %}" in (getattr(tokenizer, "chat_template", None) or "")
        sft_cfg = SFTConfig(
            **_filter_kwargs(
                SFTConfig,
                {
                    "output_dir": str(sft_out),
                    "num_train_epochs": spec.sft_epochs,
                    "per_device_train_batch_size": 1,
                    "gradient_accumulation_steps": 8,
                    "learning_rate": spec.sft_lr,
                    "lr_scheduler_type": "cosine",
                    "warmup_ratio": 0.05,
                    "fp16": False,  # Bắt buộc False trên T4 khi LoRA là float32
                    "bf16": False,
                    "neftune_noise_alpha": spec.neftune_noise_alpha,
                    "assistant_only_loss": has_gen_tag,
                    "gradient_checkpointing": True,
                    "gradient_checkpointing_kwargs": {"use_reentrant": False},
                    "max_length": spec.max_seq_len,
                    "max_seq_length": spec.max_seq_len,
                    "eval_strategy": "epoch" if sft_eval is not None else "no",
                    "evaluation_strategy": "epoch" if sft_eval is not None else "no",
                    "save_steps": 100,
                    "save_total_limit": 2,
                    "logging_steps": 10,
                    "report_to": "none",
                },
            )
        )
        sft_trainer = SFTTrainer(
            **_filter_kwargs(
                SFTTrainer,
                {
                    "model": model,
                    "args": sft_cfg,
                    "train_dataset": sft_train,
                    "eval_dataset": sft_eval,
                    "processing_class": tokenizer,
                    "tokenizer": tokenizer,
                },
            )
        )
        sft_trainer.train()
        sft_trainer.save_model(str(sft_out))
        tokenizer.save_pretrained(str(sft_out))
        del sft_trainer
        gc.collect()
        torch.cuda.empty_cache()

    # --- Stage 2: DPO/RPO (rpo_alpha=0.1, ref_model=None) ---
    if stage in ("dpo", "both"):
        raw_dpo = load_dataset("json", data_files=str(dpo_path), split="train")
        dpo_cfg = DPOConfig(
            **_filter_kwargs(
                DPOConfig,
                {
                    "output_dir": str(dpo_out),
                    "num_train_epochs": spec.dpo_epochs,
                    "per_device_train_batch_size": 1,
                    "gradient_accumulation_steps": 8,
                    "learning_rate": spec.dpo_lr,
                    "beta": spec.dpo_beta,
                    "rpo_alpha": spec.rpo_alpha,
                    "fp16": False,
                    "bf16": False,
                    "gradient_checkpointing": True,
                    "gradient_checkpointing_kwargs": {"use_reentrant": False},
                    "max_prompt_length": 1536,
                    "max_length": 2560,
                    "save_steps": 100,
                    "save_total_limit": 2,
                    "logging_steps": 10,
                    "report_to": "none",
                },
            )
        )
        dpo_trainer = DPOTrainer(
            **_filter_kwargs(
                DPOTrainer,
                {
                    "model": model,
                    "ref_model": None,
                    "args": dpo_cfg,
                    "train_dataset": raw_dpo,
                    "processing_class": tokenizer,
                    "tokenizer": tokenizer,
                },
            )
        )
        dpo_trainer.train()
        dpo_trainer.save_model(str(dpo_out))
        tokenizer.save_pretrained(str(dpo_out))


def print_serve_commands(adapter_dir: Path) -> None:
    print("\n=== Lệnh chạy vLLM 14B AWQ + LoRA trên Kaggle 2x T4 ===")
    print(
        f"python -m vllm.entrypoints.openai.api_server "
        f"--model {SERVE_AWQ_MODEL_ID} "
        f"--quantization awq --dtype float16 --tensor-parallel-size 2 "
        f"--max-model-len 8192 --enable-prefix-caching "
        f"--enable-auto-tool-choice --tool-call-parser hermes "
        f"--enable-lora --lora-modules qwen2.5-14b-stylist={adapter_dir} "
        f"--api-key $STYLIST_LLM_API_KEY --port 8000"
    )
    print("\n=== Lệnh mở Cloudflare Tunnel ===")
    print("cloudflared tunnel --url http://localhost:8000")


def main() -> None:
    parser = argparse.ArgumentParser(description="Train Qwen2.5-14B SFT+DPO trên Kaggle 2x T4 (đã vá lỗi T4)")
    parser.add_argument("--sft", default="ai-stylist/data/stylist_sft_v2.jsonl")
    parser.add_argument("--dpo", default="ai-stylist/data/stylist_dpo_v2.jsonl")
    parser.add_argument("--out", default="ai-stylist/training/artifacts")
    parser.add_argument("--stage", choices=["sft", "dpo", "both"], default="both")
    parser.add_argument("--resume", default="", help="Đường dẫn adapter vòng trước để train tiếp")
    parser.add_argument("--dry-run", action="store_true", help="Kiểm tra dữ liệu & cấu hình ở local không cần GPU")
    args = parser.parse_args()

    spec = TrainSpec()
    sft_path = Path(args.sft)
    dpo_path = Path(args.dpo)
    out_dir = Path(args.out)

    info = validate_inputs(sft_path, dpo_path)
    manifest = {"spec": asdict(spec), "stage": args.stage, "datasets": info}

    if args.dry_run:
        print("=== DRY-RUN OK (T4-safe) ===")
        print(json.dumps(manifest, ensure_ascii=False, indent=2))
        print_serve_commands(out_dir / "stage2_dpo_lora")
        return

    run_training_kaggle(
        spec,
        sft_path,
        dpo_path,
        out_dir,
        stage=args.stage,
        resume_adapter=Path(args.resume) if args.resume else None,
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "weights_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print_serve_commands(out_dir / "stage2_dpo_lora")


if __name__ == "__main__":
    main()
