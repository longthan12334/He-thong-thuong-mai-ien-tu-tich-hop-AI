"""
Giai đoạn 5 & 7: Huấn luyện 2 bước SFT (rsLoRA + NEFTune, assistant-only loss chuẩn) -> DPO/RPO
trên Kaggle 2x T4 cho Qwen2.5-14B-Instruct.

Các bản vá chống lỗi thực chiến trên Kaggle 2x T4:
1. `PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True` chống phân mảnh VRAM 16GB T4 (chỉ đặt trong tiến trình train).
2. `prepare_model_for_kbit_training(..., gradient_checkpointing_kwargs={"use_reentrant": False})`
   + `enable_input_require_grads()` + `attn_implementation="sdpa"`.
3. Ép tham số LoRA trainable về `float32`, tham số `bfloat16` đóng băng về `float16`,
   `fp16=False, bf16=False`, `optim="paged_adamw_8bit"` để TRÁNH lỗi
   `ValueError: Attempting to unscale FP16 gradients` và giảm VRAM optimizer trên T4.
4. `max_memory` chừa ~2GB trống cho GPU cuối (nơi đặt `lm_head` + spike `logits` fp32).
5. Stage 1 dùng `transformers.Trainer` + masking chỉ tính loss trên token assistant (system, user,
   <product_data>, prompt injection, tool output đều bị mask `-100`), miễn nhiễm thay đổi API TRL.
6. Stage 2 DPO/RPO nạp SFT adapter làm `ref_adapter_name="ref"` (đóng băng), pre-render chuỗi
   `prompt/chosen/rejected`, và XÓA adapter `ref` trước khi lưu để `adapter_config.json` nằm phẳng
   tại `stage2_dpo_lora/` cho vLLM nạp trực tiếp.
"""

from __future__ import annotations

import argparse
import gc
import hashlib
import inspect
import json
import os
import shutil
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR / "serving") not in sys.path:
    sys.path.insert(0, str(ROOT_DIR / "serving"))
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
    sft_epochs: int = 1
    dpo_lr: float = 2e-5
    dpo_beta: float = 0.1
    rpo_alpha: float = 0.1
    dpo_epochs: int = 1
    max_seq_len: int = 2560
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


def _save_flat_fp16_adapter(
    model: Any,
    tokenizer: Any,
    out_dir: Path,
    remove_ref: bool = False,
) -> None:
    """Xóa adapter 'ref' (nếu có), ép LoRA 'default' về float16 (~525 MB thay vì ~1.1 GB fp32),
    và đảm bảo adapter_config.json nằm phẳng ngay trong `out_dir` để vLLM nạp trực tiếp."""
    import torch

    out_dir.mkdir(parents=True, exist_ok=True)
    if remove_ref:
        if hasattr(model, "set_adapter"):
            try:
                model.set_adapter("default")
            except Exception:
                pass
        if hasattr(model, "delete_adapter"):
            try:
                model.delete_adapter("ref")
            except Exception:
                pass

    for name, param in model.named_parameters():
        if ("lora_" in name) and param.requires_grad and param.dtype == torch.float32:
            param.data = param.data.to(torch.float16)

    saved_selected = False
    if hasattr(model, "save_pretrained"):
        try:
            model.save_pretrained(str(out_dir), selected_adapters=["default"])
            saved_selected = True
        except TypeError:
            pass
        if not saved_selected:
            model.save_pretrained(str(out_dir))
    tokenizer.save_pretrained(str(out_dir))

    ref_dir = out_dir / "ref"
    if ref_dir.exists():
        shutil.rmtree(ref_dir, ignore_errors=True)

    nested_default = out_dir / "default"
    if not (out_dir / "adapter_config.json").exists() and (nested_default / "adapter_config.json").exists():
        for child in nested_default.iterdir():
            target = out_dir / child.name
            if target.exists():
                if target.is_dir():
                    shutil.rmtree(target)
                else:
                    target.unlink()
            shutil.move(str(child), str(target))
        shutil.rmtree(nested_default, ignore_errors=True)


def _prepare_t4_trainable_dtypes(model: Any) -> None:
    """Vá lỗi GradScaler FP16 trên Kaggle T4: trainable -> float32, frozen bfloat16 -> float16."""
    import torch

    model.enable_input_require_grads()
    for _name, param in model.named_parameters():
        if param.requires_grad and param.dtype != torch.float32:
            param.data = param.data.to(torch.float32)
        elif not param.requires_grad and param.dtype == torch.bfloat16:
            param.data = param.data.to(torch.float16)


def _build_t4x2_device_map(base_model_id: str, n_gpus: int) -> dict[str, int] | str:
    """Đặt embed_tokens, rotary_emb, norm và lm_head cùng trên cuda:0 để logits/entropy/mask luôn
    cùng device trong TRL DPOTrainer (không phụ thuộc cách TRL gọi lm_head). Chia 1/3 layer ở cuda:0,
    2/3 layer còn lại ở cuda:1..n-1 để cân bằng VRAM trên 2x T4."""
    if n_gpus < 2:
        return "auto"
    from transformers import AutoConfig

    cfg = AutoConfig.from_pretrained(base_model_id, trust_remote_code=True)
    n_layers = getattr(cfg, "num_hidden_layers", None)
    if not isinstance(n_layers, int) or n_layers <= 0:
        return "auto"

    gpu0_layers = max(1, n_layers // 3)
    dmap: dict[str, int] = {
        "model.embed_tokens": 0,
        "model.rotary_emb": 0,
        "model.norm": 0,
        "lm_head": 0,
    }
    for i in range(gpu0_layers):
        dmap[f"model.layers.{i}"] = 0

    rem = n_layers - gpu0_layers
    other_gpus = n_gpus - 1
    for j in range(rem):
        gpu_id = 1 + (j * other_gpus) // rem
        dmap[f"model.layers.{gpu0_layers + j}"] = gpu_id
    return dmap


def _align_logits_to_input_device_hook(_module: Any, args: tuple[Any, ...], kwargs: dict[str, Any], output: Any) -> Any:
    """Vá lỗi DPOTrainer multi-GPU (`cuda:1` vs `cuda:0` ở `per_token_entropy * mask`).
    Khi dùng `device_map='auto'`, `lm_head` nằm trên `cuda:1` nên `logits` trả về ở `cuda:1`
    trong khi `labels`/`mask` nằm trên `cuda:0`. Chuyển `logits` về `input_ids.device` có giữ gradient."""
    inp = kwargs.get("input_ids")
    if inp is None and args:
        inp = args[0]
    target_device = getattr(inp, "device", None)
    if target_device is None:
        return output
    if hasattr(output, "logits") and output.logits is not None and output.logits.device != target_device:
        output.logits = output.logits.to(target_device)
        return output
    if isinstance(output, tuple) and output and hasattr(output[0], "device") and output[0].device != target_device:
        return (output[0].to(target_device),) + output[1:]
    return output


def _normalize_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Loại bỏ key None (do Arrow/JSONL) và chuẩn hóa tool_calls.arguments sang dict cho apply_chat_template."""
    cleaned: list[dict[str, Any]] = []
    for msg in messages:
        m = {k: v for k, v in msg.items() if v is not None}
        if "tool_calls" in m and isinstance(m["tool_calls"], list):
            m.setdefault("content", "")
            norm_calls = []
            for tc in m["tool_calls"]:
                tc_copy = dict(tc)
                fn = tc_copy.get("function")
                if isinstance(fn, dict):
                    fn_copy = dict(fn)
                    args = fn_copy.get("arguments")
                    if isinstance(args, str):
                        try:
                            fn_copy["arguments"] = json.loads(args)
                        except json.JSONDecodeError:
                            pass
                    tc_copy["function"] = fn_copy
                norm_calls.append(tc_copy)
            m["tool_calls"] = norm_calls
        cleaned.append(m)
    return cleaned


def _tokenize_sft_example(
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None,
    tokenizer: Any,
    max_seq_len: int,
) -> dict[str, list[int]] | None:
    """Tokenize 1 hội thoại với assistant-only loss masking chuẩn (non-assistant = -100)."""
    msgs = _normalize_messages(messages)
    full_text = tokenizer.apply_chat_template(
        msgs,
        tools=tools or None,
        tokenize=False,
        add_generation_prompt=False,
    )

    spans: list[tuple[int, int]] = []
    for i, msg in enumerate(msgs):
        if msg.get("role") != "assistant":
            continue
        pre = tokenizer.apply_chat_template(
            msgs[:i],
            tools=tools or None,
            tokenize=False,
            add_generation_prompt=True,
        )
        full_i = tokenizer.apply_chat_template(
            msgs[: i + 1],
            tools=tools or None,
            tokenize=False,
            add_generation_prompt=False,
        )
        if full_text.startswith(pre) and full_text.startswith(full_i) and len(full_i) > len(pre):
            spans.append((len(pre), len(full_i)))

    if not spans:
        return None

    enc = None
    if getattr(tokenizer, "is_fast", False):
        try:
            enc = tokenizer(
                full_text,
                add_special_tokens=False,
                return_offsets_mapping=True,
            )
        except Exception:
            enc = None

    if enc is not None and enc.get("offset_mapping"):
        input_ids = list(enc["input_ids"])
        offsets = enc["offset_mapping"]
        labels = [-100] * len(input_ids)
        for idx, (tok_start, tok_end) in enumerate(offsets):
            if tok_end <= tok_start:
                continue
            for a_start, a_end in spans:
                if tok_start >= a_start and tok_start < a_end:
                    labels[idx] = input_ids[idx]
                    break
    else:
        # Fallback cho slow tokenizer: dùng độ dài prefix theo token
        input_ids = list(tokenizer(full_text, add_special_tokens=False)["input_ids"])
        labels = [-100] * len(input_ids)
        for i, msg in enumerate(msgs):
            if msg.get("role") != "assistant":
                continue
            pre = tokenizer.apply_chat_template(
                msgs[:i],
                tools=tools or None,
                tokenize=False,
                add_generation_prompt=True,
            )
            full_i = tokenizer.apply_chat_template(
                msgs[: i + 1],
                tools=tools or None,
                tokenize=False,
                add_generation_prompt=False,
            )
            pre_len = len(tokenizer(pre, add_special_tokens=False)["input_ids"])
            end_len = min(len(tokenizer(full_i, add_special_tokens=False)["input_ids"]), len(input_ids))
            for idx in range(pre_len, end_len):
                labels[idx] = input_ids[idx]

    input_ids = input_ids[:max_seq_len]
    labels = labels[:max_seq_len]
    attention_mask = [1] * len(input_ids)

    if not any(lbl != -100 for lbl in labels):
        return None

    return {
        "input_ids": input_ids,
        "attention_mask": attention_mask,
        "labels": labels,
    }


class _PadAssistantCollator:
    """Data collator pad batch phải với pad_token_id cho input_ids, 0 cho mask, -100 cho labels."""

    def __init__(self, pad_token_id: int) -> None:
        self.pad_token_id = int(pad_token_id)

    def __call__(self, features: list[dict[str, Any]]) -> dict[str, Any]:
        import torch

        max_len = max(len(f["input_ids"]) for f in features)
        batch_ids: list[list[int]] = []
        batch_mask: list[list[int]] = []
        batch_labels: list[list[int]] = []
        for f in features:
            pad_len = max_len - len(f["input_ids"])
            batch_ids.append(list(f["input_ids"]) + [self.pad_token_id] * pad_len)
            batch_mask.append(list(f["attention_mask"]) + [0] * pad_len)
            batch_labels.append(list(f["labels"]) + [-100] * pad_len)
        return {
            "input_ids": torch.tensor(batch_ids, dtype=torch.long),
            "attention_mask": torch.tensor(batch_mask, dtype=torch.long),
            "labels": torch.tensor(batch_labels, dtype=torch.long),
        }


def _load_sft_dataset(sft_path: Path, tokenizer: Any, max_seq_len: int) -> Any:
    """Đọc từng dòng JSONL và tokenize sẵn với assistant-only loss masking."""
    from datasets import Dataset

    rows: list[dict[str, list[int]]] = []
    skipped = 0
    with sft_path.open("r", encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            row = json.loads(line)
            tokenized = _tokenize_sft_example(
                row["messages"],
                row.get("tools") or None,
                tokenizer,
                max_seq_len,
            )
            if tokenized is None:
                skipped += 1
                continue
            rows.append(tokenized)
    print(f"Loaded SFT dataset: kept={len(rows)}, skipped={skipped}, max_seq_len={max_seq_len}", flush=True)
    if not rows:
        raise ValueError(f"Không còn mẫu SFT hợp lệ nào sau khi tokenize: {sft_path}")
    return Dataset.from_list(rows)


def _load_dpo_dataset(dpo_path: Path, tokenizer: Any) -> Any:
    """Pre-render chuỗi thuần (prompt, chosen, rejected) tương thích mọi bản TRL 0.12 - 0.19+."""
    from datasets import Dataset

    rows: list[dict[str, str]] = []
    with dpo_path.open("r", encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            row = json.loads(line)
            prompt_msgs = _normalize_messages(row["prompt"])
            chosen_msgs = _normalize_messages(row["chosen"])
            rejected_msgs = _normalize_messages(row["rejected"])
            prompt_text = tokenizer.apply_chat_template(
                prompt_msgs,
                tokenize=False,
                add_generation_prompt=True,
            )
            chosen_text = str(chosen_msgs[0].get("content", "")) if chosen_msgs else ""
            rejected_text = str(rejected_msgs[0].get("content", "")) if rejected_msgs else ""
            if not chosen_text or not rejected_text or chosen_text == rejected_text:
                continue
            rows.append(
                {
                    "prompt": prompt_text,
                    "chosen": chosen_text,
                    "rejected": rejected_text,
                }
            )
    print(f"Loaded DPO dataset: kept={len(rows)}", flush=True)
    if not rows:
        raise ValueError(f"Không còn mẫu DPO hợp lệ nào trong: {dpo_path}")
    return Dataset.from_list(rows)


def run_training_kaggle(
    spec: TrainSpec,
    sft_path: Path,
    dpo_path: Path,
    out_dir: Path,
    stage: str = "both",
    resume_adapter: Path | None = None,
    manifest: dict[str, Any] | None = None,
) -> None:
    os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")

    from upload_github_release import DEFAULT_REPO, backup_paths, get_gh_token, verify_token

    gh_token = get_gh_token()
    gh_repo = os.getenv("GH_REPO", DEFAULT_REPO).strip()
    if gh_token:
        verify_token(gh_repo, gh_token)
        data_files = [
            ROOT_DIR / "data" / "stylist_sft_distilled.jsonl",
            ROOT_DIR / "data" / "stylist_dpo_distilled.jsonl",
            ROOT_DIR / "data" / "bge_m3_embeddings.npy",
            ROOT_DIR / "data" / "bge_m3_meta.json",
            ROOT_DIR / "data" / "catalog_enriched.jsonl",
        ]
        if any(p.exists() for p in data_files):
            try:
                backup_paths(data_files, "distilled_and_bge.tar.gz", repo=gh_repo, exclude_checkpoints=True)
            except Exception as exc:
                print(f"[Backup][WARN] Không backup được dữ liệu đầu vào: {exc}", flush=True)

    import torch
    from peft import LoraConfig, PeftModel, get_peft_model, prepare_model_for_kbit_training
    from transformers import (
        AutoModelForCausalLM,
        AutoTokenizer,
        BitsAndBytesConfig,
        Trainer,
        TrainingArguments,
    )
    from trl import DPOConfig, DPOTrainer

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

    n_gpus = torch.cuda.device_count()
    device_map = _build_t4x2_device_map(spec.base_model, n_gpus)
    if isinstance(device_map, dict):
        counts: dict[int, int] = {}
        for k, v in device_map.items():
            if k.startswith("model.layers."):
                counts[v] = counts.get(v, 0) + 1
        summary = " | ".join(f"gpu{g}_layers={c}" for g, c in sorted(counts.items()))
        print(f"[DeviceMap] lm_head=cuda:0 | {summary}", flush=True)
        max_memory = None
    else:
        max_memory = (
            {i: ("11500MiB" if i == 0 else "12000MiB") for i in range(n_gpus)}
            if n_gpus > 1
            else None
        )

    base_model = AutoModelForCausalLM.from_pretrained(
        spec.base_model,
        quantization_config=bnb_config,
        device_map=device_map,
        max_memory=max_memory,
        torch_dtype=torch.float16,
        attn_implementation="sdpa",
        trust_remote_code=True,
    )
    base_model = prepare_model_for_kbit_training(
        base_model,
        use_gradient_checkpointing=True,
        gradient_checkpointing_kwargs={"use_reentrant": False},
    )
    base_model.config.use_cache = False

    if resume_adapter is not None:
        if not resume_adapter.exists():
            raise FileNotFoundError(f"Không tìm thấy adapter để resume: {resume_adapter}")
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

    # --- Stage 1: SFT (rsLoRA + NEFTune + assistant-only loss qua transformers.Trainer) ---
    if stage in ("sft", "both"):
        raw_sft = _load_sft_dataset(sft_path, tokenizer, spec.max_seq_len)
        if spec.eval_split > 0.0 and len(raw_sft) >= 20:
            split = raw_sft.train_test_split(test_size=spec.eval_split, seed=42)
            sft_train, sft_eval = split["train"], split["test"]
        else:
            sft_train, sft_eval = raw_sft, None

        sft_args = TrainingArguments(
            **_filter_kwargs(
                TrainingArguments,
                {
                    "output_dir": str(sft_out),
                    "num_train_epochs": spec.sft_epochs,
                    "per_device_train_batch_size": 1,
                    "per_device_eval_batch_size": 1,
                    "gradient_accumulation_steps": 8,
                    "learning_rate": spec.sft_lr,
                    "lr_scheduler_type": "cosine",
                    "warmup_ratio": 0.05,
                    "max_grad_norm": 1.0,
                    "optim": "paged_adamw_8bit",
                    "fp16": False,  # Bắt buộc False trên T4 khi LoRA là float32
                    "bf16": False,
                    "neftune_noise_alpha": spec.neftune_noise_alpha,
                    "remove_unused_columns": False,
                    "prediction_loss_only": True,  # Tránh tích lũy logits 152k vocab gây OOM khi eval
                    "eval_accumulation_steps": 1,
                    "gradient_checkpointing": True,
                    "gradient_checkpointing_kwargs": {"use_reentrant": False},
                    "eval_strategy": "epoch" if sft_eval is not None else "no",
                    "evaluation_strategy": "epoch" if sft_eval is not None else "no",
                    "save_steps": 100,
                    "save_total_limit": 2,
                    "logging_steps": 10,
                    "report_to": "none",
                },
            )
        )
        sft_trainer = Trainer(
            **_filter_kwargs(
                Trainer,
                {
                    "model": model,
                    "args": sft_args,
                    "train_dataset": sft_train,
                    "eval_dataset": sft_eval,
                    "data_collator": _PadAssistantCollator(tokenizer.pad_token_id),
                    "processing_class": tokenizer,
                    "tokenizer": tokenizer,
                },
            )
        )
        sft_trainer.train()
        _save_flat_fp16_adapter(sft_trainer.model, tokenizer, sft_out, remove_ref=False)
        if gh_token:
            try:
                backup_paths([sft_out], "stage1_sft_lora.tar.gz", repo=gh_repo, exclude_checkpoints=True)
            except Exception as exc:
                print(f"[Backup][WARN] Backup Stage 1 SFT thất bại (vẫn tiếp tục DPO): {exc}", flush=True)
        if hasattr(sft_trainer, "_deactivate_neftune"):
            try:
                sft_trainer._deactivate_neftune(model)
            except Exception:
                pass
        del sft_trainer
        try:
            from accelerate.state import AcceleratorState

            AcceleratorState._reset_state(True)
        except Exception:
            pass
        gc.collect()
        torch.cuda.empty_cache()

    # --- Stage 2: DPO/RPO (rpo_alpha=0.1, dùng SFT adapter đóng băng làm ref nếu TRL hỗ trợ) ---
    if stage in ("dpo", "both"):
        raw_dpo = _load_dpo_dataset(dpo_path, tokenizer)
        if spec.eval_split > 0.0 and len(raw_dpo) >= 20:
            dpo_split = raw_dpo.train_test_split(test_size=spec.eval_split, seed=42)
            dpo_train, dpo_eval = dpo_split["train"], dpo_split["test"]
        else:
            dpo_train, dpo_eval = raw_dpo, None

        ref_source: Path | None = None
        if stage == "both" and (sft_out / "adapter_config.json").exists():
            ref_source = sft_out
        elif resume_adapter is not None and (resume_adapter / "adapter_config.json").exists():
            ref_source = resume_adapter

        loaded_ref_adapter = False
        dpo_cfg_params = inspect.signature(DPOConfig.__init__).parameters
        dpo_trainer_params = inspect.signature(DPOTrainer.__init__).parameters
        supports_ref_adapter = ("ref_adapter_name" in dpo_cfg_params) or ("ref_adapter_name" in dpo_trainer_params)
        if ref_source is not None and supports_ref_adapter:
            model.load_adapter(str(ref_source), adapter_name="ref", is_trainable=False)
            model.set_adapter("default")
            loaded_ref_adapter = True
            print(f"Loaded frozen DPO reference adapter from: {ref_source}", flush=True)
        _prepare_t4_trainable_dtypes(model)

        dpo_kwargs: dict[str, Any] = {
            "output_dir": str(dpo_out),
            "num_train_epochs": spec.dpo_epochs,
            "per_device_train_batch_size": 1,
            "per_device_eval_batch_size": 1,
            "gradient_accumulation_steps": 8,
            "learning_rate": spec.dpo_lr,
            "lr_scheduler_type": "cosine",
            "warmup_ratio": 0.1,
            "max_grad_norm": 1.0,
            "beta": spec.dpo_beta,
            "rpo_alpha": spec.rpo_alpha,
            "optim": "paged_adamw_8bit",
            "fp16": False,
            "bf16": False,
            "prediction_loss_only": True,
            "eval_accumulation_steps": 1,
            "eval_strategy": "epoch" if dpo_eval is not None else "no",
            "evaluation_strategy": "epoch" if dpo_eval is not None else "no",
            "gradient_checkpointing": True,
            "gradient_checkpointing_kwargs": {"use_reentrant": False},
            "max_prompt_length": 1024,
            "max_length": 1792,
            "save_steps": 100,
            "save_total_limit": 2,
            "logging_steps": 10,
            "report_to": "none",
        }
        if loaded_ref_adapter:
            dpo_kwargs["model_adapter_name"] = "default"
            dpo_kwargs["ref_adapter_name"] = "ref"

        dpo_cfg = DPOConfig(**_filter_kwargs(DPOConfig, dpo_kwargs))
        trainer_kwargs: dict[str, Any] = {
            "model": model,
            "ref_model": None,
            "args": dpo_cfg,
            "train_dataset": dpo_train,
            "eval_dataset": dpo_eval,
            "processing_class": tokenizer,
            "tokenizer": tokenizer,
        }
        if loaded_ref_adapter:
            trainer_kwargs["model_adapter_name"] = "default"
            trainer_kwargs["ref_adapter_name"] = "ref"
        dpo_trainer = DPOTrainer(**_filter_kwargs(DPOTrainer, trainer_kwargs))

        # Căn chỉnh logits về cuda:0 (input_ids.device) để tránh lỗi cuda:1 vs cuda:0 trong DPOTrainer._compute_loss
        hook_handle = model.register_forward_hook(_align_logits_to_input_device_hook, with_kwargs=True)
        try:
            dpo_trainer.train()
        finally:
            hook_handle.remove()

        # QUAN TRỌNG: xóa adapter 'ref', ép LoRA về float16 (~525 MB) và giữ phẳng adapter_config.json cho vLLM
        _save_flat_fp16_adapter(dpo_trainer.model, tokenizer, dpo_out, remove_ref=loaded_ref_adapter)
        if manifest is not None:
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / "weights_manifest.json").write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        if gh_token:
            try:
                to_upload = [dpo_out]
                mf = out_dir / "weights_manifest.json"
                if mf.exists():
                    to_upload.append(mf)
                backup_paths(to_upload, "stage2_dpo_lora.tar.gz", repo=gh_repo, exclude_checkpoints=True)
            except Exception as exc:
                print(f"[Backup][WARN] Backup Stage 2 DPO thất bại: {exc}", flush=True)


def print_serve_commands(adapter_dir: Path) -> None:
    print("\n=== Lệnh chạy vLLM 14B AWQ + LoRA trên Kaggle 2x T4 ===")
    print(
        f"python -m vllm.entrypoints.openai.api_server "
        f"--model {SERVE_AWQ_MODEL_ID} "
        f"--quantization awq --dtype float16 --tensor-parallel-size 2 "
        f"--max-model-len 8192 --enable-prefix-caching "
        f"--enable-auto-tool-choice --tool-call-parser hermes "
        f"--enable-lora --max-lora-rank {TrainSpec.r} "
        f"--lora-modules qwen2.5-14b-stylist={adapter_dir} "
        f"--api-key $STYLIST_LLM_API_KEY --port 8000"
    )
    print("\n=== Lệnh mở Cloudflare Tunnel ===")
    print("cloudflared tunnel --url http://localhost:8000")


def main() -> None:
    parser = argparse.ArgumentParser(description="Train Qwen2.5-14B SFT+DPO trên Kaggle 2x T4 (đã vá lỗi T4)")
    parser.add_argument("--sft", default=str(ROOT_DIR / "data" / "stylist_sft_v2.jsonl"))
    parser.add_argument("--dpo", default=str(ROOT_DIR / "data" / "stylist_dpo_v2.jsonl"))
    parser.add_argument("--out", default=str(ROOT_DIR / "training" / "artifacts"))
    parser.add_argument("--stage", choices=["sft", "dpo", "both"], default="both")
    parser.add_argument("--sft-epochs", type=int, default=1, help="Số epoch SFT (mặc định 1 cho Kaggle 12h)")
    parser.add_argument("--dpo-epochs", type=int, default=1, help="Số epoch DPO (mặc định 1)")
    parser.add_argument("--resume", default="", help="Đường dẫn adapter vòng trước để train tiếp")
    parser.add_argument("--dry-run", action="store_true", help="Kiểm tra dữ liệu & cấu hình ở local không cần GPU")
    args = parser.parse_args()

    spec = TrainSpec(sft_epochs=args.sft_epochs, dpo_epochs=args.dpo_epochs)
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
        manifest=manifest,
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "weights_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print_serve_commands(out_dir / "stage2_dpo_lora")


if __name__ == "__main__":
    main()
