import unittest

from bs4 import BeautifulSoup
from src.email_renderer import render_email


def base_report(**overrides):
    report = {
        "title": "AI产业链盘前情报",
        "report_date": "2026-11-18",
        "subtitle": "美股走势",
        "one_line_conclusion": "今日重点关注算力与存储。",
        "items": [],
        "sections": {"policy": [], "domestic": [], "overseas": []},
        "risk_tips": ["政策与订单信息请核验原文。"],
        "us_market": {},
    }
    report.update(overrides)
    return report


class ReaderRenderTests(unittest.TestCase):
    def test_lead_stories_are_capped_and_render_metadata_and_source(self):
        stories = [
            {
                "title": "第一条直接标题",
                "source": "官方公告",
                "url": "https://example.com/one",
                "published_at": "",
                "summary": "独立摘要。",
                "section": "政策",
            },
            {"title": "第二条", "source": "媒体", "url": "https://example.com/two"},
            {"title": "第三条", "source": "研究", "url": "https://example.com/three"},
            {"title": "不应出现", "source": "第四来源", "url": "https://example.com/four"},
        ]
        html, text = render_email(
            base_report(lead_stories=stories),
            generated_at="2026-11-18 06:00（北京时间）",
        )
        doc = BeautifulSoup(html, "html.parser")
        self.assertEqual(len(doc.find_all("a", string="第一条直接标题")), 1)
        visible = doc.body.table.get_text(" ", strip=True)
        self.assertLess(visible.index("盘前要闻"), visible.index("今日核心结论"))
        self.assertLess(text.index("盘前要闻"), text.index("核心结论"))
        self.assertIn("第三条", html)
        self.assertNotIn("不应出现", html)
        self.assertIn("发布时间未核实", html)
        self.assertIn("https://example.com/one", html)
        self.assertIn("第一条直接标题", text)
        self.assertIn("原文：https://example.com/one", text)
        self.assertIn("风险提示", text)

    def test_present_but_empty_leads_are_explicitly_empty(self):
        html, text = render_email(
            base_report(lead_stories=[]),
            generated_at="2026-11-18 06:00",
        )
        self.assertIn("盘前要闻", html)
        self.assertIn("本期暂无可列入导读的原文", html)
        self.assertIn("本期暂无可列入导读的原文", text)
        self.assertNotIn("盘前导读", html)

    def test_legacy_report_keeps_briefing_fallback(self):
        html, text = render_email(
            base_report(briefing=[{"label": "资金动向", "text": "主力资金净流入。"}])
        )
        self.assertIn("盘前导读", html)
        self.assertIn("资金动向", text)
        self.assertIn("主力资金净流入", text)

    def test_legacy_report_is_not_mutated_into_empty_new_leads(self):
        report = base_report(briefing=[{"label": "资金动向", "text": "主力资金净流入。"}])
        first_html, _ = render_email(report)
        second_html, _ = render_email(report)
        self.assertNotIn("lead_stories", report)
        self.assertIn("盘前导读", first_html)
        self.assertIn("盘前导读", second_html)

    def test_text_summary_is_data_driven_and_not_html_truncation(self):
        html, text = render_email(
            base_report(
                lead_stories=[
                    {
                        "title": "一条要闻",
                        "source": "来源",
                        "url": "https://example.com/story",
                        "published_at": "2026-11-18 05:30",
                        "summary": "简短摘要",
                        "section": "产业",
                    }
                ],
                risk_tips=["风险一", "风险二"],
            ),
            generated_at="2026-11-18 06:00",
        )
        self.assertLess(len(text), 2500)
        self.assertNotIn("完整内容请使用支持 HTML 的邮件客户端查看", text)
        self.assertIn("日期：11月18日 周三", text)
        self.assertIn("核心结论", text)
        self.assertIn("原文：https://example.com/story", text)
        self.assertIn("生成时间：", text)
        self.assertIn("· 风险一", text)
        self.assertIn("· 风险二", text)
        self.assertIn("width:100%;max-width:640px", html)
        self.assertIn("table.email-shell", html)

    def test_empty_risks_are_omitted_from_plain_text(self):
        _, text = render_email(base_report(lead_stories=[], risk_tips=[]))
        self.assertIn("盘前要闻", text)
        self.assertNotIn("暂无风险提示", text)
