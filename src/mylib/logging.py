import asyncio
import logging
import reprlib
import sys
import textwrap
import threading
from collections.abc import Awaitable, Generator, Iterable, Iterator
from contextlib import AbstractContextManager, contextmanager, nullcontext
from datetime import UTC, datetime
from types import TracebackType
from typing import Any, Literal, overload

from devtools import PrettyFormat, debug, sformat
from pydantic import ValidationError
from pygments import highlight
from pygments.formatters import Terminal256Formatter
from pygments.lexers import PythonTracebackLexer
from tqdm import tqdm as _tqdm
from tqdm.contrib.logging import logging_redirect_tqdm

from .pydantic import format_json

__all__ = [
    "LogLevel",
    "Logger",
    "get_logger",
]

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]

_LEVEL_STYLES = {
    "DEBUG": "\033[1;36m",  # bold cyan
    "INFO": "\033[1;32m",  # bold green
    "WARNING": "\033[1;33m",  # bold yellow
    "ERROR": "\033[1;31m",  # bold red
    "CRITICAL": "\033[1;31m",  # bold red
}
_STANDARD_RECORD_KEYS = frozenset(logging.LogRecord("", 0, "", 0, "", (), None).__dict__) | {
    "message",
    "asctime",
}


class Logger(logging.Logger, logging.Formatter):
    _repr = reprlib.Repr(maxstring=40, maxother=40, maxlist=4, maxdict=3, maxtuple=4)

    def __init__(self, name: str) -> None:
        logging.Logger.__init__(self, name)
        logging.Formatter.__init__(self)
        self.disabled = True
        self.propagate = False

        self._color = False
        self._json_logs = False
        self._indent_size = 4
        self._pp = PrettyFormat(indent_step=4, width=80)
        self._redirect_depth = 0

        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(self)
        self.addHandler(handler)

    # region Formatter methods

    def formatException(
        self,
        ei: tuple[type[BaseException], BaseException, TracebackType | None]
        | tuple[None, None, None],
    ) -> str:
        tb = super().formatException(ei)
        if not self._color:
            return tb
        return highlight(tb, PythonTracebackLexer(), Terminal256Formatter()).rstrip("\n")

    def format(self, record: logging.LogRecord) -> str:
        ts = datetime.fromtimestamp(record.created)
        exc = record.exc_info[1] if record.exc_info else None
        # re-extract extra when called like `log.info("...", extra={...})`
        extra = {k: v for k, v in record.__dict__.items() if k not in _STANDARD_RECORD_KEYS}

        msg = record.getMessage()
        validation_errs: list[dict[str, Any]] | None = None
        if isinstance(exc, ValidationError):
            msg = f"ValidationError: {exc.title} ({exc.error_count()} error(s))"
            validation_errs = [
                {
                    # err["loc"] is empty for non-collection models and after-validators
                    "field": ".".join(str(x) for x in err["loc"]) or "<root>",
                    "message": err["msg"],
                    "type": err["type"],
                    **({"input": err["input"]} if "input" in err else {}),
                }
                for err in exc.errors(include_url=False)
            ]

        if self._json_logs:
            payload: dict[str, Any] = {
                "timestamp": ts.astimezone(tz=UTC).isoformat(),
                "level": record.levelname,
                "event": msg,
                **extra,
            }
            if validation_errs is not None:
                payload["validation_errors"] = validation_errs
            elif record.exc_info:
                payload["exception"] = self.formatException(record.exc_info)

            return format_json(payload, indent=None).decode()
        else:
            kv = " ".join(
                f"{sformat(k, sformat.cyan, apply=self._color)}={v!r}" for k, v in extra.items()
            )
            line = (
                f"{sformat(ts.strftime('%X'), sformat.dim, apply=self._color)}"
                f" [{
                    f'{lvl_style}{record.levelname}\033[0m'
                    if self._color and (lvl_style := _LEVEL_STYLES.get(record.levelname, ''))
                    else record.levelname
                }]"
                f" {msg}"
                f"{f' {kv}' if kv else ''}"
            )

            if validation_errs is not None:
                line = f"{line}\n{
                    textwrap.indent(
                        '\n'.join(
                            f'{sformat(e["field"], sformat.cyan, apply=self._color)}'
                            f': {e["message"]}'
                            f' {
                                sformat(
                                    f"({e['type']}, input={self._repr.repr(e['input'])})"
                                    if "input" in e
                                    else f"({e['type']})",
                                    sformat.dim,
                                    apply=self._color,
                                )
                            }'
                            for e in validation_errs
                        ),
                        ' ' * self._indent_size,
                    )
                }"
            elif record.exc_info:
                line = f"{line}\n{self.formatException(record.exc_info)}"

            return line

    # endregion

    # region inspect methods

    # fmt: off
    @overload
    def inspect(self) -> None: ...
    @overload
    def inspect[T1](self, arg1: T1, /) -> T1: ...
    @overload
    def inspect[T1, T2](self, arg1: T1, arg2: T2, /) -> tuple[T1, T2]: ...
    @overload
    def inspect[T1, T2, T3](self, arg1: T1, arg2: T2, arg3: T3, /) -> tuple[T1, T2, T3]: ...
    @overload
    def inspect[T1, T2, T3, T4](self, arg1: T1, arg2: T2, arg3: T3, arg4: T4, /) -> tuple[T1, T2, T3, T4]: ...
    @overload
    def inspect[T1, T2, T3, T4, T5](self, arg1: T1, arg2: T2, arg3: T3, arg4: T4, arg5: T5, /) -> tuple[T1, T2, T3, T4, T5]: ...
    @overload
    def inspect[T1, T2, T3, T4, T5, T6](self, arg1: T1, arg2: T2, arg3: T3, arg4: T4, arg5: T5, arg6: T6, /) -> tuple[T1, T2, T3, T4, T5, T6]: ...
    @overload
    def inspect(self, *args: Any) -> Any: ...
    # fmt: on

    def inspect(self, *args: Any) -> Any:
        if self.isEnabledFor(logging.DEBUG):
            out = debug.format(*args, frame_depth_=3)
            location = f"{out.filename}:{out.lineno}"

            if self._json_logs:
                self.debug(
                    location,
                    extra={
                        "inspect": {
                            arg.name or f"arg{i}": arg.value
                            for i, arg in enumerate(out.arguments, start=1)
                        }
                    },
                )
            else:
                header = sformat(location, sformat.dim, apply=self._color)
                self.debug(
                    f"{header}\n{
                        textwrap.indent(
                            '\n'.join(
                                f'{
                                    f"{sformat(arg.name, sformat.cyan, apply=self._color)}: "
                                    if arg.name
                                    else ""
                                }'
                                f'{self._pp(arg.value, highlight=self._color)}'
                                for arg in out.arguments
                            ),
                            ' ' * self._indent_size,
                        )
                    }"
                    if out.arguments
                    else header
                )

        return None if not args else args[0] if len(args) == 1 else args

    # endregion

    # region progress bar methods

    # fmt: off
    @overload
    def _pbar[T](self,
        iterable: Iterable[T], desc: str | None = None, *, total: float | None = None, **kwargs: Any
    ) -> AbstractContextManager[_tqdm[T]]: ...
    @overload
    def _pbar(self,
        iterable: None = None, desc: str | None = None, *, total: float | None = None, **kwargs: Any
    ) -> AbstractContextManager[_tqdm[None]]: ...
    # fmt: on

    @contextmanager
    def _pbar[T](
        self,
        iterable: Iterable[T] | None = None,
        desc: str | None = None,
        *,
        total: float | None = None,
        **kwargs: Any,
    ) -> Generator[_tqdm[Any]]:
        with logging_redirect_tqdm(loggers=[self]) if self._redirect_depth == 0 else nullcontext():
            self._redirect_depth += 1

            try:
                with _tqdm(
                    iterable,
                    desc=desc,
                    total=total,
                    **(
                        {
                            "bar_format": (
                                f"{sformat(datetime.now().strftime('%X'), sformat.dim, apply=self._color)}"
                                f" [{sformat('INFO', sformat.green, sformat.bold, apply=self._color)}]"
                                f" {sformat('{l_bar}{bar:24}{r_bar}', sformat.dim, apply=self._color)}"
                            ),
                            "disable": self._json_logs or not self.isEnabledFor(logging.INFO),
                        }
                        | kwargs
                    ),
                ) as pbar:
                    yield pbar
            finally:
                self._redirect_depth -= 1

    def progress[T](
        self,
        iterable: Iterable[T],
        desc: str | None = None,
        **kwargs: Any,
    ) -> Iterator[T]:
        with self._pbar(iterable, desc=desc, **kwargs) as pbar:
            yield from pbar

    @contextmanager
    def progress_bar(
        self,
        desc: str | None = None,
        total: float | None = None,
        **kwargs: Any,
    ) -> Generator[_tqdm[None]]:
        with self._pbar(desc=desc, total=total, **kwargs) as pbar:
            yield pbar

    # fmt: off
    @overload
    async def gather(self, *, progress_desc: str | None = None) -> list[Any]: ...
    @overload
    async def gather[T1](self, coro1: Awaitable[T1], /, *, progress_desc: str | None = None) -> tuple[T1]: ...
    @overload
    async def gather[T1, T2](self, coro1: Awaitable[T1], coro2: Awaitable[T2], /, *, progress_desc: str | None = None) -> tuple[T1, T2]: ...
    @overload
    async def gather[T1, T2, T3](self, coro1: Awaitable[T1], coro2: Awaitable[T2], coro3: Awaitable[T3], /, *, progress_desc: str | None = None) -> tuple[T1, T2, T3]: ...
    @overload
    async def gather[T1, T2, T3, T4](self, coro1: Awaitable[T1], coro2: Awaitable[T2], coro3: Awaitable[T3], coro4: Awaitable[T4], /, *, progress_desc: str | None = None) -> tuple[T1, T2, T3, T4]: ...
    @overload
    async def gather[T1, T2, T3, T4, T5](self, coro1: Awaitable[T1], coro2: Awaitable[T2], coro3: Awaitable[T3], coro4: Awaitable[T4], coro5: Awaitable[T5], /, *, progress_desc: str | None = None) -> tuple[T1, T2, T3, T4, T5]: ...
    @overload
    async def gather[T1, T2, T3, T4, T5, T6](self, coro1: Awaitable[T1], coro2: Awaitable[T2], coro3: Awaitable[T3], coro4: Awaitable[T4], coro5: Awaitable[T5], coro6: Awaitable[T6], /, *, progress_desc: str | None = None) -> tuple[T1, T2, T3, T4, T5, T6]: ...
    @overload
    async def gather[T](self, *coros: Awaitable[T], progress_desc: str | None = None) -> list[T]: ...
    # fmt: on

    async def gather[T](
        self,
        *coros: Awaitable[T],
        progress_desc: str | None = None,
    ) -> Any:
        if not coros:
            return []

        with (
            self._pbar(desc=progress_desc, total=len(coros))
            if progress_desc is not None
            else nullcontext()
        ) as pbar:

            async def run(coro: Awaitable[T]) -> T:
                try:
                    return await coro
                finally:
                    if pbar is not None:
                        pbar.update(1)

            async with asyncio.TaskGroup() as tg:
                tasks = [tg.create_task(run(c)) for c in coros]

        results = [t.result() for t in tasks]
        return tuple(results) if 1 <= len(results) <= 6 else results

    # endregion


_HOOKS_INSTALLED = False


def _log_uncaught_exceptions(log: Logger) -> None:
    global _HOOKS_INSTALLED
    if _HOOKS_INSTALLED:
        return
    _HOOKS_INSTALLED = True

    def handle_exception(
        exc_type: type[BaseException],
        exc_value: BaseException,
        exc_traceback: TracebackType | None,
    ) -> None:
        # ignore Ctrl-C interrupts (delegate to default Python handler)
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_traceback)
        # format Pydantic ValidationError without stack trace
        elif isinstance(exc_value, ValidationError):
            log.error("", exc_info=(exc_type, exc_value, exc_traceback))
        else:
            log.critical("Uncaught exception", exc_info=(exc_type, exc_value, exc_traceback))

    sys.excepthook = handle_exception
    threading.excepthook = lambda args: handle_exception(
        args.exc_type,
        args.exc_value or args.exc_type(),
        args.exc_traceback,
    )

    def handle_asyncio_exception(loop: asyncio.AbstractEventLoop, context: dict[str, Any]) -> None:
        if (exc := context.get("exception")) is not None:
            handle_exception(type(exc), exc, exc.__traceback__)
        else:
            log.critical(context.get("message", "Uncaught asyncio exception"))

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

    _log._color = color
    _log._json_logs = json_logs
    _log._indent_size = indent_size
    _log._pp = PrettyFormat(indent_step=indent_size, width=width)

    _log.disabled = False
    _log.setLevel(level)

    if log_uncaught_exceptions:
        _log_uncaught_exceptions(_log)

    return _log
