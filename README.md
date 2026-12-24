# A/HK 股票日线研究报告

一个轻量的本地命令行工具：从腾讯财经、东方财富公开行情源抓取日线，生成中文技术面与威科夫观察报告。行情获取不需要额外 API Key；规则分数不是收益预测，也不会自动下单。

## 快速开始

需要 Python 3.10 或更新版本。

```bash
python -m pip install -r requirements.txt
```

复制 `.env.example` 为 `.env`，按需编辑股票名单和推送设置，然后运行：

```bash
python main.py
```

报告与行情缓存会写入 `reports/` 和 `data/lite_cache/`，这些运行产物默认不纳入 Git。

常用选项：

```bash
python main.py --stocks 600036,00700
python main.py --dry-run
python main.py --offline --no-notify
```

## 股票名单

默认只分析 `.env` 的 `STOCK_LIST` 中启用的代码；整行以 `#` 开头的代码会排除，即使出现在 `--stocks` 参数中也不会分析。历史报告中的股票不会自动加入名单。需要单次指定范围时使用 `--stocks`，它会覆盖默认名单，但仍遵守注释排除项。

## 微信推送

- `webhook`：企业微信群机器人 Webhook，发送覆盖全名单的摘要；仅适用于配置该 Webhook 的群。
- `smart_bot`：企业微信智能机器人长连接。安装可选依赖，并填写 Bot ID、Secret 与 `WECHAT_CHAT_ID`；目标可以是机器人有权限触达的成员 userid 或群聊 chatid。

在 `.env` 中用 `WECHAT_PUSH_ENABLED=true/false` 控制推送；`WECHAT_PUSH_FULL_REPORT=true` 会在摘要后分段发送完整 Markdown 报告，设为 `false` 只发摘要。示例配置默认关闭推送。`--no-notify` 可单次禁止推送，`--dry-run` 只抓取数据。Webhook key、Bot Secret 等凭据只放在本机 `.env` 或部署平台密钥中，不要提交到 GitHub。配置细节见 [轻量模式说明](docs/LITE.md)。

## 数据与限制

程序先请求腾讯财经，再尝试东方财富；请求失败时会使用明确标记的本地缓存。缓存、过期或未复权数据会标为待复核。威科夫箱体、JOC、LPS、Spring 等均为基于日线的候选条件，不代表已确认的市场阶段或机构意图。指标不含财报、公告、估值和新闻。

```bash
python -m unittest discover -v
```
