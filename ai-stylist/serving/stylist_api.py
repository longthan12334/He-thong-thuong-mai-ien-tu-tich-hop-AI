"""
Aethelgard AI Stylist — Web độc lập 2 trang (không hiển thị trong giao diện web chính).
Chạy mặc định tại: http://localhost:8000
  - /       Trang chat AI + Hoàn Thiện Bộ Đồ + Hồ sơ cơ thể + Thác nước 3 tầng
  - /cloud  Trang điền link TryCloudflare & bật Mức 2
"""

from __future__ import annotations

import argparse
import os
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

ROOT_DIR = Path(__file__).resolve().parent.parent
for _p in (ROOT_DIR, ROOT_DIR / "retrieval", ROOT_DIR / "agent", ROOT_DIR / "eval"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from agent.stylist_agent_v2 import MAINTENANCE_MESSAGE, StylistAgentV2
from core.catalog_tools import CATEGORIES, CatalogToolbox
from core.collection_matcher import (
    build_match_reason,
    compute_collection_starter,
    pick_replacement_item,
)
from core.style_profile import StyleProfile, estimate_vn_size
from retrieval.hybrid_rrf import HybridCatalogRetriever
from core.variants import get_product_options, load_variants_map
from serving.cloud_bridge import (
    DEFAULT_API_KEY,
    DEFAULT_ENV_PATH,
    DEFAULT_MODEL,
    check_connection,
    check_connection_cached,
    load_env_config,
    normalize_urls,
    ping_llm,
    save_env_config,
)

print("[AI Sidecar] Đang nạp catalog 4.200 sản phẩm, biến thể & Hybrid RAG...", flush=True)
tb = CatalogToolbox()
variants_map = load_variants_map(tb.db_path)
retriever = HybridCatalogRetriever(tb)
in_stock_items = [it for it in tb._items if it.stock_quantity > 0]

_agent_lock = threading.Lock()
_agent_cache: dict[tuple[str, str, str], StylistAgentV2] = {}


def _get_agent(base_url: str, api_key: str, model: str) -> StylistAgentV2:
    _, api_v1_url = normalize_urls(base_url)
    key = (api_v1_url, (api_key or DEFAULT_API_KEY).strip(), (model or DEFAULT_MODEL).strip())
    with _agent_lock:
        ag = _agent_cache.get(key)
        if ag is None:
            ag = StylistAgentV2(
                tb,
                retriever=retriever,
                base_url=api_v1_url or None,
                model=key[2],
                api_key=key[1],
            )
            _agent_cache[key] = ag
        return ag


def _dto_with_meta(pid: int, anchor_id: Optional[int] = None, profile: Optional[StyleProfile] = None) -> Optional[dict[str, Any]]:
    dto = tb.to_recommended_dto(pid)
    item = tb._by_id.get(pid)
    if not dto or not item:
        return None
    eff_cat = retriever._effective_category(item)
    dto["categoryId"] = eff_cat
    dto["categoryName"] = CATEGORIES.get(eff_cat, dto.get("categoryName"))
    dto["gender"] = item.gender
    dto["brand"] = item.brand
    dto["stockQuantity"] = item.stock_quantity
    dto["options"] = get_product_options(variants_map, tb, pid)
    if anchor_id and anchor_id in tb._by_id:
        dto["matchReason"] = build_match_reason(tb._by_id[anchor_id], item, eff_cat, "", profile)
    return dto


def _sanitize_status(cfg: dict[str, str], res: dict[str, Any]) -> dict[str, Any]:
    return {
        "level2Online": res["status"] == "online",
        "status": res["status"],
        "summary": res["summary"],
        "baseUrl": cfg.get("base_url") or "",
        "model": cfg.get("model") or DEFAULT_MODEL,
        "hasApiKey": bool((cfg.get("api_key") or "").strip()),
        "availableModels": res.get("available_models") or [],
        "healthMs": res.get("health_ms"),
        "modelsMs": res.get("models_ms"),
        "details": res.get("details") or {},
    }


WEB_DIR = Path(__file__).resolve().parent / "web"
app = FastAPI(title="Aethelgard AI Stylist", version="2.0.0")
ADMIN_ENABLED = os.getenv("STYLIST_ADMIN_ENABLED", "true").lower() == "true"
CORS_ORIGINS = [origin.strip() for origin in os.getenv(
    "STYLIST_CORS_ORIGINS", "http://localhost:3001,http://127.0.0.1:3001"
).split(",") if origin.strip()]


def require_cloud_admin() -> None:
    if not ADMIN_ENABLED:
        raise HTTPException(status_code=404, detail="Cloud administration is disabled")


@app.get("/health")
def health():
    # Readiness is independent of the optional remote LLM and does not call it.
    if not in_stock_items:
        raise HTTPException(status_code=503, detail="Catalog not ready")
    return {"status": "ok", "catalogCount": len(tb._items), "inStockCount": len(in_stock_items)}
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)
if WEB_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")


@app.get("/", include_in_schema=False)
def page_ai_stylist():
    return FileResponse(str(WEB_DIR / "index.html"))


@app.get("/cloud", include_in_schema=False)
def page_ai_cloud():
    require_cloud_admin()
    return FileResponse(str(WEB_DIR / "cloud.html"))


class CloudConfigRequest(BaseModel):
    baseUrl: str = ""
    apiKey: Optional[str] = None
    model: Optional[str] = None


class StarterRequest(BaseModel):
    anchorId: int
    profile: Optional[dict[str, Any]] = None
    expandAll: bool = False


class ChatRequest(BaseModel):
    sessionId: str = Field(default_factory=lambda: f"web-{uuid.uuid4().hex[:8]}")
    query: str
    anchorId: Optional[int] = None
    profile: Optional[dict[str, Any]] = None


class SwapRequest(BaseModel):
    anchorId: int
    oldProductId: int
    excludeIds: list[int] = Field(default_factory=list)
    profile: Optional[dict[str, Any]] = None
    maxPrice: Optional[float] = None


class ResetRequest(BaseModel):
    sessionId: str


@app.get("/api/ai/status")
def api_status(fresh: bool = Query(default=False)):
    cfg = load_env_config(DEFAULT_ENV_PATH)
    if fresh:
        res = check_connection(cfg["base_url"], cfg["api_key"], cfg["model"], timeout=4.0)
    else:
        res = check_connection_cached(cfg["base_url"], cfg["api_key"], cfg["model"], timeout=2.5, ttl_seconds=30.0)
    if not ADMIN_ENABLED:
        online = res["status"] == "online"
        return {"level2Online": online, "status": res["status"],
                "summary": "LLM online" if online else "Local fallback"}
    return _sanitize_status(cfg, res)


@app.post("/api/ai/cloud/config")
def api_cloud_config(req: CloudConfigRequest):
    require_cloud_admin()
    cur = load_env_config(DEFAULT_ENV_PATH)
    new_key = (req.apiKey or "").strip() or cur.get("api_key") or DEFAULT_API_KEY
    new_model = (req.model or "").strip() or cur.get("model") or DEFAULT_MODEL
    cfg = save_env_config(DEFAULT_ENV_PATH, base_url=req.baseUrl, api_key=new_key, model=new_model)
    res = check_connection(cfg["base_url"], cfg["api_key"], cfg["model"], timeout=5.0)
    return _sanitize_status(cfg, res)


@app.post("/api/ai/cloud/check")
def api_cloud_check(req: CloudConfigRequest):
    require_cloud_admin()
    cur = load_env_config(DEFAULT_ENV_PATH)
    url = (req.baseUrl or "").strip() or cur.get("base_url") or ""
    key = (req.apiKey or "").strip() or cur.get("api_key") or DEFAULT_API_KEY
    model = (req.model or "").strip() or cur.get("model") or DEFAULT_MODEL
    _, api_v1_url = normalize_urls(url)
    cfg = {"base_url": api_v1_url, "api_key": key, "model": model}
    res = check_connection(api_v1_url, key, model, timeout=5.0)
    return _sanitize_status(cfg, res)


@app.post("/api/ai/cloud/ping")
def api_cloud_ping(req: CloudConfigRequest):
    require_cloud_admin()
    cur = load_env_config(DEFAULT_ENV_PATH)
    url = (req.baseUrl or "").strip() or cur.get("base_url") or ""
    key = (req.apiKey or "").strip() or cur.get("api_key") or DEFAULT_API_KEY
    model = (req.model or "").strip() or cur.get("model") or DEFAULT_MODEL
    return ping_llm(url, key, model)


@app.get("/api/ai/categories")
def api_categories():
    return [{"id": cid, "name": name} for cid, name in sorted(CATEGORIES.items())]


@app.get("/api/ai/products")
def api_products(
    q: str = Query(default=""),
    categoryId: Optional[int] = Query(default=None),
    limit: int = Query(default=24, ge=1, le=60),
):
    ql = q.strip().lower()
    matched = []
    for it in in_stock_items:
        eff_cat = retriever._effective_category(it)
        if categoryId is not None and eff_cat != categoryId:
            continue
        if ql and (ql not in it.name.lower() and ql not in it.brand.lower() and ql != str(it.id)):
            continue
        matched.append(
            {
                "id": it.id,
                "name": it.name,
                "brand": it.brand,
                "categoryId": eff_cat,
                "categoryName": CATEGORIES.get(eff_cat, it.category_name),
                "gender": it.gender,
                "basePrice": it.base_price,
                "imageUrl": it.image_url,
                "stockQuantity": it.stock_quantity,
            }
        )
        if len(matched) >= limit:
            break
    return {"items": matched, "total": len(matched)}


@app.get("/api/ai/product/{product_id}")
def api_product_detail(product_id: int):
    d = tb.get_product_detail(product_id)
    item = tb._by_id.get(product_id)
    if not d or not item:
        raise HTTPException(status_code=404, detail="Không tìm thấy sản phẩm")
    eff_cat = retriever._effective_category(item)
    d["categoryId"] = eff_cat
    d["categoryName"] = CATEGORIES.get(eff_cat, d.get("categoryName"))
    d["options"] = get_product_options(variants_map, tb, product_id)
    return d


@app.post("/api/ai/starter")
def api_starter(req: StarterRequest):
    prof = StyleProfile.from_dict(req.profile)
    picks, label, hidden_more = compute_collection_starter(
        tb,
        retriever,
        req.anchorId,
        profile=prof if not prof.is_empty() else None,
        expand_all=req.expandAll,
    )
    anchor_dto = _dto_with_meta(req.anchorId, profile=prof if not prof.is_empty() else None)
    for p in picks:
        p["options"] = get_product_options(variants_map, tb, int(p["id"]))
    return {
        "anchor": anchor_dto,
        "sectionLabel": label,
        "picks": picks,
        "hiddenMore": hidden_more,
        "suggestedSize": estimate_vn_size(prof, fallback_gender=(anchor_dto or {}).get("gender")),
    }


@app.post("/api/ai/chat")
def api_chat(req: ChatRequest):
    cfg = load_env_config(DEFAULT_ENV_PATH)
    prof = StyleProfile.from_dict(req.profile)
    eff_url = (cfg.get("base_url") or "").strip()
    is_lvl2_online = False
    if eff_url:
        h_res = check_connection_cached(eff_url, cfg.get("api_key", DEFAULT_API_KEY), cfg.get("model", DEFAULT_MODEL), timeout=2.5, ttl_seconds=30.0)
        is_lvl2_online = h_res["status"] == "online"

    agent = _get_agent(eff_url if is_lvl2_online else "", cfg.get("api_key", DEFAULT_API_KEY), cfg.get("model", DEFAULT_MODEL))
    t0 = time.perf_counter()
    res = agent.chat(
        session_id=req.sessionId,
        user_query=req.query,
        product_id=req.anchorId,
        profile=prof if not prof.is_empty() else None,
    )
    latency_ms = round((time.perf_counter() - t0) * 1000.0, 1)
    advice = (res.recommendation or "").strip() or MAINTENANCE_MESSAGE
    is_maint = (res.turn_type == "maintenance") or (advice == MAINTENANCE_MESSAGE)

    anchor_obj = tb._by_id.get(req.anchorId) if req.anchorId else None
    picks = list(res.recommended_products or [])
    for p in picks:
        pid = int(p["id"])
        p["options"] = get_product_options(variants_map, tb, pid)
        if anchor_obj and pid in tb._by_id:
            p["matchReason"] = build_match_reason(anchor_obj, tb._by_id[pid], int(p.get("categoryId") or 0), "", prof if not prof.is_empty() else None)

    return {
        "sessionId": req.sessionId,
        "advice": advice,
        "isMaintenance": is_maint,
        "picks": picks,
        "constraints": dict(res.constraints or {}),
        "level2Online": is_lvl2_online and not res.is_fallback,
        "latencyMs": latency_ms,
    }


@app.post("/api/ai/swap")
def api_swap(req: SwapRequest):
    prof = StyleProfile.from_dict(req.profile)
    rep = pick_replacement_item(
        tb,
        retriever,
        req.anchorId,
        req.oldProductId,
        set(req.excludeIds) | {req.anchorId, req.oldProductId},
        profile=prof if not prof.is_empty() else None,
        max_price=req.maxPrice,
    )
    if rep is None:
        return {"found": False, "item": None}
    rep["options"] = get_product_options(variants_map, tb, int(rep["id"]))
    return {"found": True, "item": rep}


@app.post("/api/ai/reset")
def api_reset(req: ResetRequest):
    with _agent_lock:
        for ag in _agent_cache.values():
            ag.reset_session(req.sessionId)
    return {"ok": True}


def main() -> None:
    import uvicorn

    parser = argparse.ArgumentParser(description="Chạy web riêng Aethelgard AI Stylist (2 trang: / & /cloud).")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    print(f">>> AI Stylist:    http://localhost:{args.port}/", flush=True)
    print(f">>> Kết nối Cloud: http://localhost:{args.port}/cloud", flush=True)
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
