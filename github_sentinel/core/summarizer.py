from __future__ import annotations

from typing import Protocol

from github_sentinel.core.models import (
    CommitUpdate,
    IssueUpdate,
    PullRequestUpdate,
    ReleaseUpdate,
    Report,
    RepoUpdate,
)
from github_sentinel.utils.timeutil import format_utc

KIND_LABELS = {
    "commit": "Commits",
    "issue": "Issues",
    "pull_request": "Pull Requests",
    "release": "Releases",
}
KIND_SHORT = {
    "commit": "commit",
    "issue": "issue",
    "pull_request": "pr",
    "release": "release",
}


class Summarizer(Protocol):
    name: str

    def summarize(self, report: Report) -> str: ...


class TemplateSummarizer:
    """按固定模板拼接 Markdown 报告，不依赖外部模型。"""

    name = "template"

    def summarize(self, report: Report) -> str:
        return _render(report)


class LLMSummarizer:
    """LLM 摘要扩展点：接入模型 SDK 后实现 summarize 即可替换模板。"""

    name = "llm"

    def __init__(self, model: str | None = None):
        self.model = model

    def summarize(self, report: Report) -> str:
        raise NotImplementedError(
            "LLM 摘要尚未接入：请实现 LLMSummarizer.summarize，或继续使用 TemplateSummarizer"
        )


def _render(report: Report) -> str:
    total = sum(report.totals.values())
    breakdown = " / ".join(
        f"{KIND_SHORT[kind]} {report.totals.get(kind, 0)}" for kind in KIND_LABELS
    )
    lines: list[str] = [
        f"# GitHub Sentinel 报告 · {report.date.isoformat()}",
        "",
        f"- **统计窗口**：{format_utc(report.period_start)} ~ {format_utc(report.period_end)}",
        f"- **生成时间**：{format_utc(report.generated_at)}",
        f"- **订阅仓库**：{len(report.digests)} 个",
        f"- **更新合计**：{total} 条（{breakdown}）",
        "",
    ]

    if report.warnings:
        lines.append("> [!WARNING]")
        for warning in report.warnings:
            lines.append(f"> - {warning}")
        lines.append("")

    lines.extend(
        [
            "## 概览",
            "",
            "| 仓库 | Commits | Issues | PRs | Releases | 状态 |",
            "|---|---:|---:|---:|---:|---|",
        ]
    )
    for digest in report.digests:
        counts = digest.counts
        status = f"FAIL {digest.error}" if digest.error else "OK"
        lines.append(
            f"| {digest.repo} | {counts.get('commit', 0)} | {counts.get('issue', 0)} "
            f"| {counts.get('pull_request', 0)} | {counts.get('release', 0)} "
            f"| {_escape_cell(status)} |"
        )
    lines.append("")

    if not report.digests:
        lines.append("_没有订阅仓库。使用 `sentinel sub add owner/repo` 添加订阅。_")
        lines.append("")

    for digest in report.digests:
        lines.append(f"## {digest.repo}")
        lines.append("")
        if digest.error:
            lines.append(f"> 抓取失败：{digest.error}")
            lines.append("")
            continue
        if not digest.updates:
            lines.append("_本次暂无更新。_")
            lines.append("")
            continue
        for kind, label in KIND_LABELS.items():
            items = [update for update in digest.updates if update.kind == kind]
            if not items:
                continue
            lines.append(f"### {label}（{len(items)}）")
            lines.append("")
            for item in items:
                lines.append(_format_update(item))
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def _format_update(update: RepoUpdate) -> str:
    if isinstance(update, CommitUpdate):
        return (
            f"- [`{update.sha[:7]}`]({update.url}) {update.message_first_line} "
            f"— @{update.author} · {format_utc(update.updated_at)}"
        )
    if isinstance(update, IssueUpdate):
        return (
            f"- [#{update.number}]({update.url}) {update.title} — {update.state}"
            f" · @{update.author} · {format_utc(update.updated_at)}"
        )
    if isinstance(update, PullRequestUpdate):
        flags = [update.state]
        if update.merged:
            flags.append("merged")
        if update.draft:
            flags.append("draft")
        return (
            f"- [#{update.number}]({update.url}) {update.title} — {' / '.join(flags)}"
            f" · @{update.author} · {format_utc(update.updated_at)}"
        )
    if isinstance(update, ReleaseUpdate):
        suffix = " · prerelease" if update.prerelease else ""
        return (
            f"- [{update.tag}]({update.url}) {update.title} "
            f"— @{update.author} · {format_utc(update.updated_at)}{suffix}"
        )
    return f"- {update.title} ({update.url})"


def _escape_cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")
