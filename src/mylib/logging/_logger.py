import asyncio
import logging
import reprlib
import sys
import textwrap
import threading
from collections.abc import (
    AsyncGenerator,
    AsyncIterable,
    Awaitable,
    Iterable,
    Iterator,
    Sized,
)
from contextlib import nullcontext
from datetime import UTC, datetime
from types import TracebackType
from typing import Any, ClassVar, Literal, TypedDict, Unpack, overload, override

from devtools import PrettyFormat, debug, sformat
from pydantic import ValidationError
from pygments import highlight
from pygments.formatters import Terminal256Formatter
from pygments.lexers.python import PythonTracebackLexer

from ..pydantic import format_json
from ._progress_bar import (
    _ProgressBar,
    _ProgressScaleMode,
    _ProgressUnit,
)
from .ansi import ANSI_CLEAR_DOWN, ANSI_CURSOR_UP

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

_REPR = reprlib.Repr(maxstring=40, maxother=40, maxlist=4, maxdict=3, maxtuple=4)


class Logger(logging.Logger, logging.Formatter):
    _log_uncaught_exceptions_installed: ClassVar = False

    _color: bool
    _json_logs: bool
    _indent_size: int
    _pp: PrettyFormat

    def __init__(self, name: str) -> None:
        logging.Logger.__init__(self, name)
        logging.Formatter.__init__(self)
        self.disabled = True
        self.propagate = False

        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(self)
        self.addHandler(handler)

    def _configure(
        self,
        *,
        level: LogLevel,
        log_uncaught_exceptions: bool,
        color: bool,
        json_logs: bool,
        indent_size: int,
        width: int,
    ) -> None:
        self._color = color
        self._json_logs = json_logs
        self._indent_size = indent_size
        self._pp = PrettyFormat(indent_step=indent_size, width=width)

        self.disabled = False
        self.setLevel(level)

        if log_uncaught_exceptions:
            self._log_uncaught_exceptions()

    @override
    def callHandlers(self, record: logging.LogRecord) -> None:
        with _ProgressBar._lock:
            if n := len(_ProgressBar._active):
                # Wipe all active bars from top to bottom before emitting log record
                if n > 1:
                    sys.stderr.write(ANSI_CURSOR_UP.format(n - 1))
                sys.stderr.write(ANSI_CLEAR_DOWN)
                sys.stderr.flush()

            try:
                super().callHandlers(record)
            finally:
                if n:
                    # Re-render all active bars below the newly emitted log message
                    for i, bar in enumerate(_ProgressBar._active):
                        bar._render()
                        if i < n - 1:
                            sys.stderr.write("\n")
                    sys.stderr.flush()

    # region Formatter methods

    @override
    def formatException(
        self,
        ei: tuple[type[BaseException], BaseException, TracebackType | None]
        | tuple[None, None, None],
    ) -> str:
        tb = super().formatException(ei)
        if not self._color:
            return tb
        return highlight(tb, PythonTracebackLexer(), Terminal256Formatter()).rstrip("\n")

    @override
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
                                    f"({e['type']}, input={_REPR.repr(e['input'])})"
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

    class _ProgressBarOptions(TypedDict, total=False):
        # desc: str | None  # explicitly put as positional argument
        # total: float | None  # only make available in `progress_bar`
        # initial: float  # only make available in `progress_bar`
        unit: _ProgressUnit
        scale: _ProgressScaleMode | None
        smoothing: float
        mininterval: float
        # color: bool = False  # handled by Logger
        keep: bool
        disable: bool

    def _progress_disabled(self, disabled: bool | None) -> bool:
        return disabled or self._json_logs or not self.isEnabledFor(logging.INFO)

    @staticmethod
    def _infer_total(iterable: object) -> int | None:
        return len(iterable) if isinstance(iterable, Sized) else None

    def progress_bar(
        self,
        desc: str | None = None,
        total: float | None = None,
        *,
        initial: float = 0,
        **kwargs: Unpack[_ProgressBarOptions],
    ) -> _ProgressBar:
        kwargs["disable"] = self._progress_disabled(kwargs.get("disable"))

        return _ProgressBar(
            desc=desc,
            total=total,
            initial=initial,
            color=self._color,
            **kwargs,
        )

    def progress[T](
        self,
        iterable: Iterable[T],
        desc: str | None = None,
        **kwargs: Unpack[_ProgressBarOptions],
    ) -> Iterator[T]:
        with self.progress_bar(
            desc,
            total=self._infer_total(iterable),
            **kwargs,
        ) as pbar:
            for item in iterable:
                yield item

                pbar.update()

    async def aprogress[T](
        self,
        iterable: AsyncIterable[T],
        desc: str | None = None,
        **kwargs: Unpack[_ProgressBarOptions],
    ) -> AsyncGenerator[T]:
        with self.progress_bar(
            desc,
            total=self._infer_total(iterable),
            **kwargs,
        ) as pbar:
            async for item in iterable:
                yield item

                pbar.update()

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
            self.progress_bar(desc=progress_desc, total=len(coros))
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

    def _log_uncaught_exceptions(self) -> None:
        if self._log_uncaught_exceptions_installed:
            return
        Logger._log_uncaught_exceptions_installed = True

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
                self.error("", exc_info=(exc_type, exc_value, exc_traceback))
            else:
                self.critical("Uncaught exception", exc_info=(exc_type, exc_value, exc_traceback))

        sys.excepthook = handle_exception
        threading.excepthook = lambda args: handle_exception(
            args.exc_type,
            args.exc_value or args.exc_type(),
            args.exc_traceback,
        )

        def handle_asyncio_exception(
            loop: asyncio.AbstractEventLoop, context: dict[str, Any]
        ) -> None:
            if (exc := context.get("exception")) is not None:
                handle_exception(type(exc), exc, exc.__traceback__)
            else:
                self.critical(context.get("message", "Uncaught asyncio exception"))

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
