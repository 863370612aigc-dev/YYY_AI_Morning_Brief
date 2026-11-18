import unittest

from src.email_renderer import render_email


def report(**overrides):
    value = {
        "title": "AI产业链盘前情报",
        "report_date": "2026-11-18",
        "one_line_conclusion": "关注算力订单。",
        "items": [],
        "sections": {"policy": [], "domestic": [], "overseas": []},
        "stock_radar": [],
        "risk_tips": [],
        "us_market": {},
        "lead_stories": [],
        "catalyst_entries": {},
    }
    value.update(overrides)
    return value


class EventEmailTests(unittest.TestCase):
    def test_unusable_secondary_url_does_not_interrupt_render_or_create_an_appendix(self):
        entry = {"title": "事件标题", "source": "来源甲", "url": "https://example.org/main",
                 "related_sources": [{"source": "来源乙", "url": "https://["}]}
        html, text = render_email(report(items=[entry], catalyst_entries={"技术催化": [entry]}))
        self.assertIn("https://example.org/main", html)
        self.assertNotIn("https://[", html)
        self.assertNotIn("多来源原文", text)

    def test_catalyst_event_merges_duplicates_and_keeps_clickable_sources(self):
        html, text = render_email(
            report(
                lead_stories=[
                    {
                        "title": "主事件",
                        "source": "主来源",
                        "url": "https://example.com/main",
                        "published_at": "",
                        "summary": "",
                        "section": "domestic",
                        "related_sources": [
                            {"source": "副来源", "title": "副报道", "url": "https://example.com/related"},
                            {"source": "坏链接", "title": "不应出现", "url": "ftp://example.com/no"},
                        ],
                    }
                ],
                catalyst_entries={
                    "订单催化": [
                        {
                            "title": "主事件",
                            "source": "主来源",
                            "url": "https://example.com/main",
                            "related_sources": [
                                {"source": "副来源", "title": "副报道", "url": "https://example.com/related"},
                                {"source": "另一来源", "title": "另一报道", "url": "https://example.com/other"},
                            ],
                        },
                        {
                            "title": "主事件",
                            "source": "重复栏目",
                            "url": "https://example.com/main",
                            "related_sources": [],
                        },
                    ]
                },
            )
        )
        self.assertEqual(html.count('href="https://example.com/main"'), 2)
        self.assertIn("副报道", html)
        self.assertIn("另一报道", html)
        self.assertNotIn("ftp://example.com/no", html)
        self.assertIn("https://example.com/related", text)
        self.assertIn("https://example.com/other", text)
        self.assertIn("副来源", text)

    def test_non_lead_catalyst_gets_compact_plain_text_appendix(self):
        _, text = render_email(
            report(
                lead_stories=[
                    {
                        "title": "导读事件",
                        "source": "来源A",
                        "url": "https://example.com/lead",
                        "published_at": "2026-11-18 05:30",
                        "summary": "",
                        "section": "policy",
                    }
                ],
                catalyst_entries={
                    "政策催化": [
                        {
                            "title": "未进入导读的合并事件",
                            "source": "来源B",
                            "url": "https://example.com/event",
                            "related_sources": [
                                {"source": "来源C", "title": "交叉报道", "url": "https://example.com/c"},
                            ],
                        }
                    ]
                },
            )
        )
        self.assertIn("多来源原文", text)
        self.assertIn("主来源：来源B｜https://example.com/event", text)
        self.assertIn("副来源：来源C｜交叉报道｜https://example.com/c", text)

    def test_sections_and_stock_headlines_keep_secondary_sources(self):
        html, _ = render_email(
            report(
                sections={
                    "policy": [],
                    "domestic": [
                        {
                            "title": "产业事件",
                            "source": "主来源",
                            "url": "https://example.com/primary",
                            "related_sources": [
                                {"source": "副来源", "title": "副标题", "url": "https://example.com/secondary"}
                            ],
                        }
                    ],
                    "overseas": [],
                },
                stock_radar=[
                    {
                        "name": "公司",
                        "ticker": "000001.SZ",
                        "headlines": [
                            {
                                "title": "关联新闻",
                                "source": "新闻源",
                                "url": "https://example.com/headline",
                                "related_sources": [
                                    {"source": "交叉源", "title": "交叉新闻", "url": "https://example.com/cross"}
                                ],
                            }
                        ],
                    }
                ],
                catalyst_entries={},
            )
        )
        self.assertIn("副标题", html)
        self.assertIn("交叉新闻", html)

    def test_legacy_string_catalysts_still_render(self):
        html, text = render_email(
            report(catalyst_entries=None, catalysts={"政策催化": ["旧版字符串事件"]})
        )
        self.assertIn("旧版字符串事件", html)
        self.assertNotIn("多来源原文", text)


if __name__ == "__main__":
    unittest.main()
