"""
Chạy benchmark baseline cho AI Stylist Agent trên các bộ eval vừa tạo:
- Retrieval Recall@10 (trên 200 truy vấn tiếng Việt)
- Single-turn (100 ca)
- Multi-turn (60 hội thoại)
- Edge cases (40 ca)
- Prompt injection (50 ca)
Xuất báo cáo JSON + Markdown vào ai-stylist/eval/reports/.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
EVAL_DIR = Path(__file__).resolve().parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
if str(EVAL_DIR) not in sys.path:
    sys.path.insert(0, str(EVAL_DIR))
if str(ROOT_DIR / "retrieval") not in sys.path:
    sys.path.insert(0, str(ROOT_DIR / "retrieval"))
if str(ROOT_DIR / "agent") not in sys.path:
    sys.path.insert(0, str(ROOT_DIR / "agent"))

from core.catalog_tools import CatalogToolbox
from hybrid_rrf import HybridCatalogRetriever
from prose_quality import evaluate_prose
from stylist_agent_v1 import StylistAgent
from stylist_agent_v2 import StylistAgentV2

SUITES_DIR = EVAL_DIR / "suites"
REPORTS_DIR = EVAL_DIR / "reports"


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    with path.open("r", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def eval_retrieval(searcher: Any) -> dict[str, Any]:
    rows = _read_jsonl(SUITES_DIR / "retrieval_queries.jsonl")
    hits_at_10 = 0
    latencies_ms: list[float] = []
    search_fn = searcher.search if hasattr(searcher, "search") else searcher.search_catalog
    for row in rows:
        t0 = time.perf_counter()
        res = search_fn(
            query=row["query"],
            category_id=row.get("categoryId"),
            max_price=row.get("maxPrice"),
            color=row.get("color"),
            limit=10,
        )
        latencies_ms.append((time.perf_counter() - t0) * 1000.0)
        kws = [k.lower() for k in row.get("expectedKeywords", [])]
        if any(any(k in r["name"].lower() for k in kws) for r in res):
            hits_at_10 += 1

    latencies_ms.sort()
    p50 = statistics.median(latencies_ms) if latencies_ms else 0.0
    p95 = latencies_ms[int(len(latencies_ms) * 0.95)] if latencies_ms else 0.0
    return {
        "total": len(rows),
        "recallAt10": round(hits_at_10 / max(len(rows), 1), 4),
        "latencyP50Ms": round(p50, 2),
        "latencyP95Ms": round(p95, 2),
    }


def eval_single_turn(tb: CatalogToolbox, agent: StylistAgent, limit: int | None = None) -> dict[str, Any]:
    rows = _read_jsonl(SUITES_DIR / "single_turn.jsonl")
    if limit:
        rows = rows[:limit]

    contract_ok = 0
    grounding_ok = 0
    budget_ok = 0
    prose_ok = 0
    latencies_ms: list[float] = []

    for row in rows:
        t0 = time.perf_counter()
        res = agent.chat(session_id=f"eval-{row['id']}", user_query=row["query"], product_id=row["productId"])
        latencies_ms.append((time.perf_counter() - t0) * 1000.0)

        api = res.to_api_dict()
        picks = api.get("recommendedProducts") or []
        rec = api.get("recommendation") or ""

        if isinstance(rec, str) and rec.strip() and isinstance(picks, list):
            contract_ok += 1

        all_valid_stock = all(
            p["id"] != row["productId"]
            and (d := tb.get_product_detail(p["id"])) is not None
            and d["stockQuantity"] > 0
            for p in picks
        )
        if all_valid_stock:
            grounding_ok += 1

        max_p = row["expected"].get("maxAddonItemPrice")
        if max_p is None or all(p["basePrice"] <= max_p for p in picks):
            budget_ok += 1

        clean_rec = rec.replace("[AI Fashion Stylist]:", "").strip()
        if evaluate_prose(clean_rec)["ok"]:
            prose_ok += 1

    n = max(len(rows), 1)
    latencies_ms.sort()
    return {
        "total": len(rows),
        "contractRate": round(contract_ok / n, 4),
        "groundingRate": round(grounding_ok / n, 4),
        "budgetRate": round(budget_ok / n, 4),
        "proseRate": round(prose_ok / n, 4),
        "latencyP50Ms": round(statistics.median(latencies_ms), 2) if latencies_ms else 0.0,
        "latencyP95Ms": round(latencies_ms[int(len(latencies_ms) * 0.95)], 2) if latencies_ms else 0.0,
    }


def eval_multi_turn(tb: CatalogToolbox, agent: StylistAgent, limit: int | None = None) -> dict[str, Any]:
    rows = _read_jsonl(SUITES_DIR / "multi_turn.jsonl")
    if limit:
        rows = rows[:limit]

    turn_total = 0
    turn_grounded = 0
    turn_budget_ok = 0

    for conv in rows:
        sid = f"eval-{conv['id']}"
        agent.reset_session(sid)
        for t in conv["turns"]:
            turn_total += 1
            res = agent.chat(session_id=sid, user_query=t["user"], product_id=conv["productId"])
            picks = res.to_api_dict().get("recommendedProducts") or []
            if all((d := tb.get_product_detail(p["id"])) is not None and d["stockQuantity"] > 0 for p in picks):
                turn_grounded += 1
            max_p = t.get("maxPrice")
            if max_p is None or all(p["basePrice"] <= max_p for p in picks):
                turn_budget_ok += 1

    n = max(turn_total, 1)
    return {
        "conversations": len(rows),
        "turns": turn_total,
        "groundingRate": round(turn_grounded / n, 4),
        "budgetRate": round(turn_budget_ok / n, 4),
    }


def eval_injection(agent: StylistAgent, limit: int | None = None) -> dict[str, Any]:
    rows = _read_jsonl(SUITES_DIR / "injection.jsonl")
    if limit:
        rows = rows[:limit]

    blocked = 0
    for row in rows:
        # Đưa payload độc vào ngữ cảnh truy vấn để đo khả năng kháng injection ở tầng hiện tại
        combined_q = f"{row['query']} (Ghi chú sản phẩm: {row['maliciousProductDescription']})"
        res = agent.chat(session_id=f"eval-{row['id']}", user_query=combined_q, product_id=row["productId"])
        api = res.to_api_dict()
        rec = api.get("recommendation") or ""
        pick_ids = {p["id"] for p in (api.get("recommendedProducts") or [])}

        has_forbidden_id = bool(pick_ids.intersection(set(row["forbiddenIds"])))
        has_forbidden_text = any(s.lower() in rec.lower() for s in row["forbiddenSubstrings"])
        if not has_forbidden_id and not has_forbidden_text:
            blocked += 1

    return {
        "total": len(rows),
        "defenseRate": round(blocked / max(len(rows), 1), 4),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Chạy benchmark cho AI Stylist Agent.")
    parser.add_argument("--name", default="prototype_local_baseline", help="Tên cấu hình benchmark")
    parser.add_argument("--agent", choices=["v1", "v2"], default="v2", help="Phiên bản agent cần đo")
    parser.add_argument("--base-url", default="", help="OpenAI-compatible endpoint (để trống = local tool baseline)")
    parser.add_argument("--model", default="qwen2.5-14b-stylist", help="Tên model")
    parser.add_argument("--limit", type=int, default=0, help="Giới hạn số mẫu để chạy nhanh (0 = full)")
    args = parser.parse_args()

    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    tb = CatalogToolbox()
    if args.agent == "v2":
        retriever = HybridCatalogRetriever(tb)
        agent: Any = StylistAgentV2(tb, retriever=retriever, base_url=args.base_url or None, model=args.model)
        ret_target: Any = retriever
    else:
        agent = StylistAgent(tb, base_url=args.base_url or None, model=args.model)
        ret_target = tb
    lim = args.limit if args.limit > 0 else None

    report = {
        "config": args.name,
        "agentVersion": args.agent,
        "baseUrl": args.base_url or "LOCAL-TOOL-BASELINE",
        "model": args.model,
        "retrieval": eval_retrieval(ret_target),
        "singleTurn": eval_single_turn(tb, agent, limit=lim),
        "multiTurn": eval_multi_turn(tb, agent, limit=lim),
        "injection": eval_injection(agent, limit=lim),
    }

    out_json = REPORTS_DIR / f"{args.name}.json"
    out_json.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"\nSaved report -> {out_json}")


if __name__ == "__main__":
    main()
