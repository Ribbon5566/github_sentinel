from __future__ import annotations

import json
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from github_sentinel.core.models import PullRequestUpdate, RepoSubscription, WatchOptions
from github_sentinel.tools.github_client import (
    GitHubClient,
    RateLimitError,
)

FIXTURES = Path(__file__).parent / "fixtures" / "pallets__flask"
SINCE = datetime(2026, 12, 1, tzinfo=UTC)


def _payload(name: str) -> list[dict]:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def _subscription(**watch: object) -> RepoSubscription:
    return RepoSubscription(
        repo="pallets/flask",
        added_at=datetime(2026, 12, 1, tzinfo=UTC),
        watch=WatchOptions(**watch),
    )


def _handler(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    for suffix, name in (
        ("/commits", "commits"),
        ("/issues", "issues"),
        ("/pulls", "pulls"),
        ("/releases", "releases"),
    ):
        if path.endswith(suffix):
            return httpx.Response(200, json=_payload(name))
    return httpx.Response(404)


def test_fetch_updates_parses_all_kinds():
    client = GitHubClient(transport=httpx.MockTransport(_handler))
    try:
        updates = client.fetch_updates(_subscription(), SINCE)
    finally:
        client.close()

    kinds = Counter(update.kind for update in updates)
    assert kinds == {
        "commit": 2,
        "issue": 1,
        "pull_request": 1,
        "release": 1,
    }
    # issues 端点里的 PR 必须被剔除
    issue_numbers = {u.number for u in updates if u.kind == "issue"}
    assert 502 not in issue_numbers
    # 预发布版本默认不包含
    release_tags = {u.tag for u in updates if u.kind == "release"}
    assert release_tags == {"3.1.0"}
    pull = next(u for u in updates if isinstance(u, PullRequestUpdate))
    assert pull.merged is True


def test_include_prerelease_and_ignore_author():
    client = GitHubClient(transport=httpx.MockTransport(_handler))
    try:
        updates = client.fetch_updates(
            _subscription(include_prerelease=True, ignore_authors=["Alice"]),
            SINCE,
        )
    finally:
        client.close()

    release_tags = {u.tag for u in updates if u.kind == "release"}
    assert release_tags == {"3.1.0", "3.2.0rc1"}
    assert all(u.author != "Alice" for u in updates)


def test_rate_limit_raises():
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            403,
            headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1765000000"},
            json={"message": "API rate limit exceeded"},
        )

    client = GitHubClient(transport=httpx.MockTransport(handler))
    try:
        with pytest.raises(RateLimitError):
            client.fetch_updates(_subscription(), SINCE)
    finally:
        client.close()


def test_pulls_stop_paging_when_older_than_since():
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(
            200,
            headers={
                "link": '<https://api.github.com/repos/pallets/flask/pulls?page=2>; rel="next"'
            },
            json=_payload("pulls"),
        )

    client = GitHubClient(transport=httpx.MockTransport(handler))
    subscription = _subscription(commits=False, issues=False, releases=False)
    try:
        updates = client.fetch_updates(subscription, SINCE)
    finally:
        client.close()

    assert len(calls) == 1
    assert [u.number for u in updates] == [502]
