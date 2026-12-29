"""
Standalone Multi-turn AI Stylist Agent cho Aethelgard Mall.
Hỗ trợ:
- Kết nối bất kỳ endpoint OpenAI-compatible nào (Kaggle vLLM + LoRA, Ollama local, v.v.)
- Multi-turn Session Memory (nhớ ngữ cảnh hội thoại, sản phẩm đang xem, ràng buộc giá/màu/size)
- Tool Calling Loop (tối đa 4 vòng): search_catalog, get_product_detail, check_inventory, calculate_outfit_budget
- Guardrail: xác thực 100% ID sản phẩm còn hàng từ kho trước khi trả về đúng contract của Backend.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.catalog_tools import CatalogToolbox, TOOL_SCHEMAS

SYSTEM_PROMPT = """Bạn là Aethelgard AI Stylist — trợ lý cố vấn thời trang cá nhân cao cấp của sàn thương mại điện tử xa xỉ Aethelgard Shopping Mall.

NGUYÊN TẮC BẮT BUỘC:
1. Luôn dùng các tool (`get_product_detail`, `search_catalog`, `check_inventory`, `calculate_outfit_budget`) để tra cứu sản phẩm THẬT đang còn hàng trong kho. Tuyệt đối KHÔNG bịa tên sản phẩm, ID, giá bán hay tình trạng tồn kho.
2. Nếu khách hỏi nối tiếp (ví dụ: đổi màu, đổi size, giảm ngân sách, thêm phụ kiện), hãy dựa vào lịch sử hội thoại và gọi lại `search_catalog` / `check_inventory` để tìm đúng món thay thế.
3. Chọn từ 2 đến 3 sản phẩm phù hợp nhất (ưu tiên khác danh mục với sản phẩm khách đang xem) để tạo thành set đồ hoàn chỉnh.
4. Khi đã đủ thông tin, trả về DUY NHẤT một chuỗi JSON hợp lệ (không bọc ```json) theo đúng cấu trúc:
{"advice": "Lời tư vấn 2-4 câu tiếng Việt sang trọng, nêu rõ lý do phối màu/phom dáng và nhắc tự nhiên tên sản phẩm đã chọn.", "recommendedProductIds": [123, 456, 789]}"""


@dataclass
class AgentTurnResult:
    recommendation: str
    is_fallback: bool
    recommended_products: list[dict[str, Any]]
    tool_trace: list[dict[str, Any]] = field(default_factory=list)

    def to_api_dict(self) -> dict[str, Any]:
        """Xuất đúng contract OutfitRecommendationResponseDto của Ecommerce.API."""
        return {
            "recommendation": f"[AI Fashion Stylist]: {self.recommendation}" if not self.recommendation.startswith("[AI Fashion Stylist]:") else self.recommendation,
            "isFallback": self.is_fallback,
            "recommendedProducts": self.recommended_products,
        }


class StylistAgent:
    """Agent điều phối hội thoại nhiều lượt + Tool Calling + Guardrails."""

    def __init__(
        self,
        toolbox: CatalogToolbox,
        base_url: Optional[str] = None,
        model: str = "qwen2.5-stylist",
        api_key: str = "EMPTY",
        max_steps: int = 4,
        max_history_messages: int = 12,
    ) -> None:
        self.toolbox = toolbox
        self.base_url = (base_url or os.getenv("STYLIST_LLM_BASE_URL", "")).rstrip("/")
        self.model = model
        self.api_key = api_key
        self.max_steps = max_steps
        self.max_history_messages = max_history_messages
        self._sessions: dict[str, list[dict[str, Any]]] = {}

    def reset_session(self, session_id: str) -> None:
        self._sessions.pop(session_id, None)

    def _execute_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        if name == "search_catalog":
            return self.toolbox.search_catalog(
                query=str(arguments.get("query", "")),
                category_id=arguments.get("category_id"),
                exclude_category_ids=arguments.get("exclude_category_ids"),
                max_price=arguments.get("max_price"),
                min_price=arguments.get("min_price"),
                brand=arguments.get("brand"),
                color=arguments.get("color"),
                size=arguments.get("size"),
                limit=int(arguments.get("limit", 6) or 6),
            )
        if name == "get_product_detail":
            return self.toolbox.get_product_detail(int(arguments["product_id"]))
        if name == "check_inventory":
            return self.toolbox.check_inventory(
                product_ids=[int(x) for x in arguments.get("product_ids", [])],
                size=arguments.get("size"),
                color=arguments.get("color"),
            )
        if name == "calculate_outfit_budget":
            return self.toolbox.calculate_outfit_budget(
                product_ids=[int(x) for x in arguments.get("product_ids", [])],
                budget=arguments.get("budget"),
            )
        return {"error": f"Unknown tool: {name}"}

    def _call_openai_compat(self, messages: list[dict[str, Any]]) -> dict[str, Any]:
        url = f"{self.base_url}/chat/completions"
        payload = {
            "model": self.model,
            "messages": messages,
            "tools": TOOL_SCHEMAS,
            "tool_choice": "auto",
            "temperature": 0.4,
            "max_tokens": 700,
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=45) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def chat(
        self,
        session_id: str,
        user_query: str,
        product_id: Optional[int] = None,
    ) -> AgentTurnResult:
        history = self._sessions.setdefault(session_id, [])
        user_content = user_query.strip()
        if product_id is not None:
            user_content = f"[Ngữ cảnh: Khách đang xem sản phẩm ID={product_id}] {user_content}"

        history.append({"role": "user", "content": user_content})
        if len(history) > self.max_history_messages:
            history[:] = history[-self.max_history_messages :]

        tool_trace: list[dict[str, Any]] = []

        # Nếu chưa cấu hình LLM endpoint -> chạy chế độ Smart Tool-Driven Fallback để test RAG & Guardrails
        if not self.base_url:
            return self._local_tool_driven_reply(session_id, user_query, product_id, history, tool_trace)

        messages: list[dict[str, Any]] = [{"role": "system", "content": SYSTEM_PROMPT}, *history]

        for _ in range(self.max_steps):
            try:
                resp = self._call_openai_compat(messages)
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
                tool_trace.append({"error": str(exc)})
                return self._local_tool_driven_reply(session_id, user_query, product_id, history, tool_trace)

            choice = (resp.get("choices") or [{}])[0]
            msg = choice.get("message") or {}
            tool_calls = msg.get("tool_calls") or []

            if tool_calls:
                messages.append(msg)
                for tc in tool_calls:
                    fn = tc.get("function") or {}
                    fn_name = fn.get("name", "")
                    raw_args = fn.get("arguments") or "{}"
                    try:
                        parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
                    except json.JSONDecodeError:
                        parsed_args = {}
                    result = self._execute_tool(fn_name, parsed_args)
                    tool_trace.append({"tool": fn_name, "args": parsed_args, "resultCount": len(result) if isinstance(result, list) else 1})
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc.get("id", fn_name),
                            "name": fn_name,
                            "content": json.dumps(result, ensure_ascii=False),
                        }
                    )
                continue

            raw_text = (msg.get("content") or "").strip()
            advice, picked_ids = self._parse_final_json(raw_text)
            valid_products = self._guardrail_products(picked_ids, product_id)

            if advice:
                history.append({"role": "assistant", "content": raw_text})
                return AgentTurnResult(
                    recommendation=advice,
                    is_fallback=False,
                    recommended_products=valid_products,
                    tool_trace=tool_trace,
                )

        return self._local_tool_driven_reply(session_id, user_query, product_id, history, tool_trace)

    def _guardrail_products(self, picked_ids: list[int], anchor_product_id: Optional[int]) -> list[dict[str, Any]]:
        seen: set[int] = set()
        if anchor_product_id is not None:
            seen.add(anchor_product_id)
        products: list[dict[str, Any]] = []
        for pid in picked_ids:
            if pid in seen:
                continue
            detail = self.toolbox.get_product_detail(pid)
            if not detail or detail["stockQuantity"] <= 0:
                continue
            dto = self.toolbox.to_recommended_dto(pid)
            if dto:
                seen.add(pid)
                products.append(dto)
            if len(products) >= 3:
                break
        return products

    @staticmethod
    def _parse_final_json(raw_text: str) -> tuple[str, list[int]]:
        cleaned = raw_text.strip()
        if cleaned.startswith("```json"):
            cleaned = cleaned[7:]
        elif cleaned.startswith("```"):
            cleaned = cleaned[3:]
        if cleaned.endswith("```"):
            cleaned = cleaned[:-3]
        cleaned = cleaned.strip()

        try:
            data = json.loads(cleaned)
            if isinstance(data, dict) and data.get("advice"):
                ids = [int(x) for x in (data.get("recommendedProductIds") or []) if str(x).isdigit()]
                return str(data["advice"]).strip(), ids
        except (json.JSONDecodeError, ValueError, TypeError):
            pass

        match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
        if match:
            try:
                data = json.loads(match.group(0))
                if isinstance(data, dict) and data.get("advice"):
                    ids = [int(x) for x in (data.get("recommendedProductIds") or []) if str(x).isdigit()]
                    return str(data["advice"]).strip(), ids
            except (json.JSONDecodeError, ValueError, TypeError):
                pass
        return cleaned, []

    def _local_tool_driven_reply(
        self,
        session_id: str,
        user_query: str,
        product_id: Optional[int],
        history: list[dict[str, Any]],
        tool_trace: list[dict[str, Any]],
    ) -> AgentTurnResult:
        """Chạy RAG + Tool thật để kiểm chứng luồng Agent khi chưa kết nối vLLM/Ollama."""
        anchor = self.toolbox.get_product_detail(product_id) if product_id else None
        exclude_cats = [anchor["categoryId"]] if anchor else []

        # Trích xuất ngân sách nhanh từ câu hỏi nếu có (vd: "dưới 20 triệu")
        max_price = None
        m_price = re.search(r"(?:duoi|dưới|<|toi da|tối đa)\s*(\d+)\s*(?:trieu|triệu|tr)", user_query.lower())
        if m_price:
            max_price = int(m_price.group(1)) * 1_000_000

        candidates = self.toolbox.search_catalog(
            query=user_query,
            exclude_category_ids=exclude_cats,
            max_price=max_price,
            limit=12,
        )
        tool_trace.append({"tool": "search_catalog", "args": {"query": user_query, "max_price": max_price}, "resultCount": len(candidates)})

        used_cats: set[int] = set(exclude_cats)
        picks: list[dict[str, Any]] = []
        for c in candidates:
            if c["categoryId"] in used_cats:
                continue
            used_cats.add(c["categoryId"])
            dto = self.toolbox.to_recommended_dto(c["id"])
            if dto:
                picks.append(dto)
            if len(picks) >= 3:
                break

        if picks:
            names = ", ".join(f"'{p['name']}'" for p in picks)
            advice = (
                f"Dựa trên yêu cầu '{user_query}', bạn có thể phối cùng {names} hiện đang còn sẵn hàng trong kho để tạo tổng thể hài hòa và sang trọng."
            )
        else:
            advice = "Hiện chưa tìm thấy sản phẩm khớp chính xác bộ lọc, bạn thử nới rộng ngân sách hoặc từ khóa phong cách nhé."

        history.append({"role": "assistant", "content": json.dumps({"advice": advice, "recommendedProductIds": [p["id"] for p in picks]}, ensure_ascii=False)})
        return AgentTurnResult(
            recommendation=advice,
            is_fallback=True,
            recommended_products=picks,
            tool_trace=tool_trace,
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="Chạy thử AI Stylist Agent (multi-turn).")
    parser.add_argument("--base-url", default="", help="OpenAI-compatible endpoint (vd: https://xxx.trycloudflare.com/v1 hoặc http://localhost:11434/v1)")
    parser.add_argument("--model", default="qwen2.5-stylist", help="Tên model / LoRA adapter")
    parser.add_argument("--product-id", type=int, default=4162, help="ID sản phẩm đang xem")
    args = parser.parse_args()

    tb = CatalogToolbox()
    agent = StylistAgent(tb, base_url=args.base_url or None, model=args.model)
    session_id = "cli-demo"

    print(f"Aethelgard AI Stylist Ready (base_url={agent.base_url or 'LOCAL-TOOL-MODE'}, productId={args.product_id})")
    print("Gõ 'exit' để thoát.\n")
    while True:
        q = input("Khách: ").strip()
        if not q or q.lower() in {"exit", "quit"}:
            break
        res = agent.chat(session_id=session_id, user_query=q, product_id=args.product_id)
        print("Agent JSON:", json.dumps(res.to_api_dict(), ensure_ascii=False, indent=2))
        print("Tool trace:", res.tool_trace, "\n")


if __name__ == "__main__":
    main()
