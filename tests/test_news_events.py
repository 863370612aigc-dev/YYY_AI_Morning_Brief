import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from src.deduplicator import dedupe_current_batch, dedupe_items, mark_seen, normalize_title
from src.normalizer import NewsItem
from src.utils import stable_hash


NOW = datetime.fromisoformat("2026-11-18T06:00:00+08:00")


def same_event(first, second):
    return dedupe_current_batch([first, second])[1] == 1


def story(title, url, source, *, summary="", score=80, published="2026-11-18T00:00:00+08:00"):
    return NewsItem(
        title=title,
        url=url,
        source=source,
        published_at=published,
        summary_raw=summary,
        category="global_ai",
        language="zh",
        collected_at=NOW.isoformat(),
        score=score,
    )


class NewsEventTests(unittest.TestCase):
    def test_it_home_and_mydrivers_nvidia_committee_reports_merge(self):
        primary = story(
            "英伟达董事会设立国家安全与出口管制监督委员会",
            "https://www.ithome.com/1/028/545.htm",
            "IT之家",
            summary="委员会将按季度召开会议并明确主席组成。",
            published="2026-11-17T23:05:09+08:00",
            score=90,
        )
        follow_up = story(
            "黄仁勋辞任CEO后 英伟达首次重大调整！成立国家安全与出口管制监督委员会",
            "https://news.mydrivers.com/1/1166/1166538.htm",
            "快科技",
            summary="委员会将按季度召开会议并明确主席组成。",
            published="2026-11-18T00:39:46+08:00",
            score=80,
        )

        kept, removed = dedupe_current_batch([primary, follow_up])

        self.assertEqual(removed, 1)
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0].title, primary.title)
        self.assertEqual(
            kept[0].related_sources,
            [{"source": "快科技", "title": follow_up.title, "url": follow_up.url}],
        )

    def test_force_and_normal_batch_paths_apply_event_merge(self):
        first = story(
            "英伟达董事会设立国家安全与出口管制监督委员会",
            "https://www.ithome.com/1/028/545.htm",
            "IT之家",
        )
        second = story(
            "黄仁勋辞任CEO后 英伟达首次重大调整！成立国家安全与出口管制监督委员会",
            "https://news.mydrivers.com/1/1166/1166538.htm",
            "快科技",
        )
        with tempfile.TemporaryDirectory() as directory:
            with patch("src.deduplicator.SEEN_PATH", Path(directory) / "seen.json"):
                normal, normal_removed = dedupe_items([first, second], NOW)
                force, force_removed = dedupe_current_batch([first, second])

        self.assertEqual((len(normal), normal_removed), (1, 1))
        self.assertEqual((len(force), force_removed), (1, 1))

    def test_proposed_established_and_followup_stages_do_not_merge(self):
        proposed = story(
            "公司拟成立国家安全委员会",
            "https://a.example/proposed",
            "来源A",
        )
        established = story(
            "公司正式成立国家安全委员会",
            "https://b.example/established",
            "来源B",
        )
        first_meeting = story(
            "公司国家安全委员会首次召开会议",
            "https://c.example/meeting",
            "来源C",
        )

        self.assertFalse(same_event(proposed, established))
        self.assertFalse(same_event(established, first_meeting))

    def test_different_subject_object_or_batch_do_not_merge(self):
        established = story("甲公司成立国家安全委员会", "https://a.example/1", "来源A")
        other_subject = story("乙公司成立国家安全委员会", "https://b.example/1", "来源B")
        other_object = story("甲公司成立出口管制委员会", "https://c.example/1", "来源C")
        other_batch = story("大疆Pocket 5系列正式涨价", "https://d.example/1", "来源D")
        pocket_four = story("大疆Pocket 4系列正式涨价", "https://e.example/1", "来源E")

        self.assertFalse(same_event(established, other_subject))
        self.assertFalse(same_event(established, other_object))
        self.assertFalse(same_event(pocket_four, other_batch))

    def test_summary_contradiction_blocks_merge(self):
        established = story(
            "公司成立国家安全委员会",
            "https://a.example/1",
            "来源A",
            summary="公司已正式成立该委员会。",
        )
        proposed = story(
            "公司成立国家安全委员会",
            "https://b.example/1",
            "来源B",
            summary="公司仍仅计划成立该委员会，尚未完成。",
        )

        self.assertFalse(same_event(established, proposed))

    def test_mark_seen_writes_primary_and_related_source_identities(self):
        primary = story("公司成立国家安全委员会", "https://a.example/1", "来源A")
        related = story("公司成立国家安全委员会", "https://b.example/1", "来源B")
        primary.related_sources = [{"source": related.source, "title": related.title, "url": related.url}]

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "seen.json"
            with patch("src.deduplicator.SEEN_PATH", path):
                mark_seen([primary], NOW)
            records = json.loads(path.read_text(encoding="utf-8"))

        self.assertEqual({record["source"] for record in records}, {"来源A", "来源B"})
        self.assertEqual({record["url"] for record in records}, {primary.url, related.url})
        ids = {record["id"] for record in records}
        self.assertIn(stable_hash(primary.url), ids)
        self.assertIn(stable_hash(related.url), ids)
        self.assertIn(stable_hash(primary.source, normalize_title(primary.title)), ids)
        self.assertIn(stable_hash(related.source, normalize_title(related.title)), ids)

    def test_historical_url_and_source_title_ids_still_block_items(self):
        url_item = story("同一链接的新标题", "https://example.test/same", "来源A")
        source_item = story("旧标题", "https://example.test/old", "来源B")

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "seen.json"
            path.write_text(
                json.dumps(
                    [
                        {"id": stable_hash(url_item.url), "sent_at": NOW.isoformat()},
                        {
                            "id": stable_hash(source_item.source, normalize_title(source_item.title)),
                            "sent_at": NOW.isoformat(),
                        },
                    ],
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            with patch("src.deduplicator.SEEN_PATH", path):
                kept, removed = dedupe_items([url_item, source_item], NOW)

        self.assertEqual((kept, removed), ([], 2))

    def test_named_document_keeps_issuer_version_and_new_stage_distinct(self):
        title = "甲研究院发布《示例技术规范1.2》"
        main = story(title, "https://a.example/main", "来源甲")
        second = story("甲研究院公布《示例技术规范1.2》", "https://b.example/version", "来源乙")
        self.assertTrue(same_event(main, second))
        for different in (
            "乙研究院公布《示例技术规范1.2》",
            "甲研究院公布《示例技术规范12》",
            "甲研究院拟发布《示例技术规范1.2》",
            "甲研究院修订后公布《示例技术规范1.2》",
        ):
            with self.subTest(title=different):
                self.assertFalse(same_event(main, story(different, "https://b.example/other", "来源乙")))
        extra = story(title, "https://b.example/report", "来源乙", summary="研究院今日发布首份工作报告。")
        self.assertFalse(same_event(main, extra))

    def test_model_release_requires_same_version_product_type_and_action(self):
        first = story("甲科技发布 Atlas-1.2 芯片", "https://a.example/main", "来源甲")
        def other(title):
            return story(title, "https://b.example/chip", "来源乙")

        self.assertTrue(same_event(first, other("甲科技正式推出 Atlas-1.2 芯片")))
        for title in ("乙科技推出 Atlas-1.2 芯片", "甲科技推出 Atlas-12 芯片",
                      "甲科技推出 Atlas-1.2 模型", "甲科技将推出 Atlas-1.2 芯片",
                      "甲科技的 Atlas-1.2 芯片开始供货"):
            with self.subTest(title=title):
                self.assertFalse(same_event(first, other(title)))

    def test_all_three_originals_are_remembered_but_next_day_progress_survives(self):
        committee = "示例技术监督委员会"
        first, second, third = [
            story("甲研究院" + action + committee, f"https://source{i}.example/news", f"来源{i}")
            for i, action in enumerate(("设立", "成立", "组建"))
        ]
        progress = story("甲研究院" + committee + "首次召开会议", "https://source1.example/meeting", "来源1")
        with tempfile.TemporaryDirectory() as directory, patch(
            "src.deduplicator.SEEN_PATH", Path(directory) / "seen.json"
        ):
            grouped, removed = dedupe_items([first, second, third], NOW)
            self.assertEqual(removed, 2)
            self.assertEqual([item["url"] for item in grouped[0].related_sources], [second.url, third.url])
            self.assertEqual(first.related_sources, [])
            self.assertEqual(dedupe_current_batch([*grouped, second, third]), (grouped, 2))
            mark_seen(grouped, NOW)
            self.assertEqual(dedupe_items([third, first, second, progress], NOW + timedelta(days=1)), ([progress], 3))


if __name__ == "__main__":
    unittest.main()
