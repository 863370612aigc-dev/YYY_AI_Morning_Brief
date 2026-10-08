# AI 产业链盘前情报日报

每天北京时间 **06:00 前后**自动发送一封纯中文的 AI 产业链盘前情报邮件到客户邮箱（450623238@qq.com），覆盖客户重点关注的 12 大板块：
人形机器人、CPO/光模块、MLCC、PCB、AI芯片、服务器、存储、先进封装、光纤光缆、电子布/玻纤、液冷、算力/智算中心。

## 邮件结构（从上到下）

1. **今日核心结论**（头部深蓝卡片）——两三句话给出隔夜美股方向、A股AI链温度、资金面信号、今日重点跟踪方向，忙碌时只看这一段即可
2. **盘前导读（60秒速览）**——隔夜美股 / A股温度 / 资金动向 / 作战地图 / 政策风向 / 产业焦点 / 海外风向 / 风险提示，逐条速览
3. **板块作战地图**——12大板块 行情×资金×消息 三维交叉综合评级（强/偏强/中性/偏弱/弱），附关注池未来两周**事件前瞻**（财报预约披露 + 限售解禁提醒）
3. **01 隔夜美股科技股**——纳指、费半、标普500 + 21 只美股 AI 观察标的涨跌（红涨绿跌）
4. **02 韩国股市**——KOSPI / KOSDAQ 指数与涨跌家数、美元韩元，四张**涨跌幅前十榜**（两市各涨/跌前十，已剔除 ETF 与低流动性仙股），外加**韩国市场要闻**（韩文原稿自动译为中文，按盘面影响力排序并打主题标签）
5. **03 中国AI50风向标**——自维护的 50 只 A 股成分池：平均涨跌、情绪读数、涨跌家数、领涨领跌、13 个板块强弱
6. **04 A股龙头股温度计**——12 大板块龙头股上一交易日涨跌，按板块分组；附**技术信号雷达**（关注池50股的20日新高/新低、上穿/跌破20日线、连涨/连跌≥3日）
7. **05 大资金流向透视**——主力资金净流向及近5日持续性、两市成交额量能、融资余额（两融）、全市场板块资金主线 TOP、客户12板块资金地图（涨跌 × 今日主力 × 5日累计 × 量价资金信号）、关注池个股主力净流入/流出、龙虎榜上榜动向，附五维「资金面综合研判」
8. **06 国内政策与产业风向**——发改委、工信部、新华网时政中筛出的科技产业政策（如"十五五"规划相关文件）
9. **07 国内AI产业链要闻**——36氪、IT之家、钛媒体、快科技、cnBeta 等中文源的高相关新闻
10. **08 海外AI要闻**——OpenAI、NVIDIA、DeepMind、TechCrunch、The Verge 等，自动翻译为中文，保留原文链接
11. **09 龙头股新闻雷达**——按个股聚合当天直接相关的新闻
12. **10 今日催化剂图谱**——政策 / 风险 / 订单业绩 / 价格供需 / 技术产品 / 海外映射 六类催化归桶
13. **风险提示 + 信息来源索引 + 免责声明**

> 邮件体积受 Gmail **102KB 截断阈值**约束。渲染时会按 96KB 预算逐档收紧各小节条目数
> （`src/email_renderer.py` 的 `DISPLAY_TIERS`），保证任何数据丰俭组合下尾部小节都不会被截掉。

## 数据链路

- **新闻采集**：`config/sources.yaml`，中文源优先，逐源限量（`max_items`），全部源都会被完整遍历
- **相关性打分**：板块关键词 + 龙头股匹配（英文短代码按词边界匹配防误报）+ AI 通用关键词 + 政策加分 - 消费向内容扣分，低于 `MIN_RELEVANCE_SCORE`（默认 35）的被过滤
- **均衡选取**：政策 / 国内 / 海外三个池子按约 20% / 45% / 35% 配额选取，避免单一来源刷屏
- **中文化**：入选的英文资讯自动翻译（优先 LLM，其次 Edge 免费接口，再次 Google，全部失败时保留原文并在日志中告警）
- **美股行情**：Yahoo Finance 公开接口（`src/market_data.py`）
- **韩股行情**：Naver Finance 公开接口（`src/kr_market.py`）——指数快照（polling 接口）、涨跌家数（sise_index 页）、涨跌幅排行（sise_rise / sise_fall 页）；美元韩元走 Yahoo。榜单按「现价 × 成交量」估算成交额过滤低流动性标的，并剔除 ETF/ETN/杠杆反向/SPAC；开盘前接口未刷新时（全榜涨跌幅≈0）自动判定为脏数据不展示
- **韩股要闻**：韩联社、每日经济、朝鲜Biz、亚洲经济、电子新闻、KED Global 的公开 RSS（`src/kr_news.py`）。**不走主采集管线**——主管线打分是围绕中国AI产业链设计的，韩国宏观/个股新闻会被直接过滤掉，因此这里用独立的韩股口径打分（命中词数 × 主题权重）、按来源限流去重后再译成中文
- **A股行情**：腾讯行情公开接口（`src/cn_market_data.py`），驱动中国AI50 与龙头股温度计
- **大资金数据**：东方财富公开接口（`src/capital_flow.py`）——主力资金历史、行业/概念板块资金流、个股主力净流入、两融余额（datacenter）、龙虎榜；接口带多host重试与降级链（历史接口不可用时自动切换行业加总口径 + 新浪指数量能）
- **LLM 增强（可选）**：配置 `LLM_API_KEY` 后会用 LLM 优化核心结论，失败自动回退规则版

## 本地运行

需要 Python 3.11+。

```bash
pip install -r requirements.txt
cp .env.example .env   # 填好 SMTP 配置
python -m src.main --dry-run          # 只生成预览 data/preview_daily_email.html
python -m src.main --send-test        # 发送 SMTP 连通性测试邮件
python -m src.main                    # 真实发送当天日报
python -m src.main --force-refresh    # 忽略已发送去重记录，重新生成并发送
```

`--skip-llm` 可跳过 LLM（未配置 key 时本来就会自动跳过）。

## 必填环境变量

```env
RECIPIENT_EMAIL=450623238@qq.com
SMTP_HOST=smtp.qq.com
SMTP_PORT=465
SMTP_USER=发件邮箱
SMTP_PASSWORD=邮箱SMTP授权码（不是登录密码）
SMTP_USE_SSL=true
```

可选 LLM 增强：

```env
LLM_API_BASE=https://api.openai.com/v1
LLM_API_KEY=你的Key
LLM_MODEL=gpt-4.1-mini
```

## GitHub Actions 定时发送

`.github/workflows/daily-ai-news.yml`：

- **五个班次**：UTC `20:44 / 21:17 / 22:03 / 23:38 / 02:26`（北京 04:44 / 05:17 / 06:03 / 07:38 / 10:26）。GitHub 实测排队延迟 50~80 分钟，主班次实际落在北京时间 05:40~06:05
- 当天已成功发送时，后续班次由 `monitor.sent_on` 幂等守卫直接跳过（空跑约 15 秒），**不会重复发送**
- 支持手动 `Run workflow`，`force_refresh=true` 可忽略去重记录重发当天邮件
- 需要在仓库 `Settings -> Secrets and variables -> Actions` 配置：`SMTP_HOST`、`SMTP_PORT`、`SMTP_USER`、`SMTP_PASSWORD`、`RECIPIENT_EMAIL`，以及可选的 `SENDER_EMAIL`、`GMAIL_APP_PASSWORD`、`LLM_API_BASE`、`LLM_API_KEY`、`LLM_MODEL`
- 运行后自动把 `data/seen_items.json`、`data/run_logs.json` 提交回仓库用于跨天去重；push 被拒时会 rebase 重试最多 5 次（丢掉这次提交就等于丢掉"今天已发送"的记录，下一班次会重复发送）

## 防漏发设计

> **背景**：2026-08-07 客户上午没收到邮件。原因不是代码报错，而是 GitHub 把当天两个 schedule 事件
> **延迟了 3~4 小时**才派发：`20:45 UTC` 那班直到 `00:58 UTC`（北京 08:58）才启动，邮件 09:01 才送达。
> 排查时（北京 08:53）`gh run list` 里一条 run 记录都没有，看起来就像被丢弃。
> GitHub 的 `schedule` 本就是"尽力而为"，高峰期延迟数小时甚至整场丢弃都是已知行为。
>
> **判断方法**：`gh run list` 看有没有 run 记录——**有 run 但失败** = 代码或数据源问题；
> **根本没有 run** = 调度器还没派发（可能只是晚，也可能永远不来），重试逻辑不会被触发。

四层防护，覆盖不同的失败情况：

| 层 | 机制 | 挡住什么 |
|---|---|---|
| 1 | 五个班次，刻意避开 `:00/:15/:30/:45` 等拥挤分钟 | 单个 schedule 事件被丢弃 |
| 2 | 运行失败时 `--alert` 发告警邮件 | 代码/数据源/SMTP 异常 |
| 3 | `delivery-health-check.yml` 每天北京 12:09 独立巡检 | 当天没有成功发信记录，或发信流程完成时间超过 07:30。告警会区分未发出和已发出但迟到；日志时间不是收件箱到达回执 |
| 4 | `scripts/backup_trigger.ps1` 本机计划任务，每天 07:10 | 使用手动触发减少 schedule 派发延迟；仍依赖网络和 Actions 执行资源，不保证具体收件时间 |

第 4 层需要本机装好 [GitHub CLI](https://cli.github.com/) 并具备仓库访问权限。脚本优先使用有效的 `gh` 登录；登录失效时，可临时复用 Git Credential Manager 中同账户的现有凭据，不写入明文令牌。然后：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\backup_trigger.ps1 -Register
powershell -ExecutionPolicy Bypass -File scripts\backup_trigger.ps1 -CheckOnly
```

脚本会先查远端 `run_logs.json`，当天已发就不触发；读取失败会停止。未发时会检查是否已有排队或执行中的发信任务，避免重复触发。`-CheckOnly` 只读检查，不发起任务。
发信工作流也通过互斥配置串行运行，且不会取消已经开始的发信任务。
本机需要在 07:10 开机、用户已登录且网络可用；错过时间会在条件恢复后补跑。

排查投递状态：

```bash
python -m src.main --health-check   # 检查今天是否已送达；未送达则发告警邮件并以非零码退出
```

## 配置文件

- `config/sources.yaml`——数据源（中文政策源 / 中文科技媒体 / 财经媒体 / 海外AI源）
- `config/sector_watchlist.yaml`——12 大板块关键词与投资逻辑
- `config/stock_watchlist.yaml`——龙头股关注池（中文名 + 匹配别名）
- `config/china_ai_50.yaml`——中国AI50 成分池（50 只，代码已对行情接口逐一校验）
- `config/us_tech_watchlist.yaml`——美股观察池（指数含中文简称）
- `config/policy_keywords.yaml`——政策关键词与优先来源
- `config/keywords.yaml`——AI 通用关键词（用于泛 AI 新闻兜底打分）
- `config/kr_watchlist.yaml`——韩股模块：指数、成交额/股价过滤阈值、ETF 剔除规则、韩媒 RSS 源与主题关键词、**韩文公司名→中文对照表**（未收录的公司保留韩文原名+代码，不做机器翻译——小盘股公司名机翻极易出错）

## 合规说明

系统只采集公开网页、RSS 与官方页面中的标题、时间、摘要和来源链接，不绕过登录、验证码、付费墙或反爬机制，不复制全文。邮件底部固定包含免责声明，全部内容仅为公开信息整理，不构成投资建议。
