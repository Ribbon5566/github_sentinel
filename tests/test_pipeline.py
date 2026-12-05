from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from github_sentinel.core.config import AppConfig
from github_sentinel.core.models import RepoState
from github_sentinel.core.pipeline import run_pipeline
from github_sentinel.core.storage import JsonStorage
from github_sentinel.tools.github_client import FixtureGitHubClient

FIXTURES = Path(__file__).parent / "fixtures"
SINCE = datetime(2026, 12, 1, tzinfo=UTC)
EXPECTED = {"commit": 2, "issue": 1, "pull_request": 1, "release": 1}


def test_pipeline_end_to_end_offline(data_paths, subscription_factory):
    storage = JsonStorage(data_paths)
    storage.ensure_layout()
    storage.add_subscription(subscription_factory())

    result = run_pipeline(
        AppConfig(),
        data_paths,
        since=SINCE,
        notify=False,
        fetcher=FixtureGitHubClient(FIXTURES),
    )

    assert result.report.totals == EXPECTED
    assert result.md_path is not None
    assert Path(result.md_path).exists()
    assert Path(result.json_path).exists()
    assert "pallets/flask" in result.markdown

    state = storage.load_state()
    repo_state = state.repos["pallets/flask"]
    assert repo_state.last_fetched_at is not None
    assert repo_state.consecutive_failures == 0


def test_second_run_uses_state_window(data_paths, subscription_factory):
    storage = JsonStorage(data_paths)
    storage.ensure_layout()
    storage.add_subscription(subscription_factory())
    state = storage.load_state()
    state.repos["pallets/flask"] = RepoState(
        last_fetched_at=datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
    )
    storage.save_state(state)

    result = run_pipeline(
        AppConfig(),
        data_paths,
        notify=False,
        fetcher=FixtureGitHubClient(FIXTURES),
    )

    assert result.report.totals == {
        "commit": 0,
        "issue": 0,
        "pull_request": 0,
        "release": 0,
    }


class _SelectiveFetcher:
    def __init__(self, inner: FixtureGitHubClient):
        self.inner = inner

    def fetch_updates(self, subscription, since):
        if subscription.repo == "broken/repo":
            raise RuntimeError("boom")
        return self.inner.fetch_updates(subscription, since)

    def close(self) -> None:
        return None


def test_one_repo_failure_does_not_break_others(data_paths, subscription_factory):
    storage = JsonStorage(data_paths)
    storage.ensure_layout()
    storage.add_subscription(subscription_factory())
    storage.add_subscription(subscription_factory("broken/repo"))

    result = run_pipeline(
        AppConfig(),
        data_paths,
        since=SINCE,
        notify=False,
        fetcher=_SelectiveFetcher(FixtureGitHubClient(FIXTURES)),
    )

    by_repo = {digest.repo: digest for digest in result.report.digests}
    assert by_repo["broken/repo"].error == "boom"
    assert by_repo["pallets/flask"].error is None
    assert by_repo["pallets/flask"].counts["commit"] == 2

    state = storage.load_state().repos
    assert state["broken/repo"].consecutive_failures == 1
    assert state["broken/repo"].last_fetched_at is None
    assert state["pallets/flask"].consecutive_failures == 0


def test_dry_run_writes_nothing(data_paths, subscription_factory):
    storage = JsonStorage(data_paths)
    storage.ensure_layout()
    storage.add_subscription(subscription_factory())

    result = run_pipeline(
        AppConfig(),
        data_paths,
        since=SINCE,
        notify=True,
        dry_run=True,
        fetcher=FixtureGitHubClient(FIXTURES),
    )

    assert result.dry_run is True
    assert result.md_path is None
    assert result.notified == []
    assert not data_paths.state.exists()
    assert list(data_paths.reports_dir.glob("*.md")) == []
