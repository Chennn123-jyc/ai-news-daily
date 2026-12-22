"""解析器单元测试（不触网，使用内联样例）。"""

from __future__ import annotations

import unittest
from datetime import timezone

import support  # noqa: F401  # 保证 src 在 sys.path

from ai_news.parsers import ParseError, parse_datetime, parse_source

RSS_SAMPLE = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/"
     xmlns:dc="http://purl.org/dc/elements/1.1/">
  <channel>
    <title>Sample Feed</title>
    <item>
      <title>OpenAI releases GPT-5.2 with better reasoning</title>
      <link>https://example.com/a?utm_source=rss</link>
      <pubDate>Tue, 22 Dec 2026 05:00:00 +0000</pubDate>
      <description>&lt;p&gt;Some &lt;b&gt;HTML&lt;/b&gt; summary&lt;/p&gt;</description>
    </item>
    <item>
      <title>No link item</title>
      <pubDate>Tue, 22 Dec 2026 04:00:00 +0000</pubDate>
    </item>
    <item>
      <title>DC date item</title>
      <link>https://example.com/b</link>
      <dc:date>2026-12-21T10:30:00Z</dc:date>
      <content:encoded>encoded summary</content:encoded>
    </item>
  </channel>
</rss>
"""

ATOM_SAMPLE = b"""<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>Atom Sample</title>
  <entry>
    <title>Anthropic launches Claude 4.5</title>
    <link rel="self" href="https://example.com/self"/>
    <link rel="alternate" href="https://example.com/atom-1"/>
    <id>https://example.com/atom-1</id>
    <updated>2026-12-22T01:02:03Z</updated>
    <summary>atom summary</summary>
  </entry>
</feed>
"""

HN_SAMPLE = b"""{
  "hits": [
    {"title": "Show HN: tiny LLM router", "url": "https://example.com/hn1",
     "points": 128, "num_comments": 45, "created_at_i": 1766376000, "objectID": "1"},
    {"title": "no url item", "points": 30, "num_comments": 5,
     "created_at_i": 1766376000, "objectID": "42"}
  ]
}
"""

HF_SAMPLE = b"""[
  {"publishedAt": "2026-12-22T00:00:00.000Z",
   "title": "A paper about scaling",
   "paper": {"id": "2612.00001", "title": "A paper about scaling", "summary": "abstract text"},
   "upvotes": 12, "numComments": 3}
]
"""


class TestDateParsing(unittest.TestCase):
    def test_rfc822(self):
        dt = parse_datetime("Tue, 22 Dec 2026 05:00:00 +0000")
        self.assertEqual(dt.year, 2026)
        self.assertEqual(dt.tzinfo, timezone.utc)

    def test_iso_with_z(self):
        dt = parse_datetime("2026-12-22T01:02:03Z")
        self.assertEqual((dt.hour, dt.minute), (1, 2))

    def test_iso_with_offset(self):
        dt = parse_datetime("2026-12-22T09:00:00+08:00")
        self.assertEqual(dt.hour, 1)  # 已换算为 UTC

    def test_plain_date(self):
        dt = parse_datetime("2026-12-22")
        self.assertEqual(dt.day, 22)

    def test_invalid(self):
        self.assertIsNone(parse_datetime("not a date"))
        self.assertIsNone(parse_datetime(""))
        self.assertIsNone(parse_datetime(None))


class TestRssParser(unittest.TestCase):
    def test_parse_items_and_skip_broken(self):
        items = parse_source("rss", RSS_SAMPLE)
        self.assertEqual(len(items), 2)  # 缺 link 的条目被跳过
        self.assertEqual(items[0].title, "OpenAI releases GPT-5.2 with better reasoning")
        self.assertIn("HTML", items[0].summary)
        self.assertEqual(items[1].url, "https://example.com/b")
        self.assertIsNotNone(items[1].published_at)

    def test_atom(self):
        items = parse_source("rss", ATOM_SAMPLE)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].url, "https://example.com/atom-1")  # 取 rel=alternate

    def test_invalid_xml(self):
        with self.assertRaises(ParseError):
            parse_source("rss", b"<rss><channel><item>")


class TestJsonParsers(unittest.TestCase):
    def test_hn(self):
        items = parse_source("hn", HN_SAMPLE)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0].points, 128)
        self.assertEqual(items[1].url, "https://news.ycombinator.com/item?id=42")

    def test_hf(self):
        items = parse_source("hf", HF_SAMPLE)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].url, "https://huggingface.co/papers/2612.00001")
        self.assertEqual(items[0].points, 12)

    def test_unknown_kind(self):
        with self.assertRaises(ParseError):
            parse_source("unknown", b"{}")


if __name__ == "__main__":
    unittest.main()
