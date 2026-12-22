"""文本工具与去重逻辑测试。"""

from __future__ import annotations

import unittest
from datetime import datetime, timezone

import support  # noqa: F401

from ai_news.dedup import HistoryItem, dedup_cross_day, dedup_same_day
from ai_news.models import Article
from ai_news.textutil import (
    canonical_url,
    clean_html,
    contains_any,
    extract_numbers,
    jaccard,
    normalize_title,
    similarity,
    title_tokens,
    truncate,
)

NOW = datetime(2026, 12, 22, 8, 0, tzinfo=timezone.utc)


def make_article(title, url, source="S", weight=5.0, hours_ago=1, summary="", lang="en"):
    published = NOW.replace(hour=max(0, 8 - hours_ago))
    return Article(
        title=title,
        url=url,
        canonical_url=canonical_url(url),
        source=source,
        source_weight=weight,
        lang=lang,
        published_at=published,
        summary=summary,
        tokens=title_tokens(title),
        numbers=extract_numbers(title),
    )


class TestTextUtil(unittest.TestCase):
    def test_clean_html(self):
        self.assertEqual(clean_html("<p>Hello <b>world</b></p>"), "Hello world")
        self.assertEqual(clean_html("<script>x=1</script>正文"), "正文")
        self.assertEqual(clean_html("a &amp; b"), "a & b")

    def test_truncate(self):
        text = "第一句话。第二句话很长很长很长很长很长很长很长很长很长。"
        out = truncate(text, 20)
        self.assertTrue(out.endswith("…") or out.endswith("。"))
        self.assertLessEqual(len(out), 25)

    def test_normalize_title_strips_source_suffix(self):
        self.assertEqual(normalize_title("某新闻标题 - 36氪"), "某新闻标题")

    def test_title_tokens_en(self):
        tokens = title_tokens("OpenAI releases GPT-5.2 model")
        self.assertIn("openai", tokens)
        self.assertIn("gpt", tokens)
        self.assertNotIn("the", tokens)

    def test_title_tokens_zh_bigrams(self):
        tokens = title_tokens("字节跳动发布大模型")
        self.assertIn("大模", tokens)
        self.assertIn("模型", tokens)

    def test_extract_numbers(self):
        nums = extract_numbers("GPT-5.2 vs Claude 4.5 and v3")
        self.assertIn("5.2", nums)
        self.assertIn("4.5", nums)
        self.assertIn("3", nums)

    def test_canonical_url(self):
        self.assertEqual(
            canonical_url("https://www.example.com/a/?utm_source=rss&id=1#frag"),
            "https://example.com/a?id=1",
        )
        self.assertEqual(canonical_url("https://example.com/a/"), "https://example.com/a")

    def test_similarity(self):
        a = title_tokens("OpenAI releases GPT-5.2 model for developers")
        b = title_tokens("OpenAI releases GPT-5.2 model for developers today")
        self.assertGreater(jaccard(a, b), 0.7)
        c = title_tokens("完全无关的一则中文新闻标题")
        self.assertLess(similarity(a, c), 0.2)

    def test_contains_any_word_boundary(self):
        self.assertTrue(contains_any("This is an AI story", (" ai ",)))
        self.assertFalse(contains_any("apple releases new app store", (" ai ",)))
        self.assertFalse(contains_any("rapid growth", ("api",)))
        self.assertTrue(contains_any("人工智能大会", ("人工智能",)))


class TestSameDayDedup(unittest.TestCase):
    def test_url_duplicate(self):
        items = [
            make_article("Title A", "https://example.com/x?utm_source=a", weight=9),
            make_article("Title A", "https://www.example.com/x", weight=5),
        ]
        kept, removed = dedup_same_day(items, 0.8)
        self.assertEqual(len(kept), 1)
        self.assertEqual(removed, 1)
        self.assertEqual(kept[0].source_weight, 9)  # 保留权重高的

    def test_similar_titles(self):
        items = [
            make_article("OpenAI releases GPT-5.2 with better reasoning", "https://a.com/1", weight=9),
            make_article("OpenAI releases GPT-5.2 with better reasoning today", "https://b.com/2", weight=6),
            make_article("欧盟发布 AI 监管新规", "https://c.com/3", lang="zh"),
        ]
        kept, removed = dedup_same_day(items, 0.8)
        self.assertEqual(len(kept), 2)
        self.assertEqual(removed, 1)


class TestCrossDayDedup(unittest.TestCase):
    def _history(self, title, url, date="2026-12-21"):
        return HistoryItem(
            title=title,
            canonical_url=canonical_url(url),
            tokens=title_tokens(title),
            numbers=extract_numbers(title),
            date=date,
        )

    def test_no_history(self):
        items = [make_article("Something new", "https://a.com/1")]
        kept, removed, progress = dedup_cross_day(items, [], 0.72, 0.92)
        self.assertEqual(len(kept), 1)
        self.assertEqual((removed, progress), (0, 0))

    def test_exact_url_removed(self):
        items = [make_article("Title", "https://a.com/1")]
        history = [self._history("Title", "https://a.com/1")]
        kept, removed, _ = dedup_cross_day(items, history, 0.72, 0.92)
        self.assertEqual(len(kept), 0)
        self.assertEqual(removed, 1)

    def test_high_similarity_removed(self):
        items = [make_article("OpenAI releases GPT-5.2 model for developers", "https://b.com/2")]
        history = [self._history("OpenAI releases GPT-5.2 model for developers", "https://a.com/1")]
        kept, removed, _ = dedup_cross_day(items, history, 0.72, 0.92)
        self.assertEqual(len(kept), 0)
        self.assertEqual(removed, 1)

    def test_new_version_kept_as_progress(self):
        items = [make_article("OpenAI releases GPT-5.3 model for developers", "https://b.com/2")]
        history = [self._history("OpenAI releases GPT-5.2 model for developers", "https://a.com/1")]
        kept, removed, progress = dedup_cross_day(items, history, 0.72, 0.92)
        self.assertEqual(len(kept), 1)
        self.assertEqual(progress, 1)
        self.assertTrue(kept[0].is_progress)
        self.assertIn("2026-12-21", kept[0].progress_note)

    def test_unrelated_kept(self):
        items = [make_article("欧盟通过 AI 法案实施细则", "https://b.com/2", lang="zh")]
        history = [self._history("OpenAI releases GPT-5.2 model", "https://a.com/1")]
        kept, removed, _ = dedup_cross_day(items, history, 0.72, 0.92)
        self.assertEqual(len(kept), 1)
        self.assertEqual(removed, 0)


if __name__ == "__main__":
    unittest.main()
