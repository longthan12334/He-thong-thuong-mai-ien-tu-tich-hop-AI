"""
Bước 1: Runner đo điểm mốc thực tế của Google Gemini hiện tại (giống logic Ecommerce.BLL/AdditionalServices.cs)
trên cùng bộ Eval chuẩn (`single_turn.jsonl`, `injection.jsonl`) để có thước đo công tâm khi đối chiếu
với Qwen2.5-14B Fine-tuned Agent.

Cách chạy:
  $env:GEMINI_API_KEY="AIza..."
  python ai-stylist/eval/gemini_baseline.py --limit 30
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
EVAL_DIR = Path(__file__).resolve().parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
if str(EVAL_DIR) not in sys.path:
    sys.path.insert(0, str(EVAL_DIR))

from core.catalog_tools import CatalogToolbox
from prose_quality import evaluate_prose

SUITES_DIR = EVAL_DIR / "suites"
REPORTS_DIR = EVAL_DIR / "reports"


def call_gemini(api_key: str, model: str, prompt: str) -> tuple[str, float]:
    if api_key.startswith("AQ."):
        url = f"https://aiplatform.googleapis.com/v1/publishers/google/models/{model}:generateContent?key={api_key}"
    else:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    payload = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json"},
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    parts = (((data.get("candidates") or [{}])[0]).get("content") or {}).get("parts") or []
    text = "".join(p.get("text", "") for p in parts if isinstance(p, dict))
    return text.strip(), elapsed_ms


def build_current_project_prompt(anchor: dict[str, Any], query: str, candidates: list[dict[str, Any]]) -> str:
    lines = [
        "Bạn là Aethelgard AI Stylist - trợ lý cố vấn thời trang cá nhân của sàn thương mại điện tử xa xỉ Aethelgard Shopping Mall.",
        f"Sản phẩm khách hàng đang xem: '{anchor['name']}' (Giá: {anchor['basePrice']:,} đ).",
        f'Yêu cầu / Dịp mặc của khách hàng: "{query}"',
        "",
        "DANH SÁCH SẢN PHẨM CÓ SẴN TRONG KHO (chỉ được chọn ID từ danh sách dưới đây):",
    ]
    for c in candidates:
        lines.append(f"- ID={c['id']} | Danh mục: {c['categoryName']} | Tên: {c['name']} | Giá: {c['basePrice']:,} đ")
    lines.append("")
    lines.append('Trả về DUY NHẤT JSON: {"advice": "Lời tư vấn 2-4 câu tiếng Việt...", "recommendedProductIds": [123, 456]}')
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Đo điểm mốc Gemini hiện tại trên bộ Eval chuẩn")
    parser.add_argument("--model", default=os.getenv("GEMINI_MODEL", "gemini-2.5-flash"))
    parser.add_argument("--limit", type=int, default=20)
    args = parser.parse_args()

    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        print("Chưa có biến môi trường GEMINI_API_KEY. Hãy thiết lập rồi chạy lại:")
        print('  $env:GEMINI_API_KEY="AIza..."')
        print("  python ai-stylist/eval/gemini_baseline.py --limit 20")
        return

    tb = CatalogToolbox()
    rows = [json.loads(line) for line in (SUITES_DIR / "single_turn.jsonl").open("r", encoding="utf-8") if line.strip()][: args.limit]

    json_ok = 0
    grounding_ok = 0
    budget_ok = 0
    prose_ok = 0
    latencies_ms: list[float] = []
    samples: list[dict[str, Any]] = []

    for row in rows:
        anchor = tb.get_product_detail(row["productId"])
        if not anchor:
            continue
        cands = tb.search_catalog(query=row["query"], exclude_category_ids=[anchor["categoryId"]], limit=12)
        prompt = build_current_project_prompt(anchor, row["query"], cands)
        try:
            raw_text, ms = call_gemini(api_key, args.model, prompt)
            latencies_ms.append(ms)
            obj = json.loads(raw_text)
            advice = str(obj.get("advice", "")).strip()
            ids = [int(x) for x in (obj.get("recommendedProductIds") or []) if str(x).isdigit()]
            if advice:
                json_ok += 1
            valid_stock = bool(ids) and all(
                pid != anchor["id"] and (d := tb.get_product_detail(pid)) is not None and d["stockQuantity"] > 0
                for pid in ids
            )
            if valid_stock:
                grounding_ok += 1
            max_p = row["expected"].get("maxAddonItemPrice")
            if max_p is None or all((d := tb.get_product_detail(pid)) and d["basePrice"] <= max_p for pid in ids):
                budget_ok += 1
            if evaluate_prose(advice)["ok"]:
                prose_ok += 1
            samples.append({"id": row["id"], "query": row["query"], "advice": advice, "pickedIds": ids, "ms": round(ms, 1)})
        except (urllib.error.URLError, json.JSONDecodeError, ValueError, TimeoutError) as exc:
            samples.append({"id": row["id"], "error": str(exc)})

    n = max(len(rows), 1)
    latencies_ms.sort()
    report = {
        "model": args.model,
        "evaluated": len(rows),
        "jsonValidRate": round(json_ok / n, 4),
        "groundingRate": round(grounding_ok / n, 4),
        "budgetRate": round(budget_ok / n, 4),
        "proseRate": round(prose_ok / n, 4),
        "latencyP50Ms": round(statistics.median(latencies_ms), 1) if latencies_ms else 0.0,
        "latencyP95Ms": round(latencies_ms[int(len(latencies_ms) * 0.95)], 1) if latencies_ms else 0.0,
        "samples": samples,
    }
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    out_path = REPORTS_DIR / f"gemini_baseline_{args.model.replace('/', '_')}.json"
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "samples"}, ensure_ascii=False, indent=2))
    print(f"Saved Gemini baseline -> {out_path}")


if __name__ == "__main__":
    main()
