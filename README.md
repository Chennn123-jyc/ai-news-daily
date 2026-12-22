# AI 资讯日报（脚本版）

把原本「每天由模型联网搜索 + 抓取 + 写摘要」的定时任务，改造成**可独立、可重复、零模型调用**的脚本，
并由 GitHub Actions 在云端定时执行。任务完全在云上跑，本地不需要开机、不需要常驻任何进程。

## 1. 它做什么

```
18 个信息源并发抓取（RSS/Atom/JSON）
  → 时间窗口过滤（近 24 小时，不足时回补到 72 小时并注明）
  → AI 相关性过滤（综合类源）+ 营销软文过滤
  → 当日去重（URL 规范化 + 标题相似度）
  → 本周跨日去重（对比 state/seen.json 与 output/*.md 历史，数字/版本号变化判为「新进展」保留）
  → 规则分类（大模型/产品/融资/政策/论文/开源）
  → 排序（来源权重 × 热度 × 时效）并按类别、来源双重限量
  → 生成 Markdown 简报（原子写入 output/YYYY-MM-DD.md）
  → 更新跨日去重指纹库 state/seen.json
```

**不调用任何模型、不需要任何 API Key**，因此没有额度消耗，行为完全确定可复现。

## 2. 运行环境依赖

| 项目 | 要求 |
| --- | --- |
| Python | ≥ 3.9（GitHub Actions `ubuntu-latest` 自带 3.12） |
| 第三方包 | **无**。只用标准库，无需 `pip install` |
| 网络 | 出站 HTTP/HTTPS |
| 时区 | Linux 自带 tzdata；缺失时自动降级为固定 UTC+8 |

## 3. 部署到 GitHub Actions（推荐，5 分钟）

```bash
# 1) 在 GitHub 新建一个仓库（公开或私有均可），本地进入本目录
cd ai-news-daily
git init && git add -A && git commit -m "feat: AI 资讯日报脚本版"

# 2) 关联并推送
git remote add origin git@github.com:<你的用户名>/<仓库名>.git
git branch -M main
git push -u origin main
```

推送后：

1. 打开仓库 **Actions** 标签页，确认 `AI 资讯日报` 工作流已识别（首次可能需要点 "I understand my workflows, go ahead and enable them"）。
2. 点 **Run workflow** 手动跑一次验证（可勾选 `dry_run` 只预览）。
3. 之后每天 **08:00（北京时间）** 自动执行，产物自动提交回仓库：
   - `output/YYYY-MM-DD.md` —— 每日简报
   - `state/seen.json` —— 跨日去重指纹库（**必须提交**，否则跨日去重失效）

> 仓库设置 → Actions → General → Workflow permissions 需为 **Read and write permissions**（默认可能只有 Read），
> 否则提交步骤会失败。工作流里已声明 `permissions: contents: write`。

**关于定时精度**：GitHub Actions 的 `schedule` 用 UTC（`cron: "0 0 * * *"` = 北京时间 08:00），
高峰期可能延迟数分钟到数十分钟，属平台正常行为。

## 4. 备选：部署到自己的云服务器

`deploy/` 下提供了 systemd timer 方案（比 crontab 更好：支持失败重试、Persistent 补跑）：

```bash
sudo cp -r ai-news-daily /opt/
sudo cp deploy/ai-news-daily.service deploy/ai-news-daily.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now ai-news-daily.timer
systemctl list-timers ai-news-daily.timer      # 查看下次执行时间
journalctl -u ai-news-daily.service -n 100     # 查看运行日志
```

若用 crontab：

```cron
0 8 * * * cd /opt/ai-news-daily && /usr/bin/python3 run_daily.py >> /opt/ai-news-daily/logs/cron.log 2>&1
```

## 5. 日志记录

| 位置 | 内容 |
| --- | --- |
| `logs/ai-news.log` | 全量 DEBUG 日志，5MB × 3 轮转（含每个源的成功/失败、耗时、重试次数） |
| `logs/run-summary.json` | 本次运行的结构化摘要：各源状态、候选数、去重数、入选数、耗时 |
| Actions 控制台 | INFO 级实时日志 |
| Actions Artifacts | 每次运行的日志与摘要，保留 14 天，失败时可直接下载排查 |

## 6. 异常处理设计

| 场景 | 处理方式 |
| --- | --- |
| 单个源超时 / 5xx / 429 | 指数退避重试 3 次（带随机抖动）；仍失败则记 ERROR 并继续，不影响其他源 |
| 单个源 4xx（不可恢复） | 立即失败，不浪费重试 |
| 响应异常巨大 | 16MB 上限，超出即判失败 |
| 编码异常 | UTF-8 → GB18030 → latin-1 逐级兜底 |
| 单条条目解析失败 | 跳过该条并记 WARNING，不影响整个源 |
| 必需源成功率 < 50% | 判定运行失败（退出码 2），**不生成残缺简报**，由 Actions 自动重试 3 次 |
| 时间窗口内无候选 | 退出码 2，同样不生成空简报 |
| 当日简报已存在 | 安全跳过（退出码 0），需 `--force` 才覆盖，保护历史 |
| 写文件中断 | 先写 `.tmp` 再原子替换，不会产生半截简报 |
| 指纹库损坏 | 记 WARNING 后重建，不阻塞主流程 |
| 未预期异常 | 记录完整堆栈，退出码 1，Actions 标红 |
| 推送冲突 | 自动 `git pull --rebase` 重试最多 5 次 |
| 并发触发 | `concurrency` 组保证同一时刻只有一个实例 |

**退出码**：`0` 成功或安全跳过｜`1` 未预期异常｜`2` 流程级失败（健康度不足/候选为空）｜`3` 参数错误

## 7. 常用命令

```bash
python3 run_daily.py                  # 生成今日简报
python3 run_daily.py --dry-run        # 只预览，产物写到 logs/preview-YYYY-MM-DD.md
python3 run_daily.py --force          # 覆盖已存在的当日简报
python3 run_daily.py --date 2026-12-20 --force   # 补跑指定日期
python3 run_daily.py --list-sources   # 查看信息源配置
python3 run_daily.py --window-hours 48             # 放宽时间窗口
python3 -m unittest discover -s tests # 跑单元测试（不触网，37 项）
```

## 8. 调优入口

全部集中在 `src/ai_news/config.py`：

- `SOURCES`：增删信息源、改权重、标记 `optional`（失败不影响健康度）
- `AI_STRONG_KEYWORDS` / `AI_WEAK_KEYWORDS`：AI 相关性判定
- `MARKETING_KEYWORDS` / `CLICKBAIT_KEYWORDS`：软文过滤与标题党降权
- `CATEGORY_RULES`：分类规则（按 `CATEGORY_ORDER` 优先级匹配，标题优先、摘要兜底）
- `Settings`：时间窗口、去重阈值、每类/每源上限、必需源健康度阈值等

## 9. 目录结构

```
ai-news-daily/
├── run_daily.py                  # 入口
├── requirements.txt              # 说明：零第三方依赖
├── .github/workflows/daily-news.yml   # 定时任务（GitHub Actions）
├── deploy/                       # 自建服务器用 systemd service + timer
├── src/ai_news/
│   ├── config.py     # 信息源与全部可调参数
│   ├── net.py        # HTTP 抓取：超时/重试/限长/解压
│   ├── parsers.py    # RSS/Atom/JSON 解析 + 时间归一
│   ├── textutil.py   # 清洗、token、相似度、URL 规范化
│   ├── dedup.py      # 当日 + 跨日去重
│   ├── classify.py   # 相关性/软文过滤、分类、排序、限量
│   ├── state.py      # 指纹库读写 + 历史简报回读
│   ├── render.py     # Markdown 渲染
│   ├── pipeline.py   # 主流程编排
│   ├── logsetup.py   # 日志配置
│   ├── timeutil.py   # 时区处理
│   └── cli.py        # 命令行与退出码
├── tests/                        # 37 项单元测试
├── output/                       # 每日简报（自动提交）
└── state/seen.json               # 跨日去重指纹库（自动提交）
```

## 10. 已知取舍

- **摘要是原文摘录，不做翻译**：纯脚本方案没有模型，英文源摘要保持英文；如需中文摘要需自行接入翻译/LLM。
- **「新进展」判断是规则而非语义**：仅当标题相似且出现新的数字/版本号时才保留，复杂语义变化可能漏判。
- **综合类中文源**（IT之家/OSCHINA/InfoQ）依赖关键词过滤，个别边缘内容可能被误收或漏收。
