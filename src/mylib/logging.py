import asyncio
import logging
import os
import pprint
import sys
import textwrap
import threading
import types
from pathlib import Path
from types import TracebackType
from typing import Any, Literal, Protocol, Union, cast, get_args, get_origin, overload

from icecream import colorize
from icecream import ic as _ic
from pydantic import BaseModel, ValidationError
from pydantic_settings import CLI_SUPPRESS
from pygments import highlight
from pygments.formatters import TerminalFormatter
from pygments.lexers import PythonTracebackLexer

__all__ = [
    "LogLevel",
    "Logger",
    "get_logger",
]

_ACTIVE_LOGGERS: list[Logger] = []  # for logging_redirect_tqdm

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


class _TypedIC(Protocol):
    # fmt: off
    @overload
    def __call__(self) -> None: ...
    @overload
    def __call__[T1](self, arg1: T1) -> T1: ...
    @overload
    def __call__[T1, T2](self, arg1: T1, arg2: T2) -> tuple[T1, T2]: ...
    @overload
    def __call__[T1, T2, T3](self, arg1: T1, arg2: T2, arg3: T3) -> tuple[T1, T2, T3]: ...
    @overload
    def __call__[T1, T2, T3, T4](self, arg1: T1, arg2: T2, arg3: T3, arg4: T4) -> tuple[T1, T2, T3, T4]: ...
    @overload
    def __call__[T1, T2, T3, T4, T5](self, arg1: T1, arg2: T2, arg3: T3, arg4: T4, arg5: T5) -> tuple[T1, T2, T3, T4, T5]: ...
    @overload
    def __call__[T1, T2, T3, T4, T5, T6](self, arg1: T1, arg2: T2, arg3: T3, arg4: T4, arg5: T5, arg6: T6) -> tuple[T1, T2, T3, T4, T5, T6]: ...
    @overload
    def __call__(self, *args: Any) -> Any: ...
    # fmt: on

    def enable(self) -> None: ...
    def disable(self) -> None: ...


class Logger(logging.Logger):
    ic: _TypedIC = staticmethod(cast(_TypedIC, _ic))  # type: ignore[assignment]

    def setLevel(self, level: int | str) -> None:
        super().setLevel(level)
        if self.isEnabledFor(logging.DEBUG):
            self.ic.enable()
        else:
            self.ic.disable()


# region formatting helpers

_LEVEL_COLORS = {
    logging.DEBUG: "\033[36m",  # Cyan
    logging.INFO: "\033[32m",  # Green
    logging.WARNING: "\033[33m",  # Yellow
    logging.ERROR: "\033[31m",  # Red
    logging.CRITICAL: "\033[1;31m",  # Bold Red
}
_DIM = "\033[2m"
_RESET = "\033[0m"


def _supports_color() -> bool:
    return sys.stderr.isatty() and "NO_COLOR" not in os.environ


def _format_annotation(tp: Any) -> str:
    if tp is None:
        return "Any"
    origin = get_origin(tp)
    if origin is Union or origin is types.UnionType:
        return " | ".join(_format_annotation(arg) for arg in get_args(tp))
    if origin is not None:
        args = ", ".join(_format_annotation(arg) for arg in get_args(tp))
        name = getattr(origin, "__name__", str(origin))
        return f"{name}[{args}]" if args else name
    if tp is type(None):
        return "None"
    return getattr(tp, "__name__", str(tp))


def _field_kind(model_cls: type[BaseModel] | None, loc: tuple[int | str, ...]) -> str:
    if model_cls is None or not loc:
        return ""
    field = model_cls.model_fields.get(str(loc[0]))
    if field is None:
        return ""

    type_str = _format_annotation(field.annotation)
    meta_names = {type(m).__name__ for m in field.metadata}
    meta_vals = {m for m in field.metadata if isinstance(m, str)}

    if "_CliImplicitFlag" in meta_names or "CliImplicitFlag" in meta_names:
        return f" (CliFlag: {type_str})"
    if "_CliPositionalArg" in meta_names or "CliPositionalArg" in meta_names:
        return f" (CliPositional: {type_str})"
    if (
        field.description == CLI_SUPPRESS
        or CLI_SUPPRESS in meta_vals
        or "_CliSuppress" in meta_names
        or "CliSuppress" in meta_names
    ):
        return f" (Env: {type_str})"

    return f" ({type_str})"


def _format_validation_error(exc: ValidationError, *, color: bool, indent_size: int = 4) -> str:
    prefix = " " * indent_size
    model_cls = getattr(exc, "_model_cls", None)
    lines = [f"{exc.error_count()} validation error(s) for {exc.title}:"]

    for err in exc.errors(include_url=False):
        loc_tuple = err["loc"]
        loc = ".".join(str(x) for x in loc_tuple) or "<root>"
        kind = _field_kind(model_cls, loc_tuple)
        msg = err["msg"]
        err_type = f"[{err['type']}]"

        if color:
            loc = f"\033[1m{loc}\033[0m"
            kind = f"\033[36m{kind}\033[0m" if kind else ""
            err_type = f"{_DIM}{err_type}{_RESET}"

        lines.append(f"{prefix}{loc}{kind}: {msg} {err_type}")

    return "\n".join(lines)


class _Formatter(logging.Formatter):
    def __init__(self, *, color: bool, indent_size: int) -> None:
        super().__init__()

        self.use_color = color
        self.indent_size = indent_size

    def format(self, record: logging.LogRecord) -> str:
        time = f"[{self.formatTime(record, '%X')}]"
        level = f"{record.levelname:<8}"
        indent = " " * (len(time) + 1 + len(level) + 1)
        result = (
            (
                # time
                f"{_DIM}{time}{_RESET}"
                # level
                f" {_LEVEL_COLORS.get(record.levelno, '')}{level}{_RESET}"
            )
            if self.use_color
            else f"{time} {level}"
        )

        body_parts: list[str] = []
        if msg := record.getMessage():
            body_parts.append(msg)

        if record.exc_info or record.exc_text:
            exc_val = record.exc_info[1] if record.exc_info else None
            if isinstance(exc_val, ValidationError):
                exc_text = _format_validation_error(
                    exc_val, color=self.use_color, indent_size=self.indent_size
                )
            else:
                exc_text = (
                    self.formatException(record.exc_info)
                    if record.exc_info
                    else record.exc_text or ""
                )
                if self.use_color:
                    exc_text = highlight(
                        exc_text, PythonTracebackLexer(), TerminalFormatter()
                    ).rstrip("\n")
            body_parts.append(exc_text)

        if body_parts:
            full_body = "\n".join(body_parts)
            result += f" {textwrap.indent(full_body, indent).removeprefix(indent)}"

        return result if self.use_color else result.replace("\n", "\r")


def _contains_model(obj: Any) -> bool:
    if isinstance(obj, BaseModel):
        return True
    if isinstance(obj, dict):
        return any(_contains_model(v) for v in obj.values())
    if isinstance(obj, (list, tuple, set, frozenset)):
        return any(_contains_model(x) for x in obj)
    return False


def _ic_arg_to_string(obj: Any, *, indent_size: int = 4) -> str:
    prefix = " " * indent_size

    if isinstance(obj, BaseModel):
        if not obj.__dict__:
            return f"{type(obj).__name__}()"
        fields = ",\n".join(
            f"{k}={_ic_arg_to_string(v, indent_size=indent_size)}" for k, v in obj.__dict__.items()
        )
        return f"{type(obj).__name__}(\n{textwrap.indent(fields, prefix)}\n)"

    if isinstance(obj, dict) and _contains_model(obj):
        if not obj:
            return "{}"
        items = ",\n".join(
            f"{k!r}: {_ic_arg_to_string(v, indent_size=indent_size)}" for k, v in obj.items()
        )
        return f"{{\n{textwrap.indent(items, prefix)}\n}}"

    if isinstance(obj, (list, tuple, set, frozenset)) and _contains_model(obj):
        open_b, close_b = (
            ("[", "]")
            if isinstance(obj, list)
            else ("(", ")")
            if isinstance(obj, tuple)
            else ("{", "}")
            if isinstance(obj, set)
            else ("frozenset({", "})")
        )
        items = ",\n".join(_ic_arg_to_string(x, indent_size=indent_size) for x in obj)
        if isinstance(obj, tuple) and len(obj) == 1:
            items += ","
        return f"{open_b}\n{textwrap.indent(items, prefix)}\n{close_b}"

    return pprint.pformat(obj, width=60, indent=indent_size, sort_dicts=False)


def _ic_reformat_header(header: str) -> str:
    filepath, sep, lineno = header.rpartition(":")
    if not sep:
        return header

    path = Path(filepath)
    try:
        return f"{path.relative_to(Path.cwd())}:{lineno}"
    except ValueError:
        return f"{path.name}:{lineno}"


def _ic_reformat(s: str, *, color: bool, indent_size: int = 4) -> str:
    if (parts := s.partition(" in "))[2]:
        header, _, rest = parts
        header = _ic_reformat_header(header)

        if (body := rest.partition("\n")[2]) or (body := rest.partition("- ")[2]):
            result = f"{header}\n{textwrap.indent(body, ' ' * indent_size)}"
        else:
            result = header
    else:
        result = s

    return colorize(result) if color else result


def _install_excepthook(log: Logger) -> None:
    def handle_exception(
        exc_type: type[BaseException],
        exc_value: BaseException,
        exc_traceback: TracebackType | None,
    ) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_traceback)
            return
        if isinstance(exc_value, ValidationError):
            log.error("", exc_info=(exc_type, exc_value, exc_traceback))
            return
        log.critical(
            "Uncaught exception",
            exc_info=(exc_type, exc_value, exc_traceback),
        )

    def handle_asyncio_exception(loop: asyncio.AbstractEventLoop, context: dict[str, Any]) -> None:
        exc = context.get("exception")
        if exc is not None:
            log.critical(
                context.get("message", "Uncaught asyncio exception"),
                exc_info=(type(exc), exc, exc.__traceback__),
            )
        else:
            log.critical(context.get("message", "Uncaught asyncio exception"))

    sys.excepthook = handle_exception
    threading.excepthook = lambda args: handle_exception(
        args.exc_type,
        args.exc_value or args.exc_type(),
        args.exc_traceback,
    )

    try:
        asyncio.get_running_loop().set_exception_handler(handle_asyncio_exception)
    except RuntimeError:
        pass

    orig_new_event_loop = asyncio.new_event_loop

    def patched_new_event_loop() -> asyncio.AbstractEventLoop:
        loop = orig_new_event_loop()
        loop.set_exception_handler(handle_asyncio_exception)
        return loop

    asyncio.new_event_loop = patched_new_event_loop


# endregion


def get_logger(
    level: LogLevel = "DEBUG",
    *,
    color: bool | None = None,
    indent_size: int = 4,
) -> Logger:
    color = _supports_color() if color is None else color

    log = Logger(__name__)
    log.setLevel(level)
    log.propagate = False

    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(_Formatter(color=color, indent_size=indent_size))
    log.addHandler(handler)

    # direct assignments over _ic.configureOutput because configureOutput may have wrong typing
    _ic.prefix = ""
    _ic.lineWrapWidth = 0
    _ic.includeContext = True
    _ic.contextAbsPath = True
    _ic.argToStringFunction = lambda obj: _ic_arg_to_string(obj, indent_size=indent_size)
    _ic.outputFunction = lambda s: log.debug(_ic_reformat(s, color=color, indent_size=indent_size))

    if log.isEnabledFor(logging.DEBUG):
        log.ic.enable()
    else:
        log.ic.disable()

    _ACTIVE_LOGGERS.clear()
    _ACTIVE_LOGGERS.append(log)

    _install_excepthook(log)

    return log
