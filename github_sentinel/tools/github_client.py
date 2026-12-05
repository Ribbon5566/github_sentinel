from __future__ import annotations

import json
import re
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

import httpx

from github_sentinel.core.config import AppConfig
from github_sentinel.core.models import (
    CommitUpdate,
    IssueUpdate,
    PullRequestUpdate,
    ReleaseUpdate,
    RepoSubscription,
    RepoUpdate,
    WatchOptions,
)
from github_sentinel.utils.logger import get_logger
from github_sentinel.utils.timeutil import parse_dt, to_iso, utcnow

logger = get_logger("github")

BODY_EXCERPT_LIMIT = 500
_LINK_NEXT_RE = re.compile(r'<([^>]+)>;\s*rel="next"')


class GitHubError(Exception):
    pass


class RateLimitError(GitHubError):
    pass


class Fetcher(Protocol):
    def fetch_updates(
        self, subscription: RepoSubscription, since: datetime
    ) -> list[RepoUpdate]: ...

    def close(self) -> None: ...


def _excerpt(text: str | None, limit: int = BODY_EXCERPT_LIMIT) -> str:
    if not text:
        return ""
    compact = " ".join(text.split())
    return compact if len(compact) <= limit else compact[:limit] + "…"


def _next_link(link_header: str | None) -> str | None:
    if not link_header:
        return None
    match = _LINK_NEXT_RE.search(link_header)
    return match.group(1) if match else None


def parse_commit(repo: str, item: dict[str, Any]) -> CommitUpdate:
    commit = item.get("commit") or {}
    commit_author = commit.get("author") or {}
    timestamp = (
        parse_dt(commit_author.get("date"))
        or parse_dt((item.get("committer") or {}).get("date"))
        or utcnow()
    )
    message = commit.get("message") or ""
    first_line = message.splitlines()[0] if message else ""
    return CommitUpdate(
        repo=repo,
        id=item.get("sha") or "",
        url=item.get("html_url") or "",
        author=(item.get("author") or {}).get("login") or commit_author.get("name") or "unknown",
        created_at=timestamp,
        updated_at=timestamp,
        title=first_line,
        body_excerpt=_excerpt(message),
        sha=item.get("sha") or "",
        message_first_line=first_line,
        verified=bool((commit.get("verification") or {}).get("verified")),
    )


def parse_issue(repo: str, item: dict[str, Any]) -> IssueUpdate:
    created = parse_dt(item.get("created_at")) or utcnow()
    updated = parse_dt(item.get("updated_at")) or created
    labels = [label["name"] for label in item.get("labels") or [] if label.get("name")]
    return IssueUpdate(
        repo=repo,
        id=str(item.get("id") or item.get("number")),
        url=item.get("html_url") or "",
        author=(item.get("user") or {}).get("login") or "unknown",
        created_at=created,
        updated_at=updated,
        title=item.get("title") or "",
        body_excerpt=_excerpt(item.get("body")),
        number=int(item.get("number") or 0),
        state=item.get("state") or "unknown",
        comments=int(item.get("comments") or 0),
        labels=labels,
    )


def parse_pull_request(repo: str, item: dict[str, Any]) -> PullRequestUpdate:
    created = parse_dt(item.get("created_at")) or utcnow()
    updated = parse_dt(item.get("updated_at")) or created
    return PullRequestUpdate(
        repo=repo,
        id=str(item.get("id") or item.get("number")),
        url=item.get("html_url") or "",
        author=(item.get("user") or {}).get("login") or "unknown",
        created_at=created,
        updated_at=updated,
        title=item.get("title") or "",
        body_excerpt=_excerpt(item.get("body")),
        number=int(item.get("number") or 0),
        state=item.get("state") or "unknown",
        merged=bool(item.get("merged_at")),
        draft=bool(item.get("draft")),
        base_ref=((item.get("base") or {}).get("ref")) or "",
    )


def parse_release(repo: str, item: dict[str, Any]) -> ReleaseUpdate:
    published = parse_dt(item.get("published_at")) or parse_dt(item.get("created_at")) or utcnow()
    return ReleaseUpdate(
        repo=repo,
        id=str(item.get("id") or item.get("tag_name")),
        url=item.get("html_url") or "",
        author=(item.get("author") or {}).get("login") or "unknown",
        created_at=parse_dt(item.get("created_at")) or published,
        updated_at=published,
        title=item.get("name") or item.get("tag_name") or "",
        body_excerpt=_excerpt(item.get("body")),
        tag=item.get("tag_name") or "",
        prerelease=bool(item.get("prerelease")),
        published_at=published,
    )


def apply_filters(updates: list[RepoUpdate], watch: WatchOptions) -> list[RepoUpdate]:
    ignored = {author.lower() for author in watch.ignore_authors}
    allowed = {label.lower() for label in watch.label_allow}
    result: list[RepoUpdate] = []
    for update in updates:
        if update.author.lower() in ignored:
            continue
        if allowed and isinstance(update, (IssueUpdate, PullRequestUpdate)):
            labels = {label.lower() for label in update.labels}
            if not labels & allowed:
                continue
        result.append(update)
    return result


class GitHubClient:
    def __init__(
        self,
        *,
        base_url: str = "https://api.github.com",
        token: str | None = None,
        max_pages: int = 3,
        timeout: float = 15.0,
        transport: httpx.BaseTransport | None = None,
    ):
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "github-sentinel",
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self._max_pages = max_pages
        self._client = httpx.Client(
            base_url=base_url.rstrip("/"),
            headers=headers,
            timeout=httpx.Timeout(timeout, connect=5.0),
            transport=transport,
            follow_redirects=True,
        )

    def __enter__(self) -> GitHubClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    def fetch_updates(self, subscription: RepoSubscription, since: datetime) -> list[RepoUpdate]:
        repo = subscription.repo
        watch = subscription.watch
        updates: list[RepoUpdate] = []
        if watch.commits:
            updates.extend(self._commits(repo, since))
        if watch.issues:
            updates.extend(self._issues(repo, since))
        if watch.pulls:
            updates.extend(self._pulls(repo, since))
        if watch.releases:
            updates.extend(self._releases(repo, since, watch.include_prerelease))
        return apply_filters(updates, watch)

    def _commits(self, repo: str, since: datetime) -> list[CommitUpdate]:
        updates: list[CommitUpdate] = []
        params = {"since": to_iso(since), "per_page": 100}
        for page in self._iter_pages(f"/repos/{repo}/commits", params):
            for item in page:
                update = parse_commit(repo, item)
                if update.updated_at >= since:
                    updates.append(update)
        return updates

    def _issues(self, repo: str, since: datetime) -> list[IssueUpdate]:
        updates: list[IssueUpdate] = []
        params = {"since": to_iso(since), "state": "all", "per_page": 100}
        for page in self._iter_pages(f"/repos/{repo}/issues", params):
            for item in page:
                # issues 端点会混入 PR，必须剔除
                if "pull_request" in item:
                    continue
                update = parse_issue(repo, item)
                if update.updated_at >= since:
                    updates.append(update)
        return updates

    def _pulls(self, repo: str, since: datetime) -> list[PullRequestUpdate]:
        updates: list[PullRequestUpdate] = []
        params = {
            "state": "all",
            "sort": "updated",
            "direction": "desc",
            "per_page": 100,
        }
        for page in self._iter_pages(f"/repos/{repo}/pulls", params):
            for item in page:
                update = parse_pull_request(repo, item)
                if update.updated_at < since:
                    return updates
                updates.append(update)
        return updates

    def _releases(
        self, repo: str, since: datetime, include_prerelease: bool
    ) -> list[ReleaseUpdate]:
        updates: list[ReleaseUpdate] = []
        for page in self._iter_pages(f"/repos/{repo}/releases", {"per_page": 30}):
            for item in page:
                published = parse_dt(item.get("published_at")) or parse_dt(item.get("created_at"))
                if published is None or published < since:
                    return updates
                if item.get("prerelease") and not include_prerelease:
                    continue
                updates.append(parse_release(repo, item))
        return updates

    def _iter_pages(self, path: str, params: dict[str, Any]) -> Iterator[list[dict[str, Any]]]:
        url: str | None = path
        page_index = 0
        while url is not None and page_index < self._max_pages:
            try:
                response = self._client.get(url, params=params if page_index == 0 else None)
            except httpx.HTTPError as exc:
                raise GitHubError(f"请求 GitHub 失败: {exc}") from exc
            self._raise_for_error(response)
            try:
                payload = response.json()
            except ValueError as exc:
                raise GitHubError(f"GitHub 响应不是合法 JSON: {url}") from exc
            if not isinstance(payload, list):
                raise GitHubError(f"GitHub 响应格式异常: {url}")
            yield payload
            url = _next_link(response.headers.get("link"))
            page_index += 1

    def _raise_for_error(self, response: httpx.Response) -> None:
        if response.status_code < 400:
            return
        if response.status_code == 429 or (
            response.status_code == 403 and response.headers.get("x-ratelimit-remaining") == "0"
        ):
            reset = response.headers.get("x-ratelimit-reset")
            hint = f"，重置时间戳 {reset}" if reset else ""
            raise RateLimitError(
                f"GitHub API 限流（HTTP {response.status_code}）{hint}；建议配置 GITHUB_TOKEN"
            )
        if response.status_code == 404:
            raise GitHubError(f"仓库或资源不存在（404）: {response.request.url}")
        raise GitHubError(f"GitHub API 返回 {response.status_code}: {response.text[:200]}")


class FixtureGitHubClient:
    """从本地 fixture 目录读取 GitHub API 响应，用于离线演示与测试。"""

    def __init__(self, fixture_dir: str | Path):
        self.fixture_dir = Path(fixture_dir)

    def close(self) -> None:
        return None

    def fetch_updates(self, subscription: RepoSubscription, since: datetime) -> list[RepoUpdate]:
        repo = subscription.repo
        watch = subscription.watch
        folder = self.fixture_dir / repo.replace("/", "__")
        if not folder.is_dir():
            raise GitHubError(f"fixture 目录不存在: {folder}")

        updates: list[RepoUpdate] = []
        if watch.commits:
            updates.extend(
                parse_commit(repo, item) for item in _load_fixture(folder / "commits.json")
            )
        if watch.issues:
            updates.extend(
                parse_issue(repo, item)
                for item in _load_fixture(folder / "issues.json")
                if "pull_request" not in item
            )
        if watch.pulls:
            updates.extend(
                parse_pull_request(repo, item) for item in _load_fixture(folder / "pulls.json")
            )
        if watch.releases:
            updates.extend(
                parse_release(repo, item)
                for item in _load_fixture(folder / "releases.json")
                if watch.include_prerelease or not item.get("prerelease")
            )

        updates = [update for update in updates if update.updated_at >= since]
        updates.sort(key=lambda update: update.updated_at, reverse=True)
        return apply_filters(updates, watch)


def _load_fixture(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise GitHubError(f"fixture 解析失败: {path}: {exc}") from exc
    if not isinstance(payload, list):
        raise GitHubError(f"fixture 格式应为数组: {path}")
    return payload


def build_fetcher(config: AppConfig, *, source: str | None = None) -> Fetcher:
    mode = source or config.github.source
    if mode == "fixture":
        return FixtureGitHubClient(config.github.fixture_dir)
    token = config.github_token
    if token is None:
        logger.warning("未配置 GITHUB_TOKEN，使用未认证限流（60 次/小时）")
    return GitHubClient(
        base_url=config.github.base_url,
        token=token,
        max_pages=config.github.max_pages,
    )
