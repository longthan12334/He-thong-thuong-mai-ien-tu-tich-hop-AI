"""
Bước 1: Đo trung thực Recall@10 và nDCG@10 trên 60 truy vấn tiếng Việt tự nhiên (không lặp mẫu)
so sánh giữa bộ tìm kiếm cũ (catalog_tools) và bộ Hybrid RRF hiện tại (chưa có BGE-M3).
"""

from __future__ import annotations

import json
import math
import statistics
import sys
import time
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
if str(ROOT_DIR / "retrieval") not in sys.path:
    sys.path.insert(0, str(ROOT_DIR / "retrieval"))

from core.catalog_tools import CatalogToolbox
from hybrid_rrf import HybridCatalogRetriever

HARD_EVAL_PATH = Path(__file__).resolve().parent / "suites" / "retrieval_queries_hard.jsonl"


def _is_hit(item_name: str, expected_keywords: list[str]) -> bool:
    low = item_name.lower()
    return any(k.lower() in low for k in expected_keywords)


def evaluate_searcher(name: str, search_fn: Any, queries: list[dict[str, Any]]) -> dict[str, Any]:
    hits_at_10 = 0
    ndcg_scores: list[float] = []
    latencies_ms: list[float] = []
    misses: list[dict[str, Any]] = []

    for q in queries:
        t0 = time.perf_counter()
        res = search_fn(
            query=q["query"],
            category_id=q.get("categoryId"),
            max_price=q.get("maxPrice"),
            brand=q.get("brand"),
            color=q.get("color"),
            limit=10,
        )
        latencies_ms.append((time.perf_counter() - t0) * 1000.0)

        kws = q["expectedKeywords"]
        rels = [1 if _is_hit(r["name"], kws) else 0 for r in res]
        if any(rels):
            hits_at_10 += 1
        else:
            misses.append({"id": q["id"], "query": q["query"], "top3": [r["name"] for r in res[:3]]})

        dcg = sum(rel / math.log2(idx + 2) for idx, rel in enumerate(rels))
        ideal_rels = sorted(rels, reverse=True)
        idcg = sum(rel / math.log2(idx + 2) for idx, rel in enumerate(ideal_rels))
        ndcg_scores.append(dcg / idcg if idcg > 0 else 0.0)

    latencies_ms.sort()
    n = max(len(queries), 1)
    return {
        "searcher": name,
        "totalQueries": len(queries),
        "recallAt10": round(hits_at_10 / n, 4),
        "ndcgAt10": round(sum(ndcg_scores) / n, 4),
        "latencyP50Ms": round(statistics.median(latencies_ms), 2),
        "latencyP95Ms": round(latencies_ms[int(len(latencies_ms) * 0.95)], 2),
        "missCount": len(misses),
        "sampleMisses": misses[:8],
    }


def main() -> None:
    queries = [json.loads(line) for line in HARD_EVAL_PATH.open("r", encoding="utf-8") if line.strip()]
    tb = CatalogToolbox()
    ret = HybridCatalogRetriever(tb)

    r_old = evaluate_searcher("v1_catalog_tools", tb.search_catalog, queries)
    r_rrf = evaluate_searcher("v2_lexical_rrf_no_bge", ret.search, queries)

    print(json.dumps({"v1": r_old, "v2_lexical_rrf": r_rrf}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
