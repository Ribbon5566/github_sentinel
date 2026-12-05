from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import yaml
from pydantic import Field

from github_sentinel.core.models import StrictModel

DEFAULT_CONFIG_FILENAME = "config.yaml"


class ConfigError(Exception):
    pass


class GithubConfig(StrictModel):
    token_env: str = "GITHUB_TOKEN"
    base_url: str = "https://api.github.com"
    lookback_days: int = 3
    max_pages: int = 3
    source: Literal["api", "fixture"] = "api"
    fixture_dir: str = "tests/fixtures"


class StorageConfig(StrictModel):
    data_dir: str = "./data"


class ConsoleChannelConfig(StrictModel):
    enabled: bool = True


class SmtpChannelConfig(StrictModel):
    enabled: bool = False
    host: str = "smtp.example.com"
    port: int = 587
    username: str = ""
    password_env: str = "SENTINEL_SMTP_PASSWORD"
    sender: str = ""
    recipients: list[str] = Field(default_factory=list)
    use_starttls: bool = True


class NotificationConfig(StrictModel):
    console: ConsoleChannelConfig = Field(default_factory=ConsoleChannelConfig)
    smtp: SmtpChannelConfig = Field(default_factory=SmtpChannelConfig)


class ReportConfig(StrictModel):
    language: str = "zh"


class ScheduleConfig(StrictModel):
    mode: Literal["cron", "interval"] = "cron"
    cron: str = "0 8 * * *"
    interval_hours: int = 24
    timezone: str = "Asia/Shanghai"


class AppConfig(StrictModel):
    github: GithubConfig = Field(default_factory=GithubConfig)
    storage: StorageConfig = Field(default_factory=StorageConfig)
    notification: NotificationConfig = Field(default_factory=NotificationConfig)
    report: ReportConfig = Field(default_factory=ReportConfig)
    schedule: ScheduleConfig = Field(default_factory=ScheduleConfig)

    @property
    def github_token(self) -> str | None:
        return os.getenv(self.github.token_env) or None

    @property
    def smtp_password(self) -> str | None:
        return os.getenv(self.notification.smtp.password_env) or None


@dataclass(frozen=True)
class Paths:
    data_dir: Path
    subscriptions: Path
    state: Path
    reports_dir: Path
    log_file: Path
    lock_file: Path


def load_config(config_path: Path | None = None) -> AppConfig:
    path = config_path or Path(os.getenv("SENTINEL_CONFIG", DEFAULT_CONFIG_FILENAME))
    if not path.exists():
        raise ConfigError(f"配置文件不存在: {path}，请先执行 `sentinel init`")
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise ConfigError(f"配置文件解析失败: {path}: {exc}") from exc
    try:
        return AppConfig.model_validate(raw)
    except ValueError as exc:
        raise ConfigError(f"配置项不合法: {exc}") from exc


def resolve_paths(config: AppConfig, config_path: Path) -> Paths:
    base = config_path.parent.resolve()
    data_dir = Path(config.storage.data_dir)
    if not data_dir.is_absolute():
        data_dir = (base / data_dir).resolve()
    return Paths(
        data_dir=data_dir,
        subscriptions=data_dir / "subscriptions.json",
        state=data_dir / "state.json",
        reports_dir=data_dir / "reports",
        log_file=data_dir / "sentinel.log",
        lock_file=data_dir / ".lock",
    )


DEFAULT_CONFIG_YAML = """\
github:
  token_env: GITHUB_TOKEN
  base_url: https://api.github.com
  lookback_days: 3
  max_pages: 3
  source: api
  fixture_dir: tests/fixtures

storage:
  data_dir: ./data

notification:
  console:
    enabled: true
  smtp:
    enabled: false
    host: smtp.example.com
    port: 587
    username: ""
    password_env: SENTINEL_SMTP_PASSWORD
    sender: ""
    recipients: []
    use_starttls: true

report:
  language: zh

schedule:
  mode: cron
  cron: "0 8 * * *"
  interval_hours: 24
  timezone: Asia/Shanghai
"""

DEFAULT_ENV = """\
# GitHub 个人访问令牌（可选，未配置时为未认证限流 60 次/小时）
GITHUB_TOKEN=

# SMTP 邮箱密码/授权码（仅在 notification.smtp.enabled=true 时使用）
SENTINEL_SMTP_PASSWORD=
"""


def config_to_yaml(config: AppConfig) -> str:
    return yaml.safe_dump(
        config.model_dump(mode="json"), allow_unicode=True, sort_keys=False
    ).rstrip()


def config_display(config: AppConfig, *, reveal: bool = False) -> str:
    data = config.model_dump(mode="json")
    token = config.github_token
    data["github"]["token"] = token if reveal else ("***" if token else "<未设置>")
    password = config.smtp_password
    data["notification"]["smtp"]["password"] = (
        password if reveal else ("***" if password else "<未设置>")
    )
    return yaml.safe_dump(data, allow_unicode=True, sort_keys=False).rstrip()
