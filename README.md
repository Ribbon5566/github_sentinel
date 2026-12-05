# GitHub Sentinel

GitHub Sentinel 是一款开源的工具类 AI Agent：定期（每日/每周）自动获取并汇总订阅 GitHub 仓库的最新动态，生成 Markdown 报告并推送到通知渠道，帮助开发者与项目管理人员高效跟踪项目进展。

当前版本为 **基础功能框架**，已打通完整链路：

```
订阅管理 → 增量抓取（commits / issues / PRs / releases）→ 报告生成 → 通知推送 → 定时调度
```

## 功能特性

- **订阅管理**：`owner/name` 粒度订阅，可单独开关 commits / issues / PRs / releases
- **增量抓取**：基于每个仓库的上次抓取时间增量拉取，5 分钟重叠窗口 + 去重，避免边界漏数据
- **报告生成**：按日生成 Markdown + JSON 报告，含统计概览、逐仓库明细、失败告警
- **通知系统**：可插拔 `Notifier` 接口，内置控制台与 SMTP 邮件渠道
- **定时调度**：APScheduler 常驻进程，支持 cron 表达式或固定间隔，Windows 可配合任务计划器
- **离线可验证**：`--source fixture` 从本地快照读取，无需网络即可端到端演示与测试

## 快速开始

要求 Python 3.11+。

```bash
python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS / Linux
source .venv/bin/activate

pip install -e ".[dev]"

sentinel init                      # 生成 config.yaml / .env / data/
# 编辑 .env，填写 GITHUB_TOKEN（可选，未配置时限制 60 次/小时）

sentinel sub add pallets/flask     # 添加订阅
sentinel fetch                     # 立即抓取一次并生成报告
sentinel report --date 2026-12-05 --print
sentinel schedule --run-now        # 按配置常驻调度
```

离线演示（无需 Token 与网络）：

```bash
sentinel sub add pallets/flask
sentinel fetch --source fixture --lookback-days 3650 --no-notify --dry-run
```

## CLI 命令

| 命令 | 说明 |
|---|---|
| `sentinel init [--force]` | 初始化配置与环境变量模板 |
| `sentinel sub add <owner/repo> [--tag ai] [--no-releases]` | 添加订阅 |
| `sentinel sub remove <owner/repo>` | 移除订阅 |
| `sentinel sub list [--json] [--all]` | 列出订阅 |
| `sentinel fetch [--repo R] [--since ISO] [--lookback-days N] [--no-notify] [--dry-run] [--source api\|fixture]` | 立即抓取 |
| `sentinel report --date YYYY-MM-DD [--print] [--json]` | 查看历史报告 |
| `sentinel schedule [--once] [--run-now]` | 定时调度 |
| `sentinel notify test [--channel console\|smtp]` | 测试通知渠道 |
| `sentinel config show [--reveal]` | 查看生效配置（密钥脱敏） |

所有命令支持 `--config/-c` 指定配置文件路径（默认 `./config.yaml`）。

## 配置

`config.yaml` 主要字段（完整见 `config.example.yaml`）：

```yaml
github:
  token_env: GITHUB_TOKEN    # 从环境变量读取 Token
  lookback_days: 3           # 首次抓取回看天数
  max_pages: 3               # 每类端点最多翻页数
  source: api                # api | fixture
storage:
  data_dir: ./data
notification:
  console: { enabled: true }
  smtp:
    enabled: false
    host: smtp.example.com
    port: 587
    username: ""
    password_env: SENTINEL_SMTP_PASSWORD
    sender: ""
    recipients: []
schedule:
  mode: cron                 # cron | interval
  cron: "0 8 * * *"          # 每天 08:00
  interval_hours: 24
  timezone: Asia/Shanghai
```

密钥只从环境变量读取：`GITHUB_TOKEN`、`SENTINEL_SMTP_PASSWORD`（变量名均可配置），可写入项目根目录 `.env`。

## 数据目录

```
data/
├─ subscriptions.json   # 订阅列表
├─ state.json           # 每个仓库的抓取状态与失败计数
├─ sentinel.log         # 运行日志
└─ reports/
   ├─ 2026-12-05.md     # Markdown 报告
   └─ 2026-12-05.json   # 结构化报告（便于后续二次处理）
```

并发写入用 `data/.lock` 互斥，避免手动 `fetch` 与 `schedule` 同时运行丢失状态。

## 定时调度

```bash
sentinel schedule --run-now   # 先执行一次，再按 cron 常驻
sentinel schedule --once      # 只执行一次（可交给外部调度器）
```

Windows 无守护进程语义，可用任务计划器托管：

```bat
schtasks /create /tn GitHubSentinel /tr "D:\project\github_sentinel\.venv\Scripts\sentinel.exe schedule" /sc daily /st 08:00
```

## 项目结构

```
github_sentinel/
├─ cli.py                 # Typer 命令入口
├─ core/
│  ├─ models.py           # Pydantic 数据模型
│  ├─ config.py           # 配置加载与路径解析
│  ├─ storage.py          # JSON 原子读写 + 文件锁
│  ├─ pipeline.py         # 抓取→报告→通知编排
│  ├─ reporting.py        # 报告构建、落盘与读取
│  ├─ summarizer.py       # Summarizer 接口 + 模板实现 + LLM 占位
│  └─ scheduler.py        # APScheduler 封装
├─ tools/
│  ├─ github_client.py    # GitHub REST 客户端 + fixture 数据源
│  └─ notifier.py         # Notifier 接口 + 控制台/SMTP
└─ utils/                 # 日志与时间工具
```

## 扩展点：接入 LLM 摘要

`github_sentinel/core/summarizer.py` 定义了 `Summarizer` 协议：

```python
class Summarizer(Protocol):
    name: str

    def summarize(self, report: Report) -> str: ...
```

实现 `LLMSummarizer.summarize`（当前为占位）并在 `run_pipeline` 中注入即可，无需改动抓取、存储、通知逻辑。

## 测试

```bash
pytest -q
ruff check . && ruff format --check .
```

测试全部离线运行：GitHub 客户端用 `httpx.MockTransport` 注入 fixture，SMTP 不发起真实连接。

## 已知限制（v1）

- 未配置 Token 时受 60 次/小时限流，订阅仓库较多时可能失败
- `report --date` 只查看历史报告，暂不支持重生成
- 连续失败只在报告中提示，不自动停用订阅
- 暂不支持 Web 界面、多用户与权限管理

## License

MIT
