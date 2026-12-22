"""分类、排序、渲染与历史回读测试。"""

from __future__ import annotations

import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

import support  # noqa: F401

from ai_news.classify import (
    apply_categories,
    is_ai_related,
    is_marketing,
    limit_selection,
    pick_highlights,
    rank,
)
from ai_news.models import Article, SourceResult
from ai_news.render import render_report
from ai_news.state import build_history, parse_markdown_history, save_state, week_dates
from ai_news.textutil import canonical_url, extract_numbers, title_tokens
from ai_news.timeutil import fmt_dt, get_tz

TZ = get_tz("Asia/Shanghai")
NOW = datetime(2026, 12, 22, 0, 0, tzinfo=timezone.utc)  # 北京时间 08:00


def make_article(title, url, source="S", weight=5.0, hours_ago=1, summary="", lang="en",
                 category="行业动态", points=0):
    return Article(
        title=title,
        url=url,
        canonical_url=canonical_url(url),
        source=source,
        source_weight=weight,
        lang=lang,
        published_at=NOW.replace(hour=max(0, 24 - hours_ago - 1)) if hours_ago < 24 else NOW,
        summary=summary,
        tokens=title_tokens(title),
        numbers=extract_numbers(title),
        category=category,
        points=points,
    )


class TestClassify(unittest.TestCase):
    def test_categories(self):
        cases = {
            "arXiv 新论文：稀疏注意力综述": "论文研究",
            "某团队开源 70B 模型权重，Apache 2.0 协议": "开源项目",
            "欧盟通过 AI 法案监管细则": "政策与监管",
            "某 AI 公司完成 10 亿美元融资": "融资与商业",
            "OpenAI 发布 GPT-5.2 新模型": "大模型 / 模型发布",
            "某公司上线 AI 助手新功能": "产品与应用",
        }
        for title, expected in cases.items():
            art = make_article(title, f"https://x.com/{abs(hash(title))}", lang="zh")
            apply_categories([art])
            self.assertEqual(art.category, expected, msg=f"{title} -> {art.category}")

    def test_default_category_kept(self):
        art = make_article("完全无法归类的一句话", "https://x.com/1", category="论文研究")
        apply_categories([art])
        self.assertEqual(art.category, "论文研究")

    def test_ai_filter(self):
        self.assertTrue(is_ai_related("英伟达发布新一代 AI 芯片", ""))
        self.assertTrue(is_ai_related("Some news", "about large language model and openai"))
        self.assertTrue(is_ai_related("英伟达发布新一代芯片", "面向大模型训练与推理"))
        self.assertFalse(is_ai_related("某地天气预报", "降温降雨"))
        # 弱关键词单独出现不算相关
        self.assertFalse(is_ai_related("IDC：全球手持智能相机出货增长", "同比增长 55%"))
        self.assertFalse(is_ai_related("某连锁超市遭黑客攻击", "本季度营收损失 11 亿澳元"))

    def test_marketing_filter(self):
        self.assertTrue(is_marketing("2026「节点鲲鹏榜」正式揭晓：十大榜单见证增长"))
        self.assertFalse(is_marketing("OpenAI 发布 GPT-5.2 新模型"))

    def test_rank_and_limit(self):
        arts = [
            make_article("低权重旧闻", "https://x.com/1", weight=3, hours_ago=20),
            make_article("高权重新闻", "https://x.com/2", weight=10, hours_ago=1, points=100),
        ]
        ranked = rank(arts, NOW, 24)
        self.assertEqual(ranked[0].title, "高权重新闻")
        self.assertGreater(ranked[0].score, ranked[1].score)

        many = [make_article(f"论文 {i}", f"https://x.com/p{i}", source="arXiv", category="论文研究")
                for i in range(5)]
        limited = limit_selection(many, max_per_category=2, max_per_source=6, max_total=10)
        self.assertEqual(len(limited), 2)  # 受类别上限约束

        same_src = [make_article(f"条目 {i}", f"https://x.com/s{i}", source="IT之家")
                    for i in range(5)]
        limited = limit_selection(same_src, max_per_category=10, max_per_source=2, max_total=10)
        self.assertEqual(len(limited), 2)  # 受单源上限约束

    def test_pick_highlights_limits_source(self):
        arts = [
            make_article(f"IT之家条目 {i}", f"https://x.com/i{i}", source="IT之家", weight=9,
                         summary="有摘要")
            for i in range(5)
        ] + [make_article("量子位条目", "https://x.com/q1", source="量子位", weight=8, summary="有摘要")]
        picked = pick_highlights(arts, count=3, max_per_source=2)
        self.assertEqual(len(picked), 3)
        it_count = sum(1 for a in picked if a.source == "IT之家")
        self.assertLessEqual(it_count, 2)


class TestRenderAndState(unittest.TestCase):
    def _render(self, articles, tmpdir):
        return render_report(
            articles=articles,
            highlights=articles[:2],
            today=NOW.date(),
            tz=TZ,
            fmt_dt=fmt_dt,
            window_hours=24,
            used_fallback=True,
            fallback_hours=72,
            source_results=[
                SourceResult("OpenAI News", "https://openai.com", True, 3, 0.5, 3),
                SourceResult("TechCrunch AI", "https://tc.com", False, 0, 1.2, 3, "HTTP 403"),
            ],
            removed_same_day=2,
            removed_cross_day=3,
            progress_count=1,
            candidate_count=20,
            generated_at=NOW,
        )

    def test_render_structure(self):
        arts = [
            make_article("OpenAI 发布 GPT-5.2 新模型", "https://x.com/1", source="OpenAI News",
                         weight=10, lang="zh", summary="摘要内容", category="大模型 / 模型发布"),
            make_article("arXiv 论文：新的对齐方法", "https://x.com/2", source="arXiv cs.AI",
                         lang="zh", category="论文研究"),
        ]
        arts[1].is_progress = True
        arts[1].progress_note = "本周 2026-12-21 已报道过相关事件"
        md = self._render(arts, None)

        self.assertIn("# AI 资讯日报 2026-12-22", md)
        self.assertIn("## 今日要点", md)
        self.assertIn("## 大模型 / 模型发布", md)
        self.assertIn("## 论文研究", md)
        self.assertIn("## 趋势观察", md)
        self.assertIn("## 采集与去重说明", md)
        self.assertIn("[原文链接](https://x.com/1)", md)
        self.assertIn("新进展", md)
        self.assertIn("TechCrunch AI（HTTP 403）", md)
        self.assertIn("已回补至近 72 小时", md)

    def test_markdown_roundtrip(self):
        arts = [
            make_article("OpenAI 发布 GPT-5.2 新模型", "https://x.com/1?utm_source=rss",
                         source="OpenAI News", weight=10, lang="zh", summary="摘要", category="大模型 / 模型发布"),
        ]
        md = self._render(arts, None)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "2026-12-22.md"
            path.write_text(md, encoding="utf-8")
            items = parse_markdown_history(path)
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0].title, "OpenAI 发布 GPT-5.2 新模型")
            self.assertEqual(items[0].canonical_url, "https://x.com/1")
            self.assertEqual(items[0].date, "2026-12-22")

    def test_state_roundtrip_and_week_filter(self):
        arts = [make_article("标题一", "https://x.com/1", lang="zh")]
        yesterday = NOW.date().replace(day=NOW.day - 1)
        with TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state" / "seen.json"
            save_state(state_path, arts, yesterday, 14)
            self.assertTrue(state_path.exists())

            output_dir = Path(tmp) / "output"
            output_dir.mkdir()
            (output_dir / "2026-12-21.md").write_text(
                "# AI 资讯日报 2026-12-21\n\n## 论文研究\n\n### 历史条目标题\n\n"
                "- 来源：arXiv ｜ 2026-12-21 09:00 ｜ [原文链接](https://x.com/hist)\n",
                encoding="utf-8",
            )
            history = build_history(state_path, output_dir, NOW.date())
            titles = {h.title for h in history}
            self.assertIn("标题一", titles)
            self.assertIn("历史条目标题", titles)

    def test_week_dates(self):
        dates = week_dates(datetime(2026, 12, 22).date())  # 周二
        self.assertEqual([d.isoformat() for d in dates], ["2026-12-21"])
        dates = week_dates(datetime(2026, 12, 28).date())  # 周一
        self.assertEqual(dates, [])


if __name__ == "__main__":
    unittest.main()
