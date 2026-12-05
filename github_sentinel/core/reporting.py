from __future__ import annotations

from datetime import date, datetime

from github_sentinel.core.config import Paths
from github_sentinel.core.models import RepoDigest, Report
from github_sentinel.core.storage import atomic_write_text
from github_sentinel.utils.timeutil import ensure_utc, utcnow

KINDS = ("commit", "issue", "pull_request", "release")


def build_report(
    digests: list[RepoDigest],
    period_start: datetime,
    period_end: datetime,
    *,
    generated_at: datetime | None = None,
    warnings: list[str] | None = None,
    summarizer_name: str = "template",
) -> Report:
    totals = {kind: 0 for kind in KINDS}
    for digest in digests:
        for kind in KINDS:
            totals[kind] += digest.counts.get(kind, 0)
    end = ensure_utc(period_end)
    return Report(
        date=end.date(),
        period_start=ensure_utc(period_start),
        period_end=end,
        generated_at=generated_at or utcnow(),
        digests=digests,
        totals=totals,
        warnings=warnings or [],
        summarizer=summarizer_name,
    )


def save_report(paths: Paths, report: Report, markdown: str) -> tuple[str, str]:
    stem = report.date.isoformat()
    md_path = paths.reports_dir / f"{stem}.md"
    json_path = paths.reports_dir / f"{stem}.json"
    atomic_write_text(md_path, markdown)
    atomic_write_text(json_path, report.model_dump_json(indent=2) + "\n")
    return str(md_path), str(json_path)


def load_report(paths: Paths, report_date: date) -> Report | None:
    json_path = paths.reports_dir / f"{report_date.isoformat()}.json"
    if not json_path.exists():
        return None
    return Report.model_validate_json(json_path.read_text(encoding="utf-8"))


def read_report_markdown(paths: Paths, report_date: date) -> str | None:
    md_path = paths.reports_dir / f"{report_date.isoformat()}.md"
    if not md_path.exists():
        return None
    return md_path.read_text(encoding="utf-8")
