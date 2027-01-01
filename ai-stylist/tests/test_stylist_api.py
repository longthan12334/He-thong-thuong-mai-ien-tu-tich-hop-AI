"""Offline contract tests against an isolated copy of the seeded catalog."""
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class StylistApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        db = Path(cls.temp.name) / "fashion_mall.db"
        shutil.copyfile(ROOT.parent / "backend/src/Ecommerce.API/fashion_mall.db", db)
        env = patch.dict(os.environ, {"FASHION_MALL_DB_PATH": str(db),
                                      "STYLIST_ADMIN_ENABLED": "false",
                                      "STYLIST_LLM_BASE_URL": "",
                                      "STYLIST_CORS_ORIGINS": ""})
        env.start()
        cls.addClassCleanup(env.stop)
        from serving import stylist_api
        cls.api = stylist_api
        cls.anchor = stylist_api.in_stock_items[0].id
        cls.client = TestClient(stylist_api.app)
        cls.addClassCleanup(cls.client.close)

    def setUp(self):
        self.api._agent_cache.clear()
        config = patch.object(self.api, "load_env_config", return_value={
            "base_url": "", "api_key": "", "model": "qwen2.5-14b-stylist"})
        config.start()
        self.addCleanup(config.stop)
        network = patch("urllib.request.urlopen", side_effect=AssertionError("Offline tests must not use network"))
        network.start()
        self.addCleanup(network.stop)

    def test_health_is_independent_of_cloud(self):
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["status"], "ok")
        self.assertGreater(payload["catalogCount"], 0)
        self.assertGreater(payload["inStockCount"], 0)
        with patch.object(self.api, "in_stock_items", []):
            self.assertEqual(self.client.get("/health").status_code, 503)

    def test_status_omits_cloud_config(self):
        response = self.client.get("/api/ai/status")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["level2Online"])
        self.assertEqual(set(response.json()), {"level2Online", "status", "summary"})

    def test_cloud_admin_disabled(self):
        self.assertEqual(self.client.get("/cloud").status_code, 404)
        for path in ("config", "check", "ping"):
            with self.subTest(path=path):
                self.assertEqual(self.client.post(f"/api/ai/cloud/{path}", json={}).status_code, 404)

    def test_catalog_product_contract(self):
        response = self.client.get(f"/api/ai/product/{self.anchor}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["id"], self.anchor)
        self.assertIn("options", response.json())
        self.assertEqual(self.client.get("/api/ai/product/-1").status_code, 404)

    def test_starter_has_real_items(self):
        response = self.client.post("/api/ai/starter", json={"anchorId": self.anchor})
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["anchor"]["id"], self.anchor)
        self.assertTrue(payload["picks"])
        for item in payload["picks"]:
            self.assertNotEqual(item["id"], self.anchor)
            self.assertIn(item["id"], self.api.tb._by_id)
            self.assertGreater(self.api.tb._by_id[item["id"]].stock_quantity, 0)
            self.assertIn("options", item)

    def test_offline_chat_and_maintenance(self):
        def ask(query):
            return self.client.post("/api/ai/chat", json={"sessionId": "test-session",
                "anchorId": self.anchor, "query": query})
        result = ask("Gợi ý phối đồ đi tiệc sang trọng")
        self.assertEqual(result.status_code, 200)
        data = result.json()
        self.assertFalse(data["isMaintenance"])
        self.assertFalse(data["level2Online"])
        self.assertTrue(data["picks"])
        self.assertLessEqual(len(data["picks"]), 3)
        self.assertTrue(all(item["id"] in self.api.tb._by_id for item in data["picks"]))
        complex_result = ask("Tại sao nên mặc kiểu này?")
        self.assertEqual(complex_result.status_code, 200)
        self.assertTrue(complex_result.json()["isMaintenance"])
        self.assertEqual(complex_result.json()["picks"], [])

    def test_guardrail_rejects_unknown_and_duplicate_ids(self):
        agent = self.api._get_agent("", "", "qwen2.5-14b-stylist")
        other = next(item.id for item in self.api.in_stock_items if item.id != self.anchor)
        picked = agent._guardrail_picks([self.anchor, -1, other, other], self.anchor, None)
        self.assertEqual([item["id"] for item in picked], [other])


if __name__ == "__main__":
    unittest.main()
