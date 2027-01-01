import asyncio
import io
import logging
import os
import site
import sys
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
from typing import Any, Literal, TypedDict, Unpack, overload, override

import rich.traceback
from rich.console import Console
from rich.pretty import Pretty, pretty_repr

from ..formatting import indent_lines, surround
from ..pydantic import format_json
from ._ansi import ANSI
from ._inspect import get_callarg_sources, get_caller_lineinfo
from ._progress_bar import (
    _ProgressBar,
    _ProgressScaleMode,
    _ProgressUnit,
)

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]

_LEVEL_COLORS: dict[str, ANSI.Color] = {
    "DEBUG": "cyan",
    "INFO": "green",
    "WARNING": "yellow",
    "ERROR": "red",
    "CRITICAL": "red",
}
_STANDARD_RECORD_KEYS = frozenset(logging.LogRecord("", 0, "", 0, "", (), None).__dict__) | {
    "message",
    "asctime",
}


class Logger(logging.Logger, logging.Formatter):
    _color: bool
    _json_logs: bool
    _indent_size: int
    _width: int
    _styler: ANSI.Styler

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
        color: bool,
        json_logs: bool,
        indent_size: int,
        width: int,
    ) -> None:
        self._color = color
        self._json_logs = json_logs
        self._indent_size = indent_size
        self._width = max(20, width - indent_size)
        self._styler = ANSI.Styler(enabled=color)

        self.disabled = False
        self.setLevel(level)

        if color and not json_logs:
            suppress = [
                p for p in (*site.getsitepackages(), site.getusersitepackages()) if os.path.isdir(p)
            ]
            rich.traceback.install(suppress=suppress)

    @override
    def callHandlers(self, record: logging.LogRecord) -> None:
        with _ProgressBar._lock:
            if n := len(_ProgressBar._active):
                # Wipe all active bars from top to bottom before emitting log record
                if n > 1:
                    sys.stderr.write(ANSI.cursor_up(n - 1))
                sys.stderr.write(ANSI.CLEAR_BELOW)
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

    def _pretty(self, value: object) -> str:
        if not self._color:
            return pretty_repr(value, indent_size=self._indent_size, max_width=self._width)

        # use independent Console to ensure thread-safety
        buf = io.StringIO()
        Console(file=buf, width=self._width, force_terminal=True).print(
            Pretty(value, indent_size=self._indent_size),
            end="",
        )
        return buf.getvalue()

    @override
    def format(self, record: logging.LogRecord) -> str:
        ts = datetime.fromtimestamp(record.created)
        # re-extract extra when called like `log.info("...", extra={...})`
        extra = {k: v for k, v in record.__dict__.items() if k not in _STANDARD_RECORD_KEYS}
        msg = record.getMessage()

        if self._json_logs:
            payload: dict[str, Any] = {
                "timestamp": ts.astimezone(tz=UTC).isoformat(),
                "level": record.levelname,
                "event": msg,
                **extra,
            }
            if record.exc_info:
                payload["exception"] = self.formatException(record.exc_info)

            return format_json(payload, indent=None).decode()
        else:
            kv = " ".join(f"{self._styler(k, 'cyan')}={v!r}" for k, v in extra.items())
            line = (
                f"{self._styler(ts.strftime('%X'), dim=True)}"
                f"{
                    surround(
                        self._styler(
                            record.levelname,
                            _LEVEL_COLORS.get(record.levelname),
                            bold=True,
                        ),
                        ' [',
                        ']',
                    )
                }"
                f"{surround(msg, ' ')}"
                f"{surround(kv, ' ')}"
            )
            if record.exc_info:
                line = f"{line}\n{self.formatException(record.exc_info)}"

            return line

    # endregion

    # region inspect methods

    # fmt: off
    @overload
    def inspect(self) -> None: ...
    @overload
    def inspect[T](self, arg1: T, /) -> T: ...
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
    def inspect(self, arg1: object, arg2: object, /, *args: object) -> tuple[object, ...]: ...
    # fmt: on

    def inspect(self, *args: Any) -> Any:
        if self.isEnabledFor(logging.DEBUG):
            location = get_caller_lineinfo() or "<unknown>:0"
            names = get_callarg_sources(num_args=len(args))

            if self._json_logs:
                entries: dict[str, object] = {}
                for i, (name, val) in enumerate(zip(names, args, strict=True), start=1):
                    key = name or f"arg{i}"
                    entries[key if key not in entries else f"{key}#{i}"] = val

                self.debug(location, extra={"inspect": entries})
            else:
                header = self._styler(location, dim=True)
                self.debug(
                    f"{header}\n"
                    f"{
                        indent_lines(
                            (
                                f'{f"{self._styler(name, 'cyan')}: " if name else ""}'
                                f'{self._pretty(val)}'
                                for name, val in zip(names, args, strict=True)
                            ),
                            self._indent_size,
                        )
                    }"
                    if args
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
    async def gather[T](self, *coros: Awaitable[T], progress_desc: str | None = None) -> tuple[T, ...] | list[T]: ...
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
                        pbar.update()

            async with asyncio.TaskGroup() as tg:
                tasks = [tg.create_task(run(c)) for c in coros]

        results = [t.result() for t in tasks]
        return tuple(results) if 1 <= len(results) <= 6 else results

    # endregion
