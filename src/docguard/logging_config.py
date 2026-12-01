"""Application logging setup shared by the API and background task workflow."""

from __future__ import annotations

import logging
from logging.handlers import TimedRotatingFileHandler

from docguard.settings import Settings


class ExcludeTaskListAccessLogFilter(logging.Filter):
    """Suppress the dashboard's high-frequency task-list polling access log."""

    # 从 Uvicorn 访问日志中过滤频繁的任务列表轮询请求。
    def filter(self, record: logging.LogRecord) -> bool:
        """Keep all access logs except GET requests for the task collection endpoint."""
        if record.name != "uvicorn.access" or len(record.args) < 3:
            return True

        method = record.args[1]
        path = record.args[2]
        return not (
            method == "GET"
            and isinstance(path, str)
            and path.partition("?")[0] == "/api/v1/tasks"
        )


# 为访问日志配置任务轮询过滤器。
def _configure_access_log_filters() -> None:
    access_logger = logging.getLogger("uvicorn.access")
    if not any(isinstance(log_filter, ExcludeTaskListAccessLogFilter) for log_filter in access_logger.filters):
        access_logger.addFilter(ExcludeTaskListAccessLogFilter())


# 根据环境配置初始化应用日志。
def configure_logging(settings: Settings | None = None) -> None:
    """Emit DocGuard logs to the process console and a rotating UTF-8 log file."""
    _configure_access_log_filters()
    logger = logging.getLogger("docguard")
    settings = settings or Settings.from_environment()
    level_name = settings.log_level.upper()
    level = getattr(logging, level_name, logging.INFO)
    logger.setLevel(level)

    if logger.handlers:
        return

    formatter = logging.Formatter(
        "%(asctime)s %(levelname)s %(name)s %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S%z",
    )
    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    logger.addHandler(console_handler)

    log_path = settings.log_file
    try:
        retention_days = settings.log_retention_days
    except ValueError:
        retention_days = 14
        logger.warning("Invalid DOCGUARD_LOG_RETENTION_DAYS; using 14 days")
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = TimedRotatingFileHandler(
            log_path,
            when="midnight",
            backupCount=max(retention_days, 0),
            encoding="utf-8",
        )
    except OSError as exc:
        logger.warning("Unable to enable file logging at %s: %s", log_path, exc)
    else:
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)

    logger.propagate = False
