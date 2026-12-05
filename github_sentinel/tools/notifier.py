from __future__ import annotations

import smtplib
from email.message import EmailMessage
from typing import Protocol

from github_sentinel.core.config import AppConfig
from github_sentinel.utils.console_io import console, print_markdown
from github_sentinel.utils.logger import get_logger

logger = get_logger("notifier")


class NotifyError(Exception):
    pass


class Notifier(Protocol):
    name: str

    def send(self, subject: str, content: str) -> None: ...


class ConsoleNotifier:
    name = "console"

    def send(self, subject: str, content: str) -> None:
        console.rule(subject)
        print_markdown(content)


class SmtpNotifier:
    name = "smtp"

    def __init__(
        self,
        *,
        host: str,
        port: int,
        username: str,
        password: str | None,
        sender: str,
        recipients: list[str],
        use_starttls: bool = True,
    ):
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.sender = sender
        self.recipients = recipients
        self.use_starttls = use_starttls

    def send(self, subject: str, content: str) -> None:
        message = EmailMessage()
        message["Subject"] = subject
        message["From"] = self.sender
        message["To"] = ", ".join(self.recipients)
        message.set_content(content)
        with smtplib.SMTP(self.host, self.port, timeout=15) as smtp:
            if self.use_starttls:
                smtp.starttls()
            if self.username:
                smtp.login(self.username, self.password or "")
            smtp.send_message(message)


def build_notifiers(config: AppConfig) -> list[Notifier]:
    notifiers: list[Notifier] = []
    if config.notification.console.enabled:
        notifiers.append(ConsoleNotifier())

    smtp = config.notification.smtp
    if smtp.enabled:
        if not smtp.sender or not smtp.recipients:
            logger.warning("SMTP 渠道已启用，但 sender/recipients 未配置，已跳过")
        else:
            if smtp.username and not config.smtp_password:
                logger.warning("SMTP 用户名已配置但未设置密码环境变量 %s", smtp.password_env)
            notifiers.append(
                SmtpNotifier(
                    host=smtp.host,
                    port=smtp.port,
                    username=smtp.username,
                    password=config.smtp_password,
                    sender=smtp.sender,
                    recipients=smtp.recipients,
                    use_starttls=smtp.use_starttls,
                )
            )
    return notifiers


def build_channel(config: AppConfig, channel: str) -> Notifier:
    if channel == "console":
        return ConsoleNotifier()
    if channel == "smtp":
        smtp = config.notification.smtp
        if not smtp.sender or not smtp.recipients:
            raise NotifyError("SMTP 尚未配置 sender/recipients")
        if smtp.username and not config.smtp_password:
            raise NotifyError(f"未设置环境变量 {smtp.password_env}")
        return SmtpNotifier(
            host=smtp.host,
            port=smtp.port,
            username=smtp.username,
            password=config.smtp_password,
            sender=smtp.sender,
            recipients=smtp.recipients,
            use_starttls=smtp.use_starttls,
        )
    raise NotifyError(f"未知通知渠道: {channel}")
