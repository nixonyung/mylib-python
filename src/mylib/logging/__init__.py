import sys

from ._ansi import ANSI
from ._inspect import get_callarg_sources, get_caller_lineinfo, get_caller_source
from ._logger import Logger, LogLevel

__all__ = [
    "ANSI",
    "LogLevel",
    "Logger",
    "get_callarg_sources",
    "get_caller_lineinfo",
    "get_caller_source",
    "get_logger",
]

_log = Logger(__package__ or __name__)


def get_logger(
    level: LogLevel = "DEBUG",
    *,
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
        color=color,
        json_logs=json_logs,
        indent_size=indent_size,
        width=width,
    )

    return _log
