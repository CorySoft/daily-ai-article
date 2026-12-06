"""第三条线（免费额度观察）的离线门槛测试：不碰 Brave / HN / LLM / 生图 API。"""
import os
import tempfile
import unittest
from datetime import date, timedelta
from unittest import mock

import free_plan
import free_search
import free_write


def offer_item(**kwargs):
    item = {
        "title": "Free API credits for new developers",
        "url": "https://platform.openai.com/docs/pricing",
        "description": "Official free tier, 5 dollars in credits, 90 days",
        "source": "Brave",
        "pub_date": date.today().isoformat(),
        "hotness": 12,
    }
    item.update(kwargs)
    return item


def offer_plan(**kwargs):
    plan = {
        "topic": "OpenAI 免费额度能用多久",
        "angle": "从条款看免费额度的真实边界",
        "core_view": "官方免费层仍值得用，但别把它当长期方案",
        "outline": ["额度", "资格", "限制", "对比", "建议"],
        "facts": ["额度 5 美元", "90 天有效"],
        "source_title": "Free API credits for new developers",
        "source_url": "https://platform.openai.com/docs/pricing",
        "offer": {
            "name": "API free credits",
            "provider": "OpenAI",
            "category": "token",
            "quota": "5 美元额度 / 90 天",
            "quota_quote": "Official free tier: 5 dollars in credits, valid for 90 days.",
            "conditions": "新注册账号，需绑定支付方式",
            "valid_until": "90 天",
            "official_url": "https://platform.openai.com/docs/pricing",
            "gotchas": "过期后按量计费",
        },
    }
    plan.update(kwargs)
    return plan


class GateTest(unittest.TestCase):
    def test_accepts_official_https_offer(self):
        ok, reason = free_search.gate(offer_item())
        self.assertTrue(ok, reason)

    def test_rejects_non_official_domain(self):
        ok, reason = free_search.gate(offer_item(url="https://blog.example.com/free-credits"))
        self.assertFalse(ok)
        self.assertIn("官方域名", reason)

    def test_rejects_github_repo_page(self):
        ok, reason = free_search.gate(offer_item(url="https://github.com/someone/free-tier-list"))
        self.assertFalse(ok)
        self.assertIn("仓库页", reason)

    def test_accepts_github_docs_page(self):
        ok, reason = free_search.gate(offer_item(
            url="https://docs.github.com/en/billing/managing-billing-for-github-copilot/about-billing-for-github-copilot"))
        self.assertTrue(ok, reason)

    def test_rejects_plain_http(self):
        ok, reason = free_search.gate(offer_item(url="http://platform.openai.com/docs/pricing"))
        self.assertFalse(ok)
        self.assertIn("HTTPS", reason)

    def test_rejects_grey_techniques(self):
        ok, reason = free_search.gate(offer_item(
            title="薅羊毛：批量注册领免费会员",
            description="接码平台批量注册",
        ))
        self.assertFalse(ok)
        self.assertTrue("risk" in reason or "灰产" in reason, reason)

    def test_accepts_ai_studio_pricing_page(self):
        # 2026-12-06 复盘：ai.google.dev 不在白名单导致 seed 被误杀
        ok, reason = free_search.gate(offer_item(
            title="Google AI Studio / Gemini API free tier",
            url="https://ai.google.dev/pricing",
            description="Official free tier with rate limits",
        ))
        self.assertTrue(ok, reason)

    def test_accepts_vendor_chatgpt_pricing_path(self):
        # URL 路径里的品牌词不应按「仿冒品牌」误判厂商自己的定价页
        ok, reason = free_search.gate(offer_item(
            title="ChatGPT free plan",
            url="https://openai.com/chatgpt/pricing/",
            description="Official free plan features and limits",
        ))
        self.assertTrue(ok, reason)

    def test_seed_catalog_all_pass_gates(self):
        # seed 是每天至少 3 条的保底，任何一条被误杀都应在这里先炸
        seeds = free_search._seed_items()
        self.assertEqual(len(seeds), len(free_search.SEED_OFFERS))
        self.assertGreaterEqual(len(seeds), free_search.MIN_CANDIDATES)

    def test_rejects_stale_offer(self):
        old = (date.today() - timedelta(days=45)).isoformat()
        ok, reason = free_search.gate(offer_item(pub_date=old))
        self.assertFalse(ok)
        self.assertIn("过期", reason)

    def test_rejects_page_without_free_signal(self):
        ok, reason = free_search.gate(offer_item(
            title="Developer pricing", description="Pay as you go rates"))
        self.assertFalse(ok)
        self.assertIn("免费层信号", reason)

    def test_normalize_url_ignores_scheme_query_and_slash(self):
        self.assertEqual(
            free_search.normalize_url("https://platform.openai.com/docs/pricing/?utm=a"),
            free_search.normalize_url("http://platform.openai.com/docs/pricing"),
        )

    def test_mark_featured_dedups(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(free_search, "FEATURED_PATH", os.path.join(tmp, "featured.json")):
                free_search.mark_featured("https://platform.openai.com/docs/pricing/")
                free_search.mark_featured("https://platform.openai.com/docs/pricing?utm=b")
                free_search.mark_featured("https://www.volcano.com/free")
                self.assertEqual(len(free_search.load_featured()), 2)


class PlanValidateTest(unittest.TestCase):
    def setUp(self):
        self.urls = {offer_plan()["source_url"]}

    def test_accepts_well_anchored_plan(self):
        ok, problems = free_plan._validate(offer_plan(), self.urls)
        self.assertTrue(ok, problems)

    def test_rejects_unanchored_source_url(self):
        ok, problems = free_plan._validate(offer_plan(source_url="https://other.example/x"), self.urls)
        self.assertFalse(ok)
        self.assertTrue(any("source_url" in p for p in problems), problems)

    def test_rejects_vague_quota(self):
        ok, problems = free_plan._validate(offer_plan(
            offer={**offer_plan()["offer"], "quota": "很多免费额度"}), self.urls)
        self.assertFalse(ok)
        self.assertTrue(any("数字" in p for p in problems), problems)

    def test_rejects_non_official_terms_url(self):
        ok, problems = free_plan._validate(offer_plan(
            offer={**offer_plan()["offer"], "official_url": "https://deals.example.com/free"}),
            self.urls)
        self.assertFalse(ok)
        self.assertTrue(any("官方域名" in p for p in problems), problems)

    def test_rejects_grey_conditions(self):
        ok, problems = free_plan._validate(offer_plan(
            offer={**offer_plan()["offer"], "conditions": "批量注册并接码验证"}), self.urls)
        self.assertFalse(ok)
        self.assertTrue(any("红线" in p for p in problems), problems)

    def test_rejects_yangmao_title(self):
        ok, problems = free_plan._validate(offer_plan(topic="薅羊毛攻略"), self.urls)
        self.assertFalse(ok)
        self.assertTrue(any("红线" in p for p in problems), problems)

    def test_requires_outline(self):
        ok, problems = free_plan._validate(offer_plan(outline=["一", "二"]), self.urls)
        self.assertFalse(ok)
        self.assertTrue(any("outline" in p for p in problems), problems)

    def test_accepts_quota_quote_grounded_in_material(self):
        materials = {
            "https://platform.openai.com/docs/pricing":
                "Official free tier: 5 dollars in credits, valid for 90 days.",
        }
        ok, problems = free_plan._validate(offer_plan(), self.urls, materials)
        self.assertTrue(ok, problems)

    def test_rejects_quota_quote_not_in_material(self):
        """2026-12-06 复盘：Groq 稿编出「150M tokens/月」，素材里根本没有这个数。"""
        materials = {"https://platform.openai.com/docs/pricing":
                     "Official free tier with rate limits. No monthly token pool is published."}
        ok, problems = free_plan._validate(offer_plan(), self.urls, materials)
        self.assertFalse(ok)
        self.assertTrue(any("素材原文" in p for p in problems), problems)

    def test_rejects_quota_quote_without_digits(self):
        materials = {"https://platform.openai.com/docs/pricing":
                     "Official free tier, 5 dollars in credits, 90 days."}
        plan = offer_plan(offer={**offer_plan()["offer"], "quota_quote": "官方免费层没有公布具体额度"})
        ok, problems = free_plan._validate(plan, self.urls, materials)
        self.assertFalse(ok)
        self.assertTrue(any("不含数字" in p for p in problems), problems)


class StructureTest(unittest.TestCase):
    def test_structure_for_returns_one_of_rotating_skeletons(self):
        for day in (date(2026, 11, 14), date(2026, 11, 15), date(2026, 11, 16)):
            self.assertIn(free_write.structure_for(day), free_write.STRUCTURES)
        self.assertEqual(len(set(free_write.STRUCTURES)), 5)

    def test_free_word_limits_leave_room_for_clause_breakdown(self):
        """2026-12-06 复盘：3450~3650 字的完整稿被 3400 硬闸门丢掉。"""
        from util import (FREE_ACCEPT_WORD_MAX, FREE_TARGET_WORD_MAX,
                          FREE_ACCEPT_WORD_MIN, FREE_TARGET_WORD_MIN)
        self.assertGreater(FREE_TARGET_WORD_MAX, 3200)
        self.assertGreater(FREE_ACCEPT_WORD_MAX, 3400)
        self.assertGreater(FREE_TARGET_WORD_MIN, 2400)
        self.assertGreater(FREE_ACCEPT_WORD_MIN, 2200)


class EnrichTest(unittest.TestCase):
    def test_quota_window_prefers_dense_section(self):
        """2026-12-06 复盘：GCP 的 Compute Engine 段落在 3000 字之后，必须按数字密度选窗口。"""
        text = ("Free Tier 导航 开始使用 " + "无关内容" * 60
                + " Free Tier | Compute Engine | 1 non-preemptible e2-micro | "
                  "30 GB-months standard persistent disk | 1 GB egress "
                + "尾部导航" * 100)
        window = free_search._quota_window(text, size=400, hint="Google Cloud e2-micro")
        self.assertIn("30 GB-months", window)
        self.assertIn("e2-micro", window)

    def test_quota_window_picks_text_with_numbers(self):
        text = "导航 免费 开始使用 " + ("无关段落" * 80) + " Free tier: 30 RPM, 1000 RPD, 200000 TPD"
        window = free_search._quota_window(text, size=400)
        self.assertIn("30 RPM", window)
        self.assertIn("1000 RPD", window)

    def test_slim_collected_prefers_quota_excerpt(self):
        from util import slim_collected
        collected = {"sources": [{"query": "token offers", "results": [{
            "title": "Groq free tier",
            "url": "https://console.groq.com/docs/rate-limits",
            "description": "official free tier",
            "full_text": "导航文案" * 100,
            "quota_excerpt": "Free tier: 30 RPM, 1000 RPD, 8000 TPM, 200000 TPD",
        }]}]}
        text = slim_collected(collected, max_chars=12000, max_items=6, excerpt_len=600)
        self.assertIn("30 RPM", text)
        self.assertIn("200000 TPD", text)


if __name__ == "__main__":
    unittest.main()
