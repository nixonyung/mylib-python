import sys

from devtools import PrettyFormat

from ._logger import Logger, LogLevel

__all__ = [
    "LogLevel",
    "Logger",
    "get_logger",
]

_log = Logger(__package__ or __name__)


def get_logger(
    level: LogLevel = "DEBUG",
    *,
    log_uncaught_exceptions: bool = True,
    color: bool | None = None,
    json_logs: bool | None = None,
    indent_size: int = 4,
    width: int = 80,
) -> Logger:
    is_tty = bool(sys.stderr.isatty())
    json_logs = json_logs if json_logs is not None else not is_tty
    color = color if color is not None else is_tty and not json_logs

    _log._configure(
        level=level,
        log_uncaught_exceptions=log_uncaught_exceptions,
        color=color,
        json_logs=json_logs,
        indent_size=indent_size,
        width=width,
    )

    return _log
