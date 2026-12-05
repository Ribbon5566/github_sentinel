from __future__ import annotations

from datetime import UTC, datetime

from github_sentinel.core.models import CommitUpdate, RepoDigest
from github_sentinel.core.reporting import build_report as make_report
from github_sentinel.core.summarizer import LLMSummarizer, TemplateSummarizer

START = datetime(2026, 12, 2, 8, 0, tzinfo=UTC)
END = datetime(2026, 12, 5, 8, 0, tzinfo=UTC)


def _sample_report():
    update = CommitUpdate(
        repo="pallets/flask",
        id="a1b2c3d",
        url="https://github.com/pallets/flask/commit/a1b2c3d",
        author="alice",
        created_at=datetime(2026, 12, 5, 8, 15, tzinfo=UTC),
        updated_at=datetime(2026, 12, 5, 8, 15, tzinfo=UTC),
        title="Add CLI command",
        sha="a1b2c3d4e5f6",
        message_first_line="Add CLI command",
    )
    digest = RepoDigest(
        repo="pallets/flask",
        counts={"commit": 1, "issue": 0, "pull_request": 0, "release": 0},
        updates=[update],
    )
    return make_report([digest], START, END, warnings=["一条测试告警"])


def test_template_summarizer_renders_markdown():
    markdown = TemplateSummarizer().summarize(_sample_report())

    assert "# GitHub Sentinel 报告 · 2026-12-05" in markdown
    assert "pallets/flask" in markdown
    assert "Commits（1）" in markdown
    assert "@alice" in markdown
    assert "一条测试告警" in markdown


def test_llm_summarizer_is_placeholder():
    summarizer = LLMSummarizer()
    try:
        summarizer.summarize(_sample_report())
    except NotImplementedError:
        pass
    else:  # pragma: no cover
        raise AssertionError("LLMSummarizer 应抛出 NotImplementedError")
