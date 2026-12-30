"""Đọc danh sách biến thể Size/Màu/Tồn kho thật từ bảng ProductVariants (chế độ chỉ đọc)."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any
from urllib.parse import quote


def _connect_ro(db_path: Path) -> sqlite3.Connection:
    base = quote(db_path.resolve().as_posix(), safe="/:")
    last_exc: Exception | None = None
    for params in ("mode=ro", "mode=ro&immutable=1"):
        try:
            conn = sqlite3.connect(f"file:{base}?{params}", uri=True)
            conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
            conn.row_factory = sqlite3.Row
            return conn
        except sqlite3.OperationalError as exc:
            last_exc = exc
    raise sqlite3.OperationalError(f"Không mở được DB {db_path}: {last_exc}")


def load_variants_map(db_path: Path) -> dict[int, list[dict[str, Any]]]:
    """Tải toàn bộ ProductVariants thành dict[product_id -> list[variant]]."""
    out: dict[int, list[dict[str, Any]]] = {}
    with _connect_ro(db_path) as conn:
        rows = conn.execute(
            """
            SELECT ProductId, Size, Color, Price, StockQuantity
            FROM ProductVariants
            ORDER BY ProductId, Id
            """
        ).fetchall()
        for r in rows:
            pid = int(r["ProductId"])
            out.setdefault(pid, []).append(
                {
                    "size": str(r["Size"] or "").strip(),
                    "color": str(r["Color"] or "").strip(),
                    "price": float(r["Price"] or 0),
                    "stock": int(r["StockQuantity"] or 0),
                }
            )
    return out


def get_product_options(
    variants_map: dict[int, list[dict[str, Any]]],
    tb: Any,
    product_id: int,
) -> dict[str, Any]:
    """Trả về danh sách Size/Màu (kèm tổng tồn kho) và lựa chọn mặc định còn hàng."""
    raw = variants_map.get(int(product_id), [])
    size_stock: dict[str, int] = {}
    color_stock: dict[str, int] = {}

    for v in raw:
        st = max(0, int(v.get("stock") or 0))
        sz = str(v.get("size") or "").strip()
        cl = str(v.get("color") or "").strip()
        if sz:
            size_stock[sz] = size_stock.get(sz, 0) + st
        if cl:
            color_stock[cl] = color_stock.get(cl, 0) + st

    detail = tb.get_product_detail(int(product_id)) if tb else None
    fallback_stock = int(detail.get("stockQuantity") or 0) if detail else 0

    if not size_stock:
        for sz in (detail.get("sizes") or [] if detail else []):
            size_stock[str(sz).strip()] = fallback_stock
    if not color_stock:
        for cl in (detail.get("colors") or [] if detail else []):
            color_stock[str(cl).strip()] = fallback_stock

    sizes = [{"value": k, "stock": v} for k, v in size_stock.items()]
    colors = [{"value": k, "stock": v} for k, v in color_stock.items()]

    default_size = next((s["value"] for s in sizes if s["stock"] > 0), sizes[0]["value"] if sizes else "")
    default_color = next((c["value"] for c in colors if c["stock"] > 0), colors[0]["value"] if colors else "")
    return {
        "sizes": sizes,
        "colors": colors,
        "default_size": default_size,
        "default_color": default_color,
        "variants": raw,
        "fallback_stock": fallback_stock,
    }


def resolve_variant_stock(
    options: dict[str, Any],
    size: str,
    color: str,
) -> int:
    """Tính tồn kho cho cặp (size, color) cụ thể."""
    raw = options.get("variants") or []
    if not raw:
        return int(options.get("fallback_stock") or 0)
    matched = [
        int(v.get("stock") or 0)
        for v in raw
        if (not size or v.get("size") == size) and (not color or v.get("color") == color)
    ]
    if matched:
        return sum(max(0, x) for x in matched)
    return 0
