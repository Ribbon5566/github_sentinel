from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class WatchOptions(StrictModel):
    commits: bool = True
    issues: bool = True
    pulls: bool = True
    releases: bool = True
    include_prerelease: bool = False
    ignore_authors: list[str] = Field(default_factory=list)
    label_allow: list[str] = Field(default_factory=list)


class RepoSubscription(StrictModel):
    repo: str
    enabled: bool = True
    tags: list[str] = Field(default_factory=list)
    watch: WatchOptions = Field(default_factory=WatchOptions)
    added_at: datetime
    notes: str | None = None

    @field_validator("repo")
    @classmethod
    def _validate_repo(cls, value: str) -> str:
        parts = value.split("/")
        if len(parts) != 2 or not all(parts):
            raise ValueError("repo 必须是 owner/name 格式")
        return value


class RepoUpdateBase(StrictModel):
    repo: str
    id: str
    url: str
    author: str
    created_at: datetime
    updated_at: datetime
    title: str
    body_excerpt: str = ""


class CommitUpdate(RepoUpdateBase):
    kind: Literal["commit"] = "commit"
    sha: str
    message_first_line: str
    verified: bool = False


class IssueUpdate(RepoUpdateBase):
    kind: Literal["issue"] = "issue"
    number: int
    state: str
    comments: int = 0
    labels: list[str] = Field(default_factory=list)


class PullRequestUpdate(RepoUpdateBase):
    kind: Literal["pull_request"] = "pull_request"
    number: int
    state: str
    merged: bool = False
    draft: bool = False
    base_ref: str = ""


class ReleaseUpdate(RepoUpdateBase):
    kind: Literal["release"] = "release"
    tag: str
    prerelease: bool = False
    published_at: datetime | None = None


RepoUpdate = Annotated[
    CommitUpdate | IssueUpdate | PullRequestUpdate | ReleaseUpdate,
    Field(discriminator="kind"),
]


class RepoDigest(StrictModel):
    repo: str
    counts: dict[str, int] = Field(default_factory=dict)
    updates: list[RepoUpdate] = Field(default_factory=list)
    error: str | None = None


class Report(StrictModel):
    date: date
    period_start: datetime
    period_end: datetime
    generated_at: datetime
    digests: list[RepoDigest] = Field(default_factory=list)
    totals: dict[str, int] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    summarizer: str = "template"


class RepoState(StrictModel):
    last_fetched_at: datetime | None = None
    last_success_at: datetime | None = None
    last_error: str | None = None
    consecutive_failures: int = 0


class SubscriptionsFile(StrictModel):
    schema_version: int = 1
    repos: dict[str, RepoSubscription] = Field(default_factory=dict)


class StateFile(StrictModel):
    schema_version: int = 1
    repos: dict[str, RepoState] = Field(default_factory=dict)
