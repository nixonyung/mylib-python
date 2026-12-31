import ast
import asyncio
import functools
import inspect
import io
import logging
import os
import reprlib
import site
import sys
import textwrap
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
from types import FrameType
from typing import Any, Literal, TypedDict, Unpack, cast, overload, override

import rich.traceback
from pydantic import ValidationError
from rich.console import Console
from rich.pretty import Pretty, pretty_repr

from ..formatting import surround
from ..pydantic import format_json
from ._progress_bar import (
    _ProgressBar,
    _ProgressScaleMode,
    _ProgressUnit,
)
from .ansi import ANSI

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]

_LEVEL_COLORS: dict[LogLevel, ANSI.Color] = {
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

_REPR = reprlib.Repr(maxstring=40, maxother=40, maxlist=4, maxdict=3, maxtuple=4)


@functools.lru_cache(maxsize=64)
def _parse_file_ast(filename: str) -> ast.Module | None:
    try:
        with open(filename, "rb") as f:
            return ast.parse(f.read(), filename=filename)
    except OSError, SyntaxError:
        return None


@functools.lru_cache(maxsize=256)
def _lookup_call_arg_names(
    filename: str,
    span: tuple[int | None, int | None, int | None, int | None],
    num_args: int,
) -> tuple[str | None, ...]:
    tree = _parse_file_ast(filename)
    if tree is None:
        return (None,) * num_args

    lineno, end_lineno, col_offset, end_col_offset = span
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and len(node.args) == num_args
            and node.lineno == lineno
            and node.end_lineno == end_lineno
            and node.col_offset == col_offset
            and node.end_col_offset == end_col_offset
        ):
            return tuple(
                None if isinstance(arg, ast.Constant) else ast.unparse(arg) for arg in node.args
            )
    return (None,) * num_args


def _extract_call_arg_names(frame: FrameType, num_args: int) -> tuple[str | None, ...]:
    if num_args == 0:
        return ()
    positions = tuple(frame.f_code.co_positions())
    idx = frame.f_lasti // 2
    if idx >= len(positions):
        return (None,) * num_args
    return _lookup_call_arg_names(frame.f_code.co_filename, positions[idx], num_args)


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
        self._width = width
        self._styler = ANSI.Styler(enabled=color)

        self.disabled = False
        self.setLevel(level)

        self._console = Console(
            file=io.StringIO(),
            width=width,
            force_terminal=True,
            color_system="standard",
        )

        if color and not json_logs:
            suppress: list[str] = [
                p for p in (*site.getsitepackages(), site.getusersitepackages()) if os.path.isdir(p)
            ]
            rich.traceback.install(
                suppress=suppress,
                show_locals=False,
            )

    @override
    def callHandlers(self, record: logging.LogRecord) -> None:
        with _ProgressBar._lock:
            if n := len(_ProgressBar._active):
                # Wipe all active bars from top to bottom before emitting log record
                if n > 1:
                    sys.stderr.write(ANSI.cursor_up(n - 1))
                sys.stderr.write(ANSI.CLEAR_DOWN)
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
        renderable = Pretty(value, indent_size=self._indent_size)
        with self._console.capture() as capture:
            self._console.print(renderable, end="")
        return capture.get()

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
            kv = " ".join(f"{self._styler(k, 'cyan')}={v!r}" for k, v in extra.items())
            line = (
                f"{self._styler(ts.strftime('%X'), dim=True)}"
                f"{
                    surround(
                        self._styler(
                            record.levelname,
                            _LEVEL_COLORS.get(cast(LogLevel, record.levelname)),
                            bold=True,
                        ),
                        ' [',
                        ']',
                    )
                }"
                f"{surround(msg, ' ')}"
                f"{surround(kv, ' ')}"
            )

            if validation_errs is not None:
                line = f"{line}\n{
                    textwrap.indent(
                        '\n'.join(
                            f'{self._styler(e["field"], "cyan")}: {e["message"]} '
                            f'{
                                self._styler(
                                    f"({e['type']}, input={_REPR.repr(e['input'])})"
                                    if "input" in e
                                    else f"({e['type']})",
                                    dim=True,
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
            frame = inspect.currentframe()
            caller = frame.f_back if frame is not None else None
            if caller is not None:
                filename = os.path.relpath(caller.f_code.co_filename)
                location = f"{filename}:{caller.f_lineno}"
                names = _extract_call_arg_names(caller, len(args))
            else:
                location = "<unknown>:0"
                names = (None,) * len(args)

            if self._json_logs:
                self.debug(
                    location,
                    extra={
                        "inspect": {
                            name or f"arg{i}": val
                            for i, (name, val) in enumerate(zip(names, args, strict=True), start=1)
                        }
                    },
                )
            else:
                header = self._styler(location, dim=True)
                self.debug(
                    f"{header}\n{
                        textwrap.indent(
                            '\n'.join(
                                f'{surround(self._styler(name, "cyan"), "", ": ")}'
                                f'{self._pretty(val)}'
                                for name, val in zip(names, args, strict=True)
                            ),
                            ' ' * self._indent_size,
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
