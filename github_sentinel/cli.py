from __future__ import annotations

import json
import os
from datetime import date
from pathlib import Path
from typing import Annotated

import typer
from dotenv import load_dotenv
from pydantic import ValidationError
from rich.table import Table

from github_sentinel import __version__
from github_sentinel.core.config import (
    DEFAULT_CONFIG_FILENAME,
    DEFAULT_CONFIG_YAML,
    DEFAULT_ENV,
    AppConfig,
    ConfigError,
    Paths,
    config_display,
    load_config,
    resolve_paths,
)
from github_sentinel.core.models import RepoSubscription, WatchOptions
from github_sentinel.core.pipeline import PipelineError, PipelineResult, run_pipeline
from github_sentinel.core.reporting import load_report, read_report_markdown
from github_sentinel.core.scheduler import build_scheduler, describe_schedule, run_forever
from github_sentinel.core.storage import (
    JsonStorage,
    LockTimeoutError,
    StorageError,
    file_lock,
)
from github_sentinel.tools.notifier import NotifyError, build_channel
from github_sentinel.utils.console_io import console, print_markdown
from github_sentinel.utils.logger import get_logger, setup_logging
from github_sentinel.utils.timeutil import format_utc, parse_dt, utcnow

load_dotenv()
logger = get_logger("cli")

app = typer.Typer(
    help="GitHub Sentinel - 订阅 GitHub 仓库动态并定期汇总通知",
    no_args_is_help=True,
    add_completion=False,
)
sub_app = typer.Typer(help="订阅管理", no_args_is_help=True)
notify_app = typer.Typer(help="通知渠道", no_args_is_help=True)
config_app = typer.Typer(help="配置查看", no_args_is_help=True)
app.add_typer(sub_app, name="sub")
app.add_typer(notify_app, name="notify")
app.add_typer(config_app, name="config")

ConfigPath = Annotated[Path, typer.Option("--config", "-c", help="配置文件路径", show_default=True)]


def _version_callback(value: bool) -> None:
    if value:
        console.print(f"github-sentinel {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: Annotated[
        bool,
        typer.Option("--version", callback=_version_callback, is_eager=True, help="显示版本"),
    ] = False,
) -> None:
    """GitHub Sentinel：抓取订阅仓库的 commits/issues/PRs/releases，生成报告并通知。"""


def _runtime(config_path: Path) -> tuple[AppConfig, Paths]:
    try:
        config = load_config(config_path)
    except ConfigError as exc:
        console.print(f"[red]配置错误：{exc}[/red]")
        raise typer.Exit(code=2) from exc
    paths = resolve_paths(config, config_path)
    setup_logging(paths.log_file)
    return config, paths


def _fail(message: str, code: int = 2) -> None:
    console.print(f"[red]{message}[/red]")
    raise typer.Exit(code=code)


@app.command()
def init(
    config_path: ConfigPath = Path(DEFAULT_CONFIG_FILENAME),
    force: Annotated[bool, typer.Option("--force", help="覆盖已有配置文件")] = False,
) -> None:
    """初始化配置文件与环境变量模板。"""
    target = config_path.resolve()
    if target.exists() and not force:
        _fail(f"配置文件已存在：{target}（如需覆盖请加 --force）")

    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(DEFAULT_CONFIG_YAML, encoding="utf-8")
    console.print(f"已写入配置：{target}")

    env_path = target.parent / ".env"
    if not env_path.exists():
        env_path.write_text(DEFAULT_ENV, encoding="utf-8")
        console.print(f"已创建环境变量模板：{env_path}")

    try:
        config = load_config(target)
    except ConfigError as exc:
        _fail(str(exc))
    paths = resolve_paths(config, target)
    JsonStorage(paths).ensure_layout()
    console.print(f"数据目录：{paths.data_dir}")
    if not os.getenv(config.github.token_env):
        console.print(
            f"[yellow]提示：未检测到 {config.github.token_env}，"
            "未认证访问限流为 60 次/小时[/yellow]"
        )
    console.print("下一步：sentinel sub add owner/repo  →  sentinel fetch")


@sub_app.command("add")
def sub_add(
    repo: Annotated[str, typer.Argument(help="仓库，格式 owner/name")],
    config_path: ConfigPath = Path(DEFAULT_CONFIG_FILENAME),
    tag: Annotated[list[str] | None, typer.Option("--tag", "-t", help="标签，可重复传入")] = None,
    notes: Annotated[str | None, typer.Option("--notes", help="备注")] = None,
    commits: Annotated[bool, typer.Option("--commits/--no-commits")] = True,
    issues: Annotated[bool, typer.Option("--issues/--no-issues")] = True,
    pulls: Annotated[bool, typer.Option("--pulls/--no-pulls")] = True,
    releases: Annotated[bool, typer.Option("--releases/--no-releases")] = True,
) -> None:
    """添加仓库订阅。"""
    _, paths = _runtime(config_path)
    try:
        subscription = RepoSubscription(
            repo=repo,
            tags=tag or [],
            notes=notes,
            added_at=utcnow(),
            watch=WatchOptions(commits=commits, issues=issues, pulls=pulls, releases=releases),
        )
    except ValidationError as exc:
        _fail(f"参数不合法：{exc.errors()[0]['msg']}")

    storage = JsonStorage(paths)
    storage.ensure_layout()
    try:
        with file_lock(paths.lock_file):
            storage.add_subscription(subscription)
    except (StorageError, LockTimeoutError) as exc:
        _fail(str(exc))
    console.print(f"已订阅 {subscription.repo}")


@sub_app.command("remove")
def sub_remove(
    repo: Annotated[str, typer.Argument(help="仓库，格式 owner/name")],
    config_path: ConfigPath = Path(DEFAULT_CONFIG_FILENAME),
) -> None:
    """移除仓库订阅。"""
    _, paths = _runtime(config_path)
    storage = JsonStorage(paths)
    try:
        with file_lock(paths.lock_file):
            removed = storage.remove_subscription(repo)
    except (StorageError, LockTimeoutError) as exc:
        _fail(str(exc))
    if not removed:
        _fail(f"未订阅仓库：{repo}")
    console.print(f"已移除 {repo}")


@sub_app.command("list")
def sub_list(
    config_path: ConfigPath = Path(DEFAULT_CONFIG_FILENAME),
    as_json: Annotated[bool, typer.Option("--json", help="以 JSON 输出")] = False,
    show_all: Annotated[bool, typer.Option("--all", help="包含已停用订阅")] = False,
) -> None:
    """列出订阅仓库。"""
    _, paths = _runtime(config_path)
    subscriptions = JsonStorage(paths).load_subscriptions()
    items = [item for item in subscriptions.repos.values() if show_all or item.enabled]

    if as_json:
        console.print_json(
            json.dumps(
                [item.model_dump(mode="json") for item in items],
                ensure_ascii=False,
            )
        )
        return

    if not items:
        console.print("暂无订阅，使用 `sentinel sub add owner/repo` 添加。")
        return

    table = Table(show_header=True, header_style="bold")
    table.add_column("仓库", style="cyan")
    table.add_column("状态")
    table.add_column("标签")
    table.add_column("监控")
    table.add_column("添加时间")
    for item in items:
        kinds = [
            name for name in ("commits", "issues", "pulls", "releases") if getattr(item.watch, name)
        ]
        table.add_row(
            item.repo,
            "启用" if item.enabled else "停用",
            ", ".join(item.tags) or "-",
            ", ".join(kinds) or "-",
            format_utc(item.added_at),
        )
    console.print(table)


@app.command()
def fetch(
    config_path: ConfigPath = Path(DEFAULT_CONFIG_FILENAME),
    repo: Annotated[str | None, typer.Option("--repo", help="仅抓取指定仓库")] = None,
    since: Annotated[
        str | None, typer.Option("--since", help="ISO 时间起点，如 2026-12-01T00:00:00Z")
    ] = None,
    lookback_days: Annotated[
        int | None, typer.Option("--lookback-days", min=1, help="首次抓取回看天数")
    ] = None,
    notify: Annotated[bool, typer.Option("--notify/--no-notify", help="抓取后发送通知")] = True,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="只抓取并打印，不写状态与报告")
    ] = False,
    source: Annotated[str | None, typer.Option("--source", help="数据源：api 或 fixture")] = None,
) -> None:
    """立即抓取一次并生成报告。"""
    config, paths = _runtime(config_path)
    if source not in (None, "api", "fixture"):
        _fail(f"未知数据源：{source}（可选 api/fixture）")

    since_dt = None
    if since:
        try:
            since_dt = parse_dt(since)
        except ValueError:
            _fail(f"无法解析 --since：{since}")

    try:
        result = run_pipeline(
            config,
            paths,
            repo=repo,
            since=since_dt,
            lookback_days=lookback_days,
            notify=notify,
            dry_run=dry_run,
            source=source,
        )
    except PipelineError as exc:
        _fail(str(exc))

    _print_result(result)


@app.command("report")
def report_command(
    config_path: ConfigPath = Path(DEFAULT_CONFIG_FILENAME),
    report_date: Annotated[str | None, typer.Option("--date", help="YYYY-MM-DD，默认今天")] = None,
    print_md: Annotated[bool, typer.Option("--print", help="输出 Markdown 全文")] = False,
    as_json: Annotated[bool, typer.Option("--json", help="输出 JSON")] = False,
) -> None:
    """查看历史报告。"""
    _, paths = _runtime(config_path)
    target = utcnow().date()
    if report_date:
        try:
            target = date.fromisoformat(report_date)
        except ValueError:
            _fail(f"无法解析日期：{report_date}（期望 YYYY-MM-DD）")

    report = load_report(paths, target)
    if report is None:
        _fail(f"未找到 {target} 的报告：{paths.reports_dir}")

    if as_json:
        console.print_json(report.model_dump_json())
        return

    if print_md:
        print_markdown(read_report_markdown(paths, target) or "")
        return

    total = sum(report.totals.values())
    console.print(
        f"[bold]{report.date}[/bold] 更新合计 {total} 条（总结方式：{report.summarizer}）"
    )
    for digest in report.digests:
        if digest.error:
            console.print(f"  [red]FAIL[/red] {digest.repo}  {digest.error}")
        else:
            console.print(f"  [green]OK[/green] {digest.repo}  {_counts_text(digest.counts)}")
    console.print(f"Markdown：{paths.reports_dir / f'{target}.md'}")


@app.command()
def schedule(
    config_path: ConfigPath = Path(DEFAULT_CONFIG_FILENAME),
    once: Annotated[bool, typer.Option("--once", help="立即执行一次后退出")] = False,
    run_now: Annotated[bool, typer.Option("--run-now", help="启动前先执行一次")] = False,
) -> None:
    """按配置的 cron/间隔常驻调度。"""
    config, paths = _runtime(config_path)

    def job() -> None:
        try:
            result = run_pipeline(config, paths, notify=True)
            _print_result(result)
        except Exception:
            logger.exception("定时任务执行失败")

    if once:
        job()
        return
    if run_now:
        job()

    try:
        scheduler = build_scheduler(config, job)
    except (ValueError, KeyError) as exc:
        _fail(f"调度配置不合法：{exc}")
    console.print(f"调度方式：{describe_schedule(config)}")
    run_forever(scheduler)


@notify_app.command("test")
def notify_test(
    config_path: ConfigPath = Path(DEFAULT_CONFIG_FILENAME),
    channel: Annotated[str, typer.Option("--channel", help="console 或 smtp")] = "console",
) -> None:
    """发送一条测试通知。"""
    config, _ = _runtime(config_path)
    try:
        notifier = build_channel(config, channel)
    except NotifyError as exc:
        _fail(str(exc))
    try:
        notifier.send(
            "[GitHub Sentinel] 通知测试",
            "如果你收到这条消息，说明通知渠道配置正确。",
        )
    except Exception as exc:
        _fail(f"发送失败：{exc}", code=1)
    console.print(f"[green]已通过 {channel} 渠道发送测试通知[/green]")


@config_app.command("show")
def config_show(
    config_path: ConfigPath = Path(DEFAULT_CONFIG_FILENAME),
    reveal: Annotated[bool, typer.Option("--reveal", help="显示密钥明文")] = False,
) -> None:
    """显示当前生效配置（密钥默认脱敏）。"""
    config, _ = _runtime(config_path)
    console.print(config_display(config, reveal=reveal))


def _print_result(result: PipelineResult) -> None:
    report = result.report
    total = sum(report.totals.values())
    console.print(f"[bold]报告日期[/bold] {report.date}    [bold]更新合计[/bold] {total} 条")
    for digest in report.digests:
        if digest.error:
            console.print(f"  [red]FAIL[/red] {digest.repo}  {digest.error}")
        else:
            console.print(f"  [green]OK[/green] {digest.repo}  {_counts_text(digest.counts)}")

    if result.dry_run:
        console.print()
        print_markdown(result.markdown)
        console.print("[yellow]dry-run：未写入状态与报告，未发送通知[/yellow]")
        return

    if result.md_path:
        console.print(f"报告已写入：{result.md_path}")
    if result.notified:
        console.print(f"通知已发送：{', '.join(result.notified)}")


def _counts_text(counts: dict[str, int]) -> str:
    return " / ".join(
        f"{kind} {counts.get(kind, 0)}" for kind in ("commit", "issue", "pull_request", "release")
    )
