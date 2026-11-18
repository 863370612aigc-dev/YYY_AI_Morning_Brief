import unittest

from src.normalizer import NewsItem
from src.summarizer import build_lead_stories, build_report, canonical_story_url, format_published, item_to_report_entry


def item(
    title,
    *,
    source="Source A",
    url="https://example.com/article",
    published_at="2026-11-18T00:00:00Z",
    summary_raw="A useful article summary.",
    category="global_ai",
    language="en",
    score=80,
):
    return NewsItem(
        title=title,
        url=url,
        source=source,
        published_at=published_at,
        summary_raw=summary_raw,
        category=category,
        language=language,
        collected_at="2026-11-18T08:00:00+08:00",
        score=score,
    )


def entries(items):
    return [
        {**item_to_report_entry(value), "_published_at_source": value.published_at}
        for value in items
    ]


class LeadStoriesTests(unittest.TestCase):
    def test_report_adds_fact_only_lead_stories_without_changing_briefing(self):
        items = [
            item("Primary AI investment story", source="Source A", url="https://a.example/story"),
            item("Policy story", source="Source B", url="https://b.example/story", category="policy", language="zh"),
        ]

        report = build_report(items, "2026-11-18", context={}, use_llm=False)

        self.assertEqual(len(report["lead_stories"]), 2)
        self.assertEqual(
            set(report["lead_stories"][0]),
            {"title", "source", "url", "published_at", "summary", "section"},
        )
        self.assertEqual(report["lead_stories"][0]["title"], items[0].title)
        self.assertEqual(report["lead_stories"][0]["url"], items[0].url)
        self.assertEqual(report["lead_stories"][0]["published_at"], "2026-11-18 08:00")
        self.assertIn("briefing", report)

    def test_selects_at_most_three_with_known_time_and_source_section_diversity(self):
        stories = build_lead_stories(entries(
            [
                item("High score known A", source="A", url="https://a.example/1", score=95),
                item("Second known A", source="A", url="https://a.example/2", score=94),
                item("Known B policy", source="B", url="https://b.example/1", category="policy", language="zh", score=70),
                item("Known C overseas", source="C", url="https://c.example/1", score=60),
                item("Unknown D", source="D", url="https://d.example/1", published_at=None, score=100),
            ]
        ))

        self.assertEqual(len(stories), 3)
        self.assertEqual([story["source"] for story in stories], ["A", "B", "C"])
        self.assertEqual(stories[-1]["published_at"], "2026-11-18 08:00")

    def test_unknown_time_can_fill_remaining_slot_after_known_stories(self):
        stories = build_lead_stories(entries(
            [
                item("Known story one", source="A", url="https://a.example/1"),
                item("Known story two", source="B", url="https://b.example/1"),
                item("Unknown but valid story", source="C", url="https://c.example/1", published_at=None, score=99),
            ]
        ))

        self.assertEqual(len(stories), 3)
        self.assertEqual(stories[-1]["title"], "Unknown but valid story")
        self.assertEqual(stories[-1]["published_at"], "")

    def test_better_duplicate_wins_before_url_or_title_deduplication(self):
        stories = build_lead_stories(entries([
            item(
                "Same article title",
                source="A",
                url="https://example.com/story?utm_source=old",
                published_at=None,
                score=20,
            ),
            item(
                "Same article title",
                source="A",
                url="https://example.com/story?utm_medium=new",
                published_at="2026-11-18T01:00:00Z",
                score=95,
            ),
        ]))

        self.assertEqual(len(stories), 1)
        self.assertEqual(stories[0]["published_at"], "2026-11-18 09:00")

    def test_drops_invalid_links_and_deduplicates_tracking_url_and_long_title(self):
        stories = build_lead_stories(entries(
            [
                item("A sufficiently descriptive event title", source="A", url="https://example.com/story?utm_source=x"),
                item("A sufficiently descriptive event title", source="B", url="https://other.example/story"),
                item("Different valid story", source="C", url="https://example.com/other#fragment"),
                item("No URL story", source="D", url="ftp://example.com/no"),
                item("Missing source story", source="", url="https://valid.example/story"),
                item("Placeholder source story", source="Unknown", url="https://valid.example/unknown"),
                item("Short", source="E", url="https://valid.example/short"),
            ]
        ))

        self.assertEqual([story["title"] for story in stories], [
            "A sufficiently descriptive event title",
            "Different valid story",
            "Short",
        ])

    def test_blank_summary_when_missing_or_repeating_title(self):
        stories = build_lead_stories(entries(
            [
                item("A repeated headline", summary_raw="A repeated headline", url="https://a.example/1"),
                item("Another headline", summary_raw="Another headline!", url="https://b.example/1"),
                item("Useful headline", summary_raw="Independent context about the event.", url="https://c.example/1"),
            ]
        ))

        self.assertEqual(stories[0]["title"], "Useful headline")
        summaries = {story["title"]: story["summary"] for story in stories}
        self.assertEqual(summaries, {
            "A repeated headline": "",
            "Another headline": "",
            "Useful headline": "Independent context about the event.",
        })

    def test_formats_valid_dates_in_beijing_and_rejects_invalid_dates(self):
        self.assertEqual(format_published("2026-11-17T23:30:00Z"), "2026-11-18 07:30")
        self.assertEqual(format_published("2026-11-18T01:30:00-05:00"), "2026-11-18 14:30")
        self.assertEqual(format_published("not-a-date"), "")
        self.assertEqual(format_published("2026-11-18 09:00"), "")

    def test_preserves_sina_fallback_fragment_that_contains_article_id(self):
        self.assertEqual(
            canonical_story_url("https://finance.sina.com.cn/7x24/#id=123&utm_source=x"),
            "https://finance.sina.com.cn/7x24/#id=123",
        )


if __name__ == "__main__":
    unittest.main()
