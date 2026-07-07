# AI 新闻与政策资讯每日邮件 MVP

这是一个最小可用版每日邮件系统：每天北京时间 06:00 通过 GitHub Actions 运行，采集合规公开来源中的 AI 相关标题和摘要，生成中文 HTML 邮件，并通过 SMTP 发送到配置的邮箱。

MVP 的目标是先保证稳定发邮件。数据源失败会被记录但不会中断整体流程；没有采集到足够内容时，也会发送一封简版邮件；未配置或调用失败的 LLM 会自动降级为规则摘要。

## 1. 本地运行

需要 Python 3.11 或更高版本。

```bash
pip install -r requirements.txt
cp .env.example .env
python -m src.main --dry-run
```

dry-run 不会发送邮件，只会生成预览文件：

```text
data/preview_daily_email.html
```

确认 HTML 内容正常后，再配置 `.env` 里的 SMTP 信息并执行：

```bash
python -m src.main --send-test
```

收到测试邮件后，再执行真实日报发送：

```bash
python -m src.main --skip-llm
```

## 2. 必填环境变量

复制 `.env.example` 为 `.env`，至少填写：

```env
RECIPIENT_EMAIL=450623238@qq.com
SMTP_HOST=smtp.qq.com
SMTP_PORT=465
SMTP_USER=你的发件邮箱
SMTP_PASSWORD=你的邮箱SMTP授权码
SMTP_USE_SSL=true
```

注意：`SMTP_PASSWORD` 必须使用邮箱 SMTP 授权码，不要使用邮箱登录密码。

如果要启用 LLM 摘要，再填写：

```env
LLM_API_BASE=https://api.openai.com/v1
LLM_API_KEY=你的API Key
LLM_MODEL=gpt-4.1-mini
```

不填 LLM 也可以运行，系统会使用规则摘要。

## 3. GitHub Actions 定时发送

项目已经包含 `.github/workflows/daily-ai-news.yml`：

- 自动运行时间：每天 UTC 22:00
- 对应北京时间：每天 06:00
- 支持在 GitHub Actions 页面手动点击 `Run workflow`

需要在 GitHub 仓库的 `Settings -> Secrets and variables -> Actions` 中添加这些 Secrets：

```text
SMTP_HOST
SMTP_PORT
SMTP_USER
SMTP_PASSWORD
LLM_API_BASE
LLM_API_KEY
LLM_MODEL
```

其中 LLM 相关 Secrets 可先不填，MVP 仍能发送规则摘要邮件。

## 4. 配置文件

- `config/sources.yaml`：公开数据源。优先使用 RSS；没有稳定 RSS 的来源只读取公开页面标题，不抓取全文。
- `config/keywords.yaml`：AI、政策、市场相关关键词。
- `config/watchlist.yaml`：产业链方向映射，用于生成市场观察标签，不构成投资建议。

修改收件邮箱：

```env
RECIPIENT_EMAIL=新的收件邮箱
```

修改发送时间：

GitHub Actions 的 cron 使用 UTC。北京时间 06:00 是 UTC 22:00，所以当前配置为：

```yaml
- cron: "0 22 * * *"
```

如果只改本地运行的显示时区和时间，可以修改：

```env
REPORT_TIMEZONE=Asia/Shanghai
REPORT_SEND_TIME=06:00
```

## 5. 日志和去重

- `data/run_logs.json`：每次运行的数量、发送状态、错误摘要。
- `data/seen_items.json`：最近 7 天已发送资讯，用于避免重复发送。

日志不会记录 SMTP 授权码、API Key 等敏感信息。

## 6. 合规说明

本系统只采集公开网页、RSS 或官方公开页面中的标题、时间、摘要和来源链接，不绕过登录、验证码、付费墙或反爬机制，不复制新闻全文。

邮件底部固定包含投资免责声明。邮件内容仅用于公开信息整理和行业研究参考，不构成证券投资建议、买卖建议、收益承诺或决策依据。
