"""信息源、分类规则与运行参数配置。

所有可调参数集中在这里，改源/改权重/改阈值不需要动业务代码。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Tuple

# ---------------------------------------------------------------------------
# 信息源定义
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Source:
    name: str
    url: str
    kind: str = "rss"  # rss | hn | hf
    weight: float = 5.0  # 权威度权重，参与排序
    lang: str = "en"  # en | zh
    ai_filter: bool = False  # 综合类源需要用 AI 关键词过滤
    default_category: str = "行业动态"  # 关键词规则未命中时的兜底分类
    optional: bool = False  # 可选源失败不计入健康度硬指标
    max_items: int = 40
    timeout: int = 25


SOURCES: Tuple[Source, ...] = (
    # ---- 官方发布 ----
    Source("OpenAI News", "https://openai.com/news/rss.xml", weight=10, lang="en",
           default_category="大模型 / 模型发布"),
    Source("Google AI Blog", "https://blog.google/technology/ai/rss/", weight=9, lang="en",
           default_category="大模型 / 模型发布"),
    Source("Google DeepMind", "https://deepmind.google/blog/rss.xml", weight=9, lang="en",
           default_category="大模型 / 模型发布"),
    Source("Anthropic News", "https://news.google.com/rss/search?q=site:anthropic.com+AI&hl=en-US&gl=US&ceid=US:en",
           weight=9, lang="en", default_category="大模型 / 模型发布", optional=True),
    Source("Meta AI Blog", "https://news.google.com/rss/search?q=site:ai.meta.com+OR+Meta+AI+model&hl=en-US&gl=US&ceid=US:en",
           weight=8, lang="en", default_category="大模型 / 模型发布", optional=True),

    # ---- 论文 / 研究 ----
    Source("arXiv cs.AI", "https://export.arxiv.org/api/query?search_query=cat:cs.AI&sortBy=submittedDate"
           "&sortOrder=descending&max_results=30", weight=7, lang="en",
           default_category="论文研究", max_items=30),
    Source("arXiv cs.LG", "https://export.arxiv.org/api/query?search_query=cat:cs.LG&sortBy=submittedDate"
           "&sortOrder=descending&max_results=30", weight=7, lang="en",
           default_category="论文研究", max_items=30),
    Source("Hugging Face Daily Papers", "https://huggingface.co/api/daily_papers", kind="hf",
           weight=7, lang="en", default_category="论文研究", optional=True, max_items=30),

    # ---- 英文媒体 ----
    Source("MIT Technology Review AI", "https://www.technologyreview.com/topic/artificial-intelligence/feed",
           weight=8, lang="en"),
    Source("The Verge AI", "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml",
           weight=7, lang="en"),
    Source("TechCrunch AI", "https://techcrunch.com/category/artificial-intelligence/feed/",
           weight=7, lang="en", optional=True),
    Source("Hacker News AI", "https://hn.algolia.com/api/v1/search_by_date?query=AI+OR+LLM&tags=story"
           "&numericFilters=points%3E20&hitsPerPage=30", kind="hn", weight=6, lang="en", max_items=30),

    # ---- 中文媒体 ----
    Source("量子位", "https://www.qbitai.com/feed", weight=7, lang="zh"),
    Source("IT之家", "https://www.ithome.com/rss/", weight=5, lang="zh", ai_filter=True, max_items=60),
    Source("Solidot", "https://www.solidot.org/index.rss", weight=6, lang="zh", ai_filter=True),
    Source("OSCHINA", "https://www.oschina.net/news/rss", weight=5, lang="zh", ai_filter=True, max_items=60),
    Source("InfoQ 中文", "https://www.infoq.cn/feed", weight=5, lang="zh", ai_filter=True),
    Source("Google News 中文", "https://news.google.com/rss/search?q=%E4%BA%BA%E5%B7%A5%E6%99%BA%E8%83%BD+OR+AI+"
           "%E5%A4%A7%E6%A8%A1%E5%9E%8B&hl=zh-CN&gl=CN&ceid=CN:zh-Hans",
           weight=6, lang="zh", optional=True),
)

# ---------------------------------------------------------------------------
# AI 相关性过滤（仅用于 ai_filter=True 的综合类源）
# ---------------------------------------------------------------------------

# 强关键词：出现即基本可判定与 AI 直接相关
AI_STRONG_KEYWORDS: Tuple[str, ...] = (
    "人工智能", "大模型", "大语言模型", "生成式", "生成式 AI", "多模态", "智能体", "具身智能",
    "机器学习", "深度学习", "神经网络", "扩散模型", "Transformer", "算力", "推理模型", "开源模型",
    "端侧模型", "微调", "提示词", "智能驾驶",
    "artificial intelligence", "ai", "llm", "large language model", "gpt", "chatgpt", "openai",
    "anthropic", "claude", "gemini", "deepmind", "llama", "qwen", "deepseek", "mistral", "grok",
    "copilot", "midjourney", "stable diffusion", "hugging face", "machine learning",
    "neural network", "transformer", "diffusion", "multimodal", "fine-tun", "inference",
    "open-weight", "open weights", "rag", "agentic",
)

# 弱关键词：单独出现在标题里不足以判定，需要摘要同时命中强关键词
AI_WEAK_KEYWORDS: Tuple[str, ...] = (
    "英伟达", "nvidia", "gpu", "芯片", "机器人", "自动驾驶", "量子计算", "数据中心",
    "robot", "autonomous", "chip", "semiconductor", "cloud", "数据中心", "搜索", "浏览器",
)

# 营销/榜单类软文黑名单（对应原任务「过滤纯营销软文」）
MARKETING_KEYWORDS: Tuple[str, ...] = (
    "榜单", "揭晓", "评选", "颁奖", "大会", "峰会", "论坛", "年会", "盘点", "盛典", "获奖",
    "品牌之夜", "增长大会", "报名", "招募", "限时", "优惠", "推广", "赞助", "合作方",
    "award", "awards", "summit", "conference", "webinar", "sponsored", "giveaway",
)

# ---------------------------------------------------------------------------
# 分类规则（按优先级顺序匹配，先命中者胜）
# ---------------------------------------------------------------------------

CATEGORY_ORDER: Tuple[str, ...] = (
    "论文研究",
    "开源项目",
    "政策与监管",
    "融资与商业",
    "大模型 / 模型发布",
    "产品与应用",
    "行业动态",
)

CATEGORY_RULES = {
    "论文研究": (
        "arxiv", "paper", "preprint", "论文", "预印本", "学术", "综述", "评测基准", "基准测试",
        "benchmark", "dataset", "数据集", "sota", "state-of-the-art", "研究论文", "实验结果",
        "ablation", "消融",
    ),
    "开源项目": (
        "开源", "开放权重", "权重开放", "open source", "open-source", "open weight", "open-weight",
        "apache 2.0", "mit license", "github", "hugging face", "release weights", "开放代码",
    ),
    "政策与监管": (
        "监管", "政策", "合规", "法案", "条例", "备案", "审查", "安全治理", "伦理", "版权", "诉讼",
        "出口管制", "反垄断", "立法", "签署", "新法", "网信办", "专项行动",
        "regulation", "regulatory", "policy", "ai act", "lawsuit", "copyright", "compliance",
        "export control", "safety framework", "governance", "antitrust", "legislation", "ban",
    ),
    "融资与商业": (
        "融资", "估值", "收购", "投资", "上市", "ipo", "营收", "财报", "裁员", "签约", "订单",
        "出货", "市场份额", "销售额", "合作", "营收损失",
        "funding", "raises", "raised", "valuation", "acquire", "acquisition", "revenue",
        "earnings", "layoff", "partnership", "deal", "billion", "million", "invest",
        "market cap", "shipments",
    ),
    "大模型 / 模型发布": (
        "发布模型", "推出模型", "新模型", "模型发布", "大模型", "基座模型", "语言模型", "多模态模型",
        "推理模型", "开源模型", "新模型", "gpt", "claude", "gemini", "llama", "qwen", "deepseek",
        "mistral", "grok", "model release", "new model", "foundation model", "flagship model",
        "checkpoint", "context window",
    ),
    "产品与应用": (
        "上线", "推出", "发布", "应用", "助手", "插件", "功能", "机器人", "智能体", "搜索",
        "自动驾驶", "手机", "浏览器", "接口", "api",
        "launch", "launches", "rolled out", "app", "assistant", "feature", "agent", "copilot",
        "chatbot", "plugin", "beta", "available", "update",
    ),
}

# 排序热度加权词（命中则加分）
HOT_KEYWORDS: Tuple[str, ...] = (
    "发布", "推出", "上线", "开源", "融资", "收购", "监管", "突破", "首次", "正式",
    "launch", "release", "announce", "open-source", "funding", "acquire", "breakthrough", "first",
)

# 标题党/情绪化表达：命中则降权（不删除，只是不进要点、不占前排）
CLICKBAIT_KEYWORDS: Tuple[str, ...] = (
    "doge", "笑拉", "吃瓜", "瓜", "震惊", "炸裂", "杀疯", "太狠", "绝了", "离谱", "爆了",
    "杀回", "翻车", "打脸", "炸锅", "连发", "掀桌", "王座", "双超", "王炸", "封神", "爆款",
)

# 今日要点准入：只有这些分类，或来自高权重官方源（weight >= 9），且标题需命中 AI 强关键词
HIGHLIGHT_CATEGORIES: Tuple[str, ...] = (
    "大模型 / 模型发布", "政策与监管", "融资与商业", "开源项目", "论文研究",
)
HIGHLIGHT_MIN_WEIGHT: float = 9.0

# ---------------------------------------------------------------------------
# 运行参数默认值
# ---------------------------------------------------------------------------


@dataclass
class Settings:
    window_hours: int = 24  # 主时间窗口：近 24 小时
    fallback_hours: int = 72  # 候选不足时回补到近 72 小时（需在简报中注明）
    min_items_for_no_fallback: int = 12  # 低于该数量触发回补
    min_healthy_ratio: float = 0.5  # 必需源成功率低于该比例则判定运行失败
    same_day_threshold: float = 0.80  # 当日去重相似度阈值
    cross_day_threshold: float = 0.72  # 跨日去重相似度阈值
    cross_day_hard_threshold: float = 0.92  # 极高相似度（仅用于日志标注）
    max_per_category: int = 10
    max_per_source: int = 6  # 单一来源最多入选条数，避免单源刷屏
    max_total: int = 45
    highlights: int = 5
    highlights_max_per_source: int = 2  # 今日要点中同一来源最多条数
    state_retention_days: int = 14
    http_retries: int = 3
    http_backoff: float = 1.6
    max_workers: int = 6
    tz_name: str = "Asia/Shanghai"


SETTINGS = Settings()

# 简报中分类小节的展示顺序
SECTION_ORDER: Tuple[str, ...] = CATEGORY_ORDER
