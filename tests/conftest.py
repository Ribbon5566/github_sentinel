from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest

from github_sentinel.core.config import Paths
from github_sentinel.core.models import RepoSubscription


@pytest.fixture
def data_paths(tmp_path: Path) -> Paths:
    data_dir = tmp_path / "data"
    return Paths(
        data_dir=data_dir,
        subscriptions=data_dir / "subscriptions.json",
        state=data_dir / "state.json",
        reports_dir=data_dir / "reports",
        log_file=data_dir / "sentinel.log",
        lock_file=data_dir / ".lock",
    )


@pytest.fixture
def subscription_factory() -> Callable[..., RepoSubscription]:
    def _make(repo: str = "pallets/flask", **kwargs: object) -> RepoSubscription:
        return RepoSubscription(repo=repo, added_at=datetime(2026, 12, 1, tzinfo=UTC), **kwargs)

    return _make
