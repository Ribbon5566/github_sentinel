from __future__ import annotations

import signal
from collections.abc import Callable

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from github_sentinel.core.config import AppConfig
from github_sentinel.utils.logger import get_logger

logger = get_logger("scheduler")


def describe_schedule(config: AppConfig) -> str:
    schedule = config.schedule
    if schedule.mode == "cron":
        return f"cron 表达式 {schedule.cron}（时区 {schedule.timezone}）"
    return f"每 {schedule.interval_hours} 小时（时区 {schedule.timezone}）"


def build_scheduler(config: AppConfig, job: Callable[[], None]) -> BlockingScheduler:
    schedule = config.schedule
    scheduler = BlockingScheduler(timezone=schedule.timezone)
    if schedule.mode == "cron":
        trigger = CronTrigger.from_crontab(schedule.cron, timezone=schedule.timezone)
    else:
        trigger = IntervalTrigger(hours=schedule.interval_hours, timezone=schedule.timezone)
    scheduler.add_job(
        job,
        trigger,
        id="sentinel-fetch",
        name="抓取并生成报告",
        coalesce=True,
        max_instances=1,
        misfire_grace_time=3600,
    )
    return scheduler


def run_forever(scheduler: BlockingScheduler) -> None:
    def _shutdown(signum: int, _frame: object) -> None:
        logger.info("收到信号 %s，正在停止调度器...", signum)
        scheduler.shutdown(wait=False)

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, _shutdown)
        except (ValueError, OSError):
            pass

    logger.info("调度器已启动，按 Ctrl+C 停止")
    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        logger.info("调度器已停止")
