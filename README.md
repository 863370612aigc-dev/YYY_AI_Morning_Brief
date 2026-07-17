# AI 产业链盘前情报日报

每天北京时间 **06:00 前后**自动发送一封纯中文的 AI 产业链盘前情报邮件到客户邮箱（450623238@qq.com），覆盖客户重点关注的 12 大板块：
人形机器人、CPO/光模块、MLCC、PCB、AI芯片、服务器、存储、先进封装、光纤光缆、电子布/玻纤、液冷、算力/智算中心。

## 邮件结构（从上到下）

1. **今日核心结论**（头部深蓝卡片）——两三句话给出隔夜美股方向、A股AI链温度、资金面信号、今日重点跟踪方向，忙碌时只看这一段即可
2. **盘前导读（60秒速览）**——隔夜美股 / A股温度 / 资金动向 / 作战地图 / 政策风向 / 产业焦点 / 海外风向 / 风险提示，逐条速览
3. **板块作战地图**——12大板块 行情×资金×消息 三维交叉综合评级（强/偏强/中性/偏弱/弱），附关注池未来两周**事件前瞻**（财报预约披露 + 限售解禁提醒）
3. **01 隔夜美股科技股**——纳指、费半、标普500 + 21 只美股 AI 观察标的涨跌（红涨绿跌）
4. **02 中国AI50风向标**——自维护的 50 只 A 股成分池：平均涨跌、情绪读数、涨跌家数、领涨领跌、13 个板块强弱
5. **03 A股龙头股温度计**——12 大板块龙头股上一交易日涨跌，按板块分组；附**技术信号雷达**（关注池50股的20日新高/新低、上穿/跌破20日线、连涨/连跌≥3日）
6. **04 大资金流向透视**——主力资金净流向及近5日持续性、两市成交额量能、融资余额（两融）、全市场板块资金主线 TOP、客户12板块资金地图（涨跌 × 今日主力 × 5日累计 × 量价资金信号）、关注池个股主力净流入/流出、龙虎榜上榜动向，附五维「资金面综合研判」
7. **05 国内政策与产业风向**——发改委、工信部、新华网时政中筛出的科技产业政策（如"十五五"规划相关文件）
8. **06 国内AI产业链要闻**——36氪、IT之家、钛媒体、快科技、cnBeta 等中文源的高相关新闻
9. **07 海外AI要闻**——OpenAI、NVIDIA、DeepMind、TechCrunch、The Verge 等，自动翻译为中文，保留原文链接
10. **08 龙头股新闻雷达**——按个股聚合当天直接相关的新闻
11. **09 今日催化剂图谱**——政策 / 风险 / 订单业绩 / 价格供需 / 技术产品 / 海外映射 六类催化归桶
12. **风险提示 + 信息来源索引 + 免责声明**

## 数据链路

- **新闻采集**：`config/sources.yaml`，中文源优先，逐源限量（`max_items`），全部源都会被完整遍历
- **相关性打分**：板块关键词 + 龙头股匹配（英文短代码按词边界匹配防误报）+ AI 通用关键词 + 政策加分 - 消费向内容扣分，低于 `MIN_RELEVANCE_SCORE`（默认 35）的被过滤
- **均衡选取**：政策 / 国内 / 海外三个池子按约 20% / 45% / 35% 配额选取，避免单一来源刷屏
- **中文化**：入选的英文资讯自动翻译（优先 LLM，其次 Edge 免费接口，再次 Google，全部失败时保留原文并在日志中告警）
- **美股行情**：Yahoo Finance 公开接口（`src/market_data.py`）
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

- 双班次定时：主班次 **UTC 20:45**（GitHub 实测排队延迟 50~80 分钟，实际约北京时间 05:35~06:10 运行）；备份班次 **UTC 22:30**，仅在主班次失败当天自动补发（代码内有"当天已发送则跳过"幂等守卫，不会重复发送）
- 支持手动 `Run workflow`，`force_refresh=true` 可忽略去重记录重发当天邮件
- 需要在仓库 `Settings -> Secrets and variables -> Actions` 配置：`SMTP_HOST`、`SMTP_PORT`、`SMTP_USER`、`SMTP_PASSWORD`、`RECIPIENT_EMAIL`，以及可选的 `LLM_API_BASE`、`LLM_API_KEY`、`LLM_MODEL`
- 运行后自动把 `data/seen_items.json`、`data/run_logs.json` 提交回仓库用于跨天去重

## 配置文件

- `config/sources.yaml`——数据源（中文政策源 / 中文科技媒体 / 财经媒体 / 海外AI源）
- `config/sector_watchlist.yaml`——12 大板块关键词与投资逻辑
- `config/stock_watchlist.yaml`——龙头股关注池（中文名 + 匹配别名）
- `config/china_ai_50.yaml`——中国AI50 成分池（50 只，代码已对行情接口逐一校验）
- `config/us_tech_watchlist.yaml`——美股观察池（指数含中文简称）
- `config/policy_keywords.yaml`——政策关键词与优先来源
- `config/keywords.yaml`——AI 通用关键词（用于泛 AI 新闻兜底打分）

## 合规说明

系统只采集公开网页、RSS 与官方页面中的标题、时间、摘要和来源链接，不绕过登录、验证码、付费墙或反爬机制，不复制全文。邮件底部固定包含免责声明，全部内容仅为公开信息整理，不构成投资建议。
