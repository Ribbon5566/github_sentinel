from __future__ import annotations

import json
import os
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TypeVar

from github_sentinel.core.config import Paths
from github_sentinel.core.models import (
    RepoSubscription,
    StateFile,
    SubscriptionsFile,
)

ModelT = TypeVar("ModelT", StateFile, SubscriptionsFile)

LOCK_STALE_SECONDS = 3600


class StorageError(Exception):
    pass


class LockTimeoutError(StorageError):
    pass


@contextmanager
def file_lock(lock_path: Path, timeout: float = 60.0) -> Iterator[None]:
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + timeout
    fd: int | None = None
    while fd is None:
        try:
            fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                if time.time() - lock_path.stat().st_mtime > LOCK_STALE_SECONDS:
                    lock_path.unlink(missing_ok=True)
                    continue
            except FileNotFoundError:
                continue
            if time.monotonic() >= deadline:
                raise LockTimeoutError(
                    f"获取锁超时：{lock_path}（可能有其他 sentinel 进程正在运行）"
                ) from None
            time.sleep(0.2)
    try:
        os.write(fd, str(os.getpid()).encode())
        yield
    finally:
        os.close(fd)
        lock_path.unlink(missing_ok=True)


def atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


class JsonStorage:
    def __init__(self, paths: Paths):
        self.paths = paths

    def ensure_layout(self) -> None:
        self.paths.data_dir.mkdir(parents=True, exist_ok=True)
        self.paths.reports_dir.mkdir(parents=True, exist_ok=True)

    def load_subscriptions(self) -> SubscriptionsFile:
        return self._load(self.paths.subscriptions, SubscriptionsFile)

    def save_subscriptions(self, data: SubscriptionsFile) -> None:
        self._save(self.paths.subscriptions, data)

    def load_state(self) -> StateFile:
        return self._load(self.paths.state, StateFile)

    def save_state(self, data: StateFile) -> None:
        self._save(self.paths.state, data)

    def get_subscription(self, repo: str) -> RepoSubscription | None:
        return self.load_subscriptions().repos.get(repo)

    def add_subscription(self, subscription: RepoSubscription) -> None:
        data = self.load_subscriptions()
        if subscription.repo in data.repos:
            raise StorageError(f"已订阅 {subscription.repo}")
        data.repos[subscription.repo] = subscription
        self.save_subscriptions(data)

    def remove_subscription(self, repo: str) -> bool:
        data = self.load_subscriptions()
        if repo not in data.repos:
            return False
        del data.repos[repo]
        self.save_subscriptions(data)
        return True

    def _load(self, path: Path, model: type[ModelT]) -> ModelT:
        if not path.exists():
            return model()
        text = path.read_text(encoding="utf-8")
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            backup = path.with_name(path.name + ".bak")
            backup.write_text(text, encoding="utf-8")
            raise StorageError(f"无法解析 {path}，原始内容已备份到 {backup}: {exc}") from exc
        try:
            return model.model_validate(payload)
        except ValueError as exc:
            raise StorageError(f"{path} 内容不合法: {exc}") from exc

    def _save(self, path: Path, data: ModelT) -> None:
        payload = json.dumps(data.model_dump(mode="json"), ensure_ascii=False, indent=2)
        atomic_write_text(path, payload + "\n")
