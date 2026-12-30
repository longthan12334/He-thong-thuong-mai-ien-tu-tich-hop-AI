"""Kiểm tra trạng thái sống/chết 3 tầng cho Kaggle TryCloudflare + vLLM & đọc/ghi .env."""

from __future__ import annotations

import html
import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from dotenv import dotenv_values

DEFAULT_ENV_PATH = Path(__file__).resolve().parent / ".env"
DEFAULT_API_KEY = "aethelgard-secret-2026"
DEFAULT_MODEL = "qwen2.5-14b-stylist"


def normalize_urls(raw_url: str) -> tuple[str, str]:
    """Chuẩn hóa URL đầu vào về cặp (root_url, api_v1_url).

    Hỗ trợ:
      - '' -> ('', '')
      - 'https://xxx.trycloudflare.com' -> ('https://xxx.trycloudflare.com', 'https://xxx.trycloudflare.com/v1')
      - 'https://xxx.trycloudflare.com/v1' -> ('https://xxx.trycloudflare.com', 'https://xxx.trycloudflare.com/v1')
      - 'https://xxx.trycloudflare.com/v1/chat/completions' -> như trên
    """
    url = (raw_url or "").strip().rstrip("/")
    if not url:
        return "", ""
    if not (url.startswith("http://") or url.startswith("https://")):
        url = f"https://{url}"

    for suffix in ("/v1/chat/completions", "/chat/completions", "/v1/models", "/models", "/health"):
        if url.endswith(suffix):
            url = url[: -len(suffix)].rstrip("/")

    if url.endswith("/v1"):
        root_url = url[:-3].rstrip("/")
        api_v1_url = url
    else:
        root_url = url
        api_v1_url = f"{url}/v1"
    return root_url, api_v1_url


def load_env_config(env_path: Path = DEFAULT_ENV_PATH) -> dict[str, str]:
    """Đọc cấu hình LLM từ serving/.env (fallback sang biến môi trường / mặc định)."""
    file_vals: dict[str, str | None] = dotenv_values(env_path) if env_path.exists() else {}
    raw_url = (file_vals.get("STYLIST_LLM_BASE_URL") or os.getenv("STYLIST_LLM_BASE_URL") or "").strip()
    api_key = (file_vals.get("STYLIST_LLM_API_KEY") or os.getenv("STYLIST_LLM_API_KEY") or DEFAULT_API_KEY).strip()
    model = (file_vals.get("STYLIST_LLM_MODEL") or os.getenv("STYLIST_LLM_MODEL") or DEFAULT_MODEL).strip()
    root_url, api_v1_url = normalize_urls(raw_url)
    return {
        "base_url": api_v1_url,
        "root_url": root_url,
        "api_key": api_key,
        "model": model,
    }


def save_env_config(
    env_path: Path = DEFAULT_ENV_PATH,
    base_url: str = "",
    api_key: str = DEFAULT_API_KEY,
    model: str = DEFAULT_MODEL,
) -> dict[str, str]:
    """Ghi cấu hình mới vào serving/.env và đồng bộ os.environ ngay lập tức."""
    root_url, api_v1_url = normalize_urls(base_url)
    clean_key = (api_key or "").strip() or DEFAULT_API_KEY
    clean_model = (model or "").strip() or DEFAULT_MODEL

    env_path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# Dán URL trycloudflare mỗi lần bật Kaggle `boot.sh serve` (có thể có hoặc không có /v1)",
        f"STYLIST_LLM_BASE_URL={api_v1_url}",
        f"STYLIST_LLM_API_KEY={clean_key}",
        f"STYLIST_LLM_MODEL={clean_model}",
        "",
    ]
    env_path.write_text("\n".join(lines), encoding="utf-8")

    os.environ["STYLIST_LLM_BASE_URL"] = api_v1_url
    os.environ["STYLIST_LLM_API_KEY"] = clean_key
    os.environ["STYLIST_LLM_MODEL"] = clean_model
    return {
        "base_url": api_v1_url,
        "root_url": root_url,
        "api_key": clean_key,
        "model": clean_model,
    }


def _make_badge_html(status: str, summary: str, api_v1_url: str = "", model: str = "") -> str:
    palette = {
        "online": ("#065f46", "#ecfdf5", "#a7f3d0", "#10b981", "ONLINE"),
        "auth_error": ("#92400e", "#fffbeb", "#fde68a", "#f59e0b", "LỖI API KEY"),
        "missing_model": ("#92400e", "#fffbeb", "#fde68a", "#f59e0b", "THIẾU LORA"),
        "offline": ("#991b1b", "#fef2f2", "#fecaca", "#ef4444", "OFFLINE"),
        "unconfigured": ("#334155", "#f8fafc", "#e2e8f0", "#94a3b8", "CHƯA CẤU HÌNH"),
    }
    fg, bg, border, dot_color, label = palette.get(status, palette["offline"])
    esc_summary = html.escape(summary)
    meta = ""
    if api_v1_url:
        meta = f'<span style="opacity:.82;font-size:12px;">URL: <code>{html.escape(api_v1_url)}</code> · Model: <code>{html.escape(model)}</code></span>'
    return (
        f'<div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;'
        f'padding:10px 16px;border-radius:12px;background:{bg};border:1px solid {border};color:{fg};'
        f'font-size:13px;line-height:1.45;font-family:Outfit,system-ui,sans-serif;">'
        f'<div style="display:inline-flex;align-items:center;gap:9px;">'
        f'<span style="display:inline-block;width:8px;height:8px;border-radius:50%;background:{dot_color};flex-shrink:0;"></span>'
        f'<strong style="letter-spacing:0.06em;font-size:11.5px;">{label}</strong>'
        f'<span style="opacity:0.4;">|</span>'
        f'<span>{esc_summary}</span>'
        f'</div>'
        f'<div>{meta}</div>'
        f'</div>'
    )


def _diagnose_http_error(code: int, url: str) -> str:
    if code in (502, 504):
        return f"HTTP {code} — Cloudflare thông nhưng vLLM trên Kaggle chưa sẵn sàng hoặc đã tắt."
    if code == 530:
        return "HTTP 530 — Tunnel TryCloudflare đã chết hoặc hết hạn (phiên Kaggle đã tắt)."
    if code in (401, 403):
        return f"HTTP {code} — Sai API Key hoặc không có quyền truy cập {url}."
    return f"HTTP {code} khi truy cập {url}."


def _diagnose_url_error(exc: Exception) -> str:
    msg = str(exc)
    low = msg.lower()
    if "getaddrinfo" in low or "name or service not known" in low or "nodename" in low:
        return "Không phân giải được DNS — Link trycloudflare có thể đã hết hạn hoặc sai chính tả."
    if "timed out" in low or "timeout" in low:
        return "Quá thời gian chờ (Timeout) — Kaggle đang tắt hoặc mạng phản hồi quá chậm."
    if "refused" in low:
        return "Kết nối bị từ chối (Connection refused) — Không có dịch vụ vLLM chạy tại địa chỉ này."
    return f"Lỗi kết nối mạng: {msg}"


import threading

_HEALTH_CACHE_LOCK = threading.Lock()
_HEALTH_CACHE: dict[tuple[str, str, str], tuple[float, dict[str, Any]]] = {}


def check_connection_cached(
    raw_url: str,
    api_key: str = DEFAULT_API_KEY,
    expected_model: str = DEFAULT_MODEL,
    timeout: float = 2.5,
    ttl_seconds: float = 30.0,
) -> dict[str, Any]:
    """Kiểm tra sống/chết có cache TTL (mặc định 30s) để rơi êm tức thì khi Kaggle đang tắt."""
    _, api_v1_url = normalize_urls(raw_url)
    key = (api_v1_url, (api_key or DEFAULT_API_KEY).strip(), (expected_model or DEFAULT_MODEL).strip())
    now = time.monotonic()
    with _HEALTH_CACHE_LOCK:
        cached = _HEALTH_CACHE.get(key)
        if cached and (now - cached[0]) < ttl_seconds:
            return cached[1]
    res = check_connection(raw_url, api_key=api_key, expected_model=expected_model, timeout=timeout)
    with _HEALTH_CACHE_LOCK:
        _HEALTH_CACHE[key] = (time.monotonic(), res)
    return res


def check_connection(
    raw_url: str,
    api_key: str = DEFAULT_API_KEY,
    expected_model: str = DEFAULT_MODEL,
    timeout: float = 5.0,
) -> dict[str, Any]:
    """Kiểm tra sống/chết tầng 1 (/health) và tầng 2 (/v1/models + xác thực Bearer key)."""
    root_url, api_v1_url = normalize_urls(raw_url)
    expected = (expected_model or DEFAULT_MODEL).strip()
    if not root_url:
        summary = "Chưa nhập link TryCloudflare — đang dùng chế độ Local Fallback."
        return {
            "status": "unconfigured",
            "badge_html": _make_badge_html("unconfigured", summary),
            "summary": summary,
            "root_url": "",
            "api_v1_url": "",
            "available_models": [],
            "health_ms": None,
            "models_ms": None,
            "details": {"layer1_health": "skipped", "layer2_models": "skipped"},
        }

    # --- Tầng 1: GET {root_url}/health ---
    health_url = f"{root_url}/health"
    health_ms: float | None = None
    try:
        t0 = time.perf_counter()
        req = urllib.request.Request(health_url, method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            health_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            health_status = resp.status
    except urllib.error.HTTPError as exc:
        summary = f"{_diagnose_http_error(exc.code, health_url)} (đang fallback cục bộ)"
        return {
            "status": "offline",
            "badge_html": _make_badge_html("offline", summary, api_v1_url, expected),
            "summary": summary,
            "root_url": root_url,
            "api_v1_url": api_v1_url,
            "available_models": [],
            "health_ms": None,
            "models_ms": None,
            "details": {"layer1_health": f"FAIL HTTP {exc.code}", "url": health_url, "layer2_models": "skipped"},
        }
    except Exception as exc:
        summary = f"{_diagnose_url_error(exc)} (đang fallback cục bộ)"
        return {
            "status": "offline",
            "badge_html": _make_badge_html("offline", summary, api_v1_url, expected),
            "summary": summary,
            "root_url": root_url,
            "api_v1_url": api_v1_url,
            "available_models": [],
            "health_ms": None,
            "models_ms": None,
            "details": {"layer1_health": f"FAIL {exc}", "url": health_url, "layer2_models": "skipped"},
        }

    # --- Tầng 2: GET {api_v1_url}/models kèm API Key ---
    models_url = f"{api_v1_url}/models"
    models_ms: float | None = None
    available_models: list[str] = []
    try:
        t1 = time.perf_counter()
        req = urllib.request.Request(
            models_url,
            headers={"Authorization": f"Bearer {(api_key or '').strip() or 'EMPTY'}"},
            method="GET",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            models_ms = round((time.perf_counter() - t1) * 1000.0, 1)
            payload = json.loads(resp.read().decode("utf-8"))
            available_models = [str(m.get("id", "")) for m in (payload.get("data") or []) if m.get("id")]
    except urllib.error.HTTPError as exc:
        is_auth = exc.code in (401, 403)
        status = "auth_error" if is_auth else "offline"
        summary = _diagnose_http_error(exc.code, models_url)
        return {
            "status": status,
            "badge_html": _make_badge_html(status, summary, api_v1_url, expected),
            "summary": summary,
            "root_url": root_url,
            "api_v1_url": api_v1_url,
            "available_models": [],
            "health_ms": health_ms,
            "models_ms": None,
            "details": {
                "layer1_health": f"OK HTTP {health_status} ({health_ms} ms)",
                "layer2_models": f"FAIL HTTP {exc.code}",
                "models_url": models_url,
            },
        }
    except Exception as exc:
        summary = _diagnose_url_error(exc)
        return {
            "status": "offline",
            "badge_html": _make_badge_html("offline", summary, api_v1_url, expected),
            "summary": summary,
            "root_url": root_url,
            "api_v1_url": api_v1_url,
            "available_models": [],
            "health_ms": health_ms,
            "models_ms": None,
            "details": {
                "layer1_health": f"OK HTTP {health_status} ({health_ms} ms)",
                "layer2_models": f"FAIL {exc}",
            },
        }

    if expected not in available_models:
        summary = (
            f"Tunnel sống nhưng chưa thấy LoRA '{expected}'. "
            f"Model đang chạy: {', '.join(available_models) or 'không rõ'}."
        )
        return {
            "status": "missing_model",
            "badge_html": _make_badge_html("missing_model", summary, api_v1_url, expected),
            "summary": summary,
            "root_url": root_url,
            "api_v1_url": api_v1_url,
            "available_models": available_models,
            "health_ms": health_ms,
            "models_ms": models_ms,
            "details": {
                "layer1_health": f"OK ({health_ms} ms)",
                "layer2_models": f"OK ({models_ms} ms) — thiếu '{expected}'",
                "available_models": available_models,
            },
        }

    summary = f"Kết nối tốt ({health_ms} ms /health · {models_ms} ms /v1/models)."
    return {
        "status": "online",
        "badge_html": _make_badge_html("online", summary, api_v1_url, expected),
        "summary": summary,
        "root_url": root_url,
        "api_v1_url": api_v1_url,
        "available_models": available_models,
        "health_ms": health_ms,
        "models_ms": models_ms,
        "details": {
            "layer1_health": f"OK HTTP {health_status} ({health_ms} ms)",
            "layer2_models": f"OK ({models_ms} ms)",
            "available_models": available_models,
        },
    }


def ping_llm(
    raw_url: str,
    api_key: str = DEFAULT_API_KEY,
    model: str = DEFAULT_MODEL,
    timeout: float = 25.0,
) -> dict[str, Any]:
    """Tầng 3: Gửi yêu cầu suy luận 1 token để chắc chắn GPU 2x T4 đang sinh chữ thật."""
    _, api_v1_url = normalize_urls(raw_url)
    if not api_v1_url:
        return {"ok": False, "latency_ms": None, "reply_preview": "", "error": "Chưa nhập URL TryCloudflare."}

    endpoint = f"{api_v1_url}/chat/completions"
    payload = {
        "model": (model or DEFAULT_MODEL).strip(),
        "messages": [{"role": "user", "content": "ping"}],
        "max_tokens": 1,
        "temperature": 0,
    }
    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {(api_key or '').strip() or 'EMPTY'}",
        },
        method="POST",
    )
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            data = json.loads(resp.read().decode("utf-8"))
            content = (
                data.get("choices", [{}])[0]
                .get("message", {})
                .get("content", "")
            )
            return {
                "ok": True,
                "latency_ms": latency_ms,
                "reply_preview": str(content).strip() or "(1 token)",
                "error": "",
            }
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", errors="ignore")[:240]
        except Exception:
            pass
        return {
            "ok": False,
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 1),
            "reply_preview": "",
            "error": f"{_diagnose_http_error(exc.code, endpoint)} {body}".strip(),
        }
    except Exception as exc:
        return {
            "ok": False,
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 1),
            "reply_preview": "",
            "error": _diagnose_url_error(exc),
        }
