"""11 月 18 日晨报中的两篇原文，以及单独标记的后续进展反例。"""
import unittest
from datetime import datetime

from bs4 import BeautifulSoup

from src.brief_export import build_brief_payload
from src.classifier import classify_items, select_balanced
from src.deduplicator import dedupe_current_batch
from src.email_renderer import render_email
from src.normalizer import normalize_item
from src.summarizer import build_report
from src.utils import CONFIG_DIR, load_yaml


ISSUE = datetime.fromisoformat("2026-11-18T06:00:00+08:00")
IT = "https://www.ithome.com/1/028/545.htm"
DRIVERS = "https://news.mydrivers.com/1/1166/1166538.htm"
COMMITTEE = "国家安全与出口管制监督委员会"
ARTICLES = (
    ("IT之家", IT, "英伟达董事会设立" + COMMITTEE, "2026-11-17T23:05:09+08:00",
     "报道介绍了委员会的董事会监督职责，并提到今后将按季度开会。"),
    ("快科技", DRIVERS, "黄仁勋辞任CEO后 英伟达首次重大调整！成立" + COMMITTEE,
     "2026-11-18T00:39:46+08:00", "报道说明英伟达宣布设立董事会常设委员会，并介绍其职责与成员。"),
)


def replay(articles=ARTICLES):
    items = [normalize_item(dict(source=source, url=url, title=title, published_at=published,
                                 summary_raw=summary, category="global_ai"), ISSUE)
             for source, url, title, published, summary in articles]
    configs = [load_yaml(CONFIG_DIR / (name + ".yaml")) for name in
               ("keywords", "sector_watchlist", "stock_watchlist", "policy_keywords")]
    ranked = classify_items(items, *configs, 35, ISSUE)
    unique, _ = dedupe_current_batch(ranked)
    return build_report(select_balanced(unique, 26), ISSUE.date().isoformat(),
                        {"sector_config": configs[1]}, use_llm=False)


class CommitteeReportTests(unittest.TestCase):
    def test_actual_pair_has_one_event_and_both_originals_in_each_reader_format(self):
        report = replay()
        self.assertEqual(len(report["items"]), 1)
        self.assertEqual(len(report["catalysts"]["风险催化"]), 1)
        html, text = render_email(report)
        doc = BeautifulSoup(html, "html.parser")
        risk_label = doc.find(string="风险催化")
        self.assertIsNotNone(risk_label)
        urls = {IT, DRIVERS}
        self.assertEqual({a["href"] for a in risk_label.find_parent("td").select("a[href]")}, urls)
        for href in urls:
            self.assertIn(href, text)
        workbench = build_brief_payload(report, generated_at=ISSUE.isoformat())
        self.assertEqual(set(workbench["sources"]), {"IT之家", "快科技"})
        sections = {sec["id"]: sec for sec in workbench["sections"]}
        for key in ("briefing", "catalysts", report["items"][0]["section"]):
            rows = sections[key]["items"]
            self.assertEqual(len(rows), 1, key)
            self.assertEqual({rows[0]["url"], *(r["url"] for r in rows[0]["related_sources"])}, urls)

    def test_convening_and_issuing_report_are_separate_from_formation(self):
        # 以下两条是验收反例，不是该公司的真实后续新闻。
        followups = (
            ("模拟来源甲", "https://example.org/meeting", "英伟达" + COMMITTEE + "首次召开会议",
             "2026-11-18T04:00:00+08:00", "这是成立之后的首次会议。"),
            ("模拟来源乙", "https://example.org/report", "英伟达" + COMMITTEE + "发布首份工作报告",
             "2026-11-18T05:00:00+08:00", "委员会已发布报告。"),
        )
        report = replay(ARTICLES + followups)
        self.assertEqual(len(report["items"]), 3)
        grouped = [row for row in report["items"] if row.get("related_sources")]
        self.assertEqual(len(grouped), 1)
        self.assertEqual({grouped[0]["url"], grouped[0]["related_sources"][0]["url"]}, {IT, DRIVERS})
        self.assertTrue({r[1] for r in followups}.issubset({row["url"] for row in report["items"]}))
