"""
Tiện ích dùng chung cho Data Engine (build_sft_dpo_dataset.py & teacher_distill.py).

Giải quyết 3 lỗi dữ liệu nghiêm trọng của phiên bản cũ:
1. RÒ RỈ EVAL: ứng viên trong <product_data> và đáp án chứa sản phẩm thuộc eval_product_ids.json
   (cũ: 417/1600 mẫu SFT có đáp án là sản phẩm eval) -> loại hẳn khỏi mọi ứng viên.
2. SỤP ĐỔ ĐA DẠNG: query chỉ gồm dịp mặc, không phụ thuộc sản phẩm đang xem -> 1.600 mẫu chỉ
   gợi ý đúng 35 sản phẩm (top-10 chiếm 65,5%) -> model học thuộc lòng vài ID.
   Nay: query có ngữ cảnh sản phẩm + lấy mẫu có trọng số trong top-N + giới hạn tần suất dùng.
3. MẪU REJECTED QUÁ DỄ: 250 mẫu rejected tiếng Anh giống hệt nhau -> DPO hội tụ loss ~0 vô ích.
   Nay: 6 kiểu lỗi thực tế dựa trên dữ liệu thật của từng mẫu.
"""

from __future__ import annotations

import json
import random
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Optional

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.catalog_tools import CATEGORIES

_NEUTRAL_COLORS = {"tiêu chuẩn", ""}


def weighted_sample(items: list[Any], k: int, rng: random.Random) -> list[Any]:
    """Lấy k phần tử không lặp, ưu tiên thứ hạng cao (trọng số 1/(rank+3))."""
    pool = list(enumerate(items))
    out: list[Any] = []
    while pool and len(out) < k:
        weights = [1.0 / (rank + 3) for rank, _ in pool]
        idx = rng.choices(range(len(pool)), weights=weights, k=1)[0]
        out.append(pool.pop(idx)[1])
    return out


def diverse_candidates(
    ret: Any,
    query: str,
    anchor_category_id: int,
    rng: random.Random,
    usage: Counter,
    exclude_ids: set[int],
    max_price: Optional[float] = None,
    per_category: int = 2,
    top_n: int = 20,
    usage_cap: int = 60,
) -> list[dict[str, Any]]:
    """Ứng viên đa dạng theo từng danh mục bổ trợ, KHÔNG chứa sản phẩm eval/anchor, có giới hạn tần suất."""
    out: list[dict[str, Any]] = []
    for cid in sorted(CATEGORIES.keys()):
        if cid == anchor_category_id:
            continue
        res = ret.search(query=query, category_id=cid, max_price=max_price, limit=top_n, exclude_ids=exclude_ids)
        res = [r for r in res if usage[r["id"]] < usage_cap]
        out.extend(weighted_sample(res, per_category, rng))
    rng.shuffle(out)
    return out


def pick_outfit(
    cands: list[dict[str, Any]],
    anchor_category_id: int,
    rng: random.Random,
    max_price: Optional[float] = None,
    n: int = 3,
    allow_same_category: bool = False,
) -> list[dict[str, Any]]:
    """Chọn 2-3 món khác danh mục (và khác danh mục sản phẩm đang xem), tôn trọng ngân sách."""
    pool = [c for c in cands if max_price is None or c["basePrice"] <= max_price]
    rng.shuffle(pool)
    picks: list[dict[str, Any]] = []
    used = {anchor_category_id}
    for c in pool:
        if c["categoryId"] in used:
            continue
        used.add(c["categoryId"])
        picks.append(c)
        if len(picks) >= n:
            break
    if allow_same_category and len(picks) < n:
        for c in pool:
            if c not in picks and c["categoryId"] != anchor_category_id:
                picks.append(c)
            if len(picks) >= n:
                break
    return picks


def palette(anchor_colors: list[str], picks: list[dict[str, Any]]) -> str:
    seen: list[str] = []
    for col in list(anchor_colors) + [c for p in picks for c in p.get("colors", [])]:
        if col.strip().lower() not in _NEUTRAL_COLORS and col.lower() not in [s.lower() for s in seen]:
            seen.append(col.lower())
    return ", ".join(seen[:3]) if seen else "trung tính"


def vi_million(value: float) -> str:
    return f"{value / 1_000_000:.1f}".replace(".", ",")


def make_rejected(
    *,
    mode: int,
    chosen_ids: list[int],
    chosen_advice: str,
    cand_ids: set[int],
    anchor_id: int,
    pick_names: list[str],
    occasion: str,
    rng: random.Random,
    in_stock_ids: list[int],
) -> str:
    """6 kiểu lỗi thực tế: bịa ID, ID thật nhưng ngoài danh sách, gợi ý trùng sản phẩm đang xem,
    trôi sang tiếng Anh, lặp chữ, sai định dạng (bọc markdown/thêm văn bản ngoài JSON)."""
    m = mode % 6
    if m == 0:
        fake = [rng.randint(900_000, 999_999) for _ in range(len(chosen_ids))]
        return json.dumps({"recommendedProductIds": fake, "advice": chosen_advice}, ensure_ascii=False)
    if m == 1:
        outside = [pid for pid in rng.sample(in_stock_ids, k=min(40, len(in_stock_ids))) if pid not in cand_ids and pid != anchor_id]
        bad = outside[: len(chosen_ids)] or [rng.randint(900_000, 999_999)]
        return json.dumps({"recommendedProductIds": bad, "advice": chosen_advice}, ensure_ascii=False)
    if m == 2:
        bad = [anchor_id] + chosen_ids[:-1]
        return json.dumps({"recommendedProductIds": bad, "advice": chosen_advice}, ensure_ascii=False)
    if m == 3:
        names = ", ".join(pick_names) if pick_names else "these pieces"
        eng = f"For this look, pair it with {names}. The palette stays balanced and elevated, perfect for any occasion."
        return json.dumps({"recommendedProductIds": chosen_ids, "advice": eng}, ensure_ascii=False)
    if m == 4:
        rep = f"Phong cách {occasion} sang trọng tinh tế. " * 4
        return json.dumps({"recommendedProductIds": chosen_ids, "advice": f"{chosen_advice} {rep.strip()}"}, ensure_ascii=False)
    body = json.dumps({"recommendedProductIds": chosen_ids, "advice": chosen_advice}, ensure_ascii=False)
    return f"Dưới đây là gợi ý phối đồ của mình:\n```json\n{body}\n```"
