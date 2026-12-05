from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from github_sentinel.core.config import AppConfig, Paths
from github_sentinel.core.models import (
    RepoDigest,
    Report,
    RepoState,
    RepoSubscription,
    RepoUpdate,
)
from github_sentinel.core.reporting import build_report, save_report
from github_sentinel.core.storage import JsonStorage, file_lock
from github_sentinel.core.summarizer import Summarizer, TemplateSummarizer
from github_sentinel.tools.github_client import Fetcher, build_fetcher
from github_sentinel.tools.notifier import build_notifiers
from github_sentinel.utils.logger import get_logger
from github_sentinel.utils.timeutil import ensure_utc, utcnow

logger = get_logger("pipeline")

OVERLAP = timedelta(minutes=5)
KINDS = ("commit", "issue", "pull_request", "release")


class PipelineError(Exception):
    pass


@dataclass
class PipelineResult:
    report: Report
    markdown: str
    md_path: str | None = None
    json_path: str | None = None
    dry_run: bool = False
    notified: list[str] = field(default_factory=list)


def run_pipeline(
    config: AppConfig,
    paths: Paths,
    *,
    repo: str | None = None,
    since: datetime | None = None,
    lookback_days: int | None = None,
    notify: bool = True,
    dry_run: bool = False,
    source: str | None = None,
    fetcher: Fetcher | None = None,
    summarizer: Summarizer | None = None,
) -> PipelineResult:
    storage = JsonStorage(paths)
    storage.ensure_layout()
    summarizer = summarizer or TemplateSummarizer()
    period_end = utcnow()
    warnings: list[str] = []

    if (source or config.github.source) == "api" and config.github_token is None:
        warnings.append(
            "未配置 GITHUB_TOKEN，受未认证限流限制（60 次/小时），订阅较多仓库时可能失败"
        )

    with file_lock(paths.lock_file):
        subscriptions = storage.load_subscriptions()
        state_file = storage.load_state()
        selected = _select_subscriptions(subscriptions.repos, repo, warnings)

        own_fetcher = fetcher is None
        if fetcher is None:
            fetcher = build_fetcher(config, source=source)

        digests: list[RepoDigest] = []
        window_start = period_end
        try:
            for subscription in selected:
                current_state = state_file.repos.get(subscription.repo)
                repo_since = _resolve_since(
                    current_state,
                    explicit_since=since,
                    lookback_days=lookback_days or config.github.lookback_days,
                    now=period_end,
                )
                window_start = min(window_start, repo_since)
                digest = _fetch_one(fetcher, subscription, repo_since)
                digests.append(digest)

                if digest.error is None:
                    logger.info(
                        "仓库 %s 抓取完成：%s", subscription.repo, _counts_text(digest.counts)
                    )
                    if not dry_run:
                        new_state = current_state or RepoState()
                        new_state.last_fetched_at = period_end
                        new_state.last_success_at = period_end
                        new_state.last_error = None
                        new_state.consecutive_failures = 0
                        state_file.repos[subscription.repo] = new_state
                else:
                    logger.warning("仓库 %s 抓取失败：%s", subscription.repo, digest.error)
                    if current_state is not None and current_state.consecutive_failures >= 2:
                        warnings.append(
                            f"{subscription.repo} 已连续失败 "
                            f"{current_state.consecutive_failures + 1} 次，请检查订阅或令牌"
                        )
                    if not dry_run:
                        new_state = current_state or RepoState()
                        new_state.last_error = digest.error
                        new_state.consecutive_failures += 1
                        state_file.repos[subscription.repo] = new_state
        finally:
            if own_fetcher:
                fetcher.close()

        report = build_report(
            digests,
            period_start=window_start,
            period_end=period_end,
            warnings=_unique(warnings),
            summarizer_name=summarizer.name,
        )
        markdown = summarizer.summarize(report)

        md_path: str | None = None
        json_path: str | None = None
        if not dry_run:
            storage.save_state(state_file)
            md_path, json_path = save_report(paths, report, markdown)

    notified: list[str] = []
    if notify and not dry_run:
        subject = f"[GitHub Sentinel] {report.date.isoformat()} 仓库动态报告"
        for notifier in build_notifiers(config):
            try:
                notifier.send(subject, markdown)
                notified.append(notifier.name)
            except Exception as exc:  # 通知失败不影响主流程
                logger.warning("通知渠道 %s 发送失败：%s", notifier.name, exc)

    return PipelineResult(
        report=report,
        markdown=markdown,
        md_path=md_path,
        json_path=json_path,
        dry_run=dry_run,
        notified=notified,
    )


def _select_subscriptions(
    repos: dict[str, RepoSubscription], repo: str | None, warnings: list[str]
) -> list[RepoSubscription]:
    if repo is not None:
        match = repos.get(repo)
        if match is None:
            raise PipelineError(f"未订阅仓库：{repo}")
        if not match.enabled:
            warnings.append(f"{repo} 已停用，按请求仍执行本次抓取")
        return [match]
    selected = [item for item in repos.values() if item.enabled]
    if not selected:
        warnings.append("没有启用的订阅，请先执行 `sentinel sub add owner/repo`")
    return selected


def _resolve_since(
    state: RepoState | None,
    *,
    explicit_since: datetime | None,
    lookback_days: int,
    now: datetime,
) -> datetime:
    if explicit_since is not None:
        return ensure_utc(explicit_since)
    if state is not None and state.last_fetched_at is not None:
        return ensure_utc(state.last_fetched_at) - OVERLAP
    return now - timedelta(days=lookback_days)


def _fetch_one(fetcher: Fetcher, subscription: RepoSubscription, since: datetime) -> RepoDigest:
    try:
        updates = fetcher.fetch_updates(subscription, since)
    except Exception as exc:
        return RepoDigest(repo=subscription.repo, error=str(exc))
    updates = _dedupe(updates)
    return RepoDigest(repo=subscription.repo, counts=_counts(updates), updates=updates)


def _dedupe(updates: list[RepoUpdate]) -> list[RepoUpdate]:
    seen: set[tuple[str, str]] = set()
    result: list[RepoUpdate] = []
    for update in updates:
        key = (update.kind, update.id)
        if key in seen:
            continue
        seen.add(key)
        result.append(update)
    return result


def _counts(updates: list[RepoUpdate]) -> dict[str, int]:
    counts = {kind: 0 for kind in KINDS}
    for update in updates:
        counts[update.kind] += 1
    return counts


def _counts_text(counts: dict[str, int]) -> str:
    return " / ".join(f"{kind} {counts.get(kind, 0)}" for kind in KINDS)


def _unique(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item in seen:
            continue
        seen.add(item)
        result.append(item)
    return result
