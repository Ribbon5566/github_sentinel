from __future__ import annotations

from datetime import UTC, datetime

import pytest

from github_sentinel.core.config import Paths
from github_sentinel.core.models import RepoState
from github_sentinel.core.storage import (
    JsonStorage,
    StorageError,
    file_lock,
)


def test_add_list_remove(data_paths: Paths, subscription_factory):
    storage = JsonStorage(data_paths)
    storage.ensure_layout()
    subscription = subscription_factory()

    with file_lock(data_paths.lock_file):
        storage.add_subscription(subscription)

    loaded = storage.load_subscriptions()
    assert list(loaded.repos) == ["pallets/flask"]
    assert loaded.repos["pallets/flask"].watch.releases is True

    with pytest.raises(StorageError):
        storage.add_subscription(subscription)

    with file_lock(data_paths.lock_file):
        assert storage.remove_subscription("pallets/flask") is True
        assert storage.remove_subscription("pallets/flask") is False
    assert storage.load_subscriptions().repos == {}


def test_state_roundtrip(data_paths: Paths):
    storage = JsonStorage(data_paths)
    storage.ensure_layout()
    state = storage.load_state()
    state.repos["pallets/flask"] = RepoState(
        last_fetched_at=datetime(2026, 12, 5, 8, 0, tzinfo=UTC),
        last_success_at=datetime(2026, 12, 5, 8, 0, tzinfo=UTC),
        consecutive_failures=2,
    )
    storage.save_state(state)

    loaded = storage.load_state()
    repo_state = loaded.repos["pallets/flask"]
    assert repo_state.consecutive_failures == 2
    assert repo_state.last_fetched_at == datetime(2026, 12, 5, 8, 0, tzinfo=UTC)


def test_corrupt_json_is_backed_up(data_paths: Paths):
    data_paths.data_dir.mkdir(parents=True, exist_ok=True)
    data_paths.subscriptions.write_text("{not-json", encoding="utf-8")

    with pytest.raises(StorageError):
        JsonStorage(data_paths).load_subscriptions()

    backup = data_paths.subscriptions.with_name("subscriptions.json.bak")
    assert backup.exists()
    assert backup.read_text(encoding="utf-8") == "{not-json"
