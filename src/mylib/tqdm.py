import asyncio
import logging
from collections.abc import Awaitable, Generator, Iterator
from contextlib import ExitStack, contextmanager, nullcontext
from types import TracebackType
from typing import Any, Self, overload

from tqdm import tqdm as _tqdm
from tqdm.contrib.logging import logging_redirect_tqdm

from mylib.logging import _ACTIVE_LOGGERS

__all__ = [
    "tqdm",
    "tqdm_gather",
]

_REDIRECT_DEPTH = 0


@contextmanager
def _redirect_ctx() -> Generator[None]:
    """Reference-count logging redirection so nested progress bars don't restore handlers early."""
    global _REDIRECT_DEPTH

    # Only swap logger handlers on the outermost progress bar; nested bars reuse the active redirect
    with (
        logging_redirect_tqdm(loggers=_ACTIVE_LOGGERS or [logging.root])
        if _REDIRECT_DEPTH == 0
        else nullcontext()
    ):
        _REDIRECT_DEPTH += 1
        try:
            yield
        finally:
            _REDIRECT_DEPTH -= 1


class tqdm[T](_tqdm):
    """Drop-in generic tqdm replacement that preserves item types and redirects logs."""

    _stack: ExitStack | None = None

    def __iter__(self) -> Iterator[T]:
        with _redirect_ctx():
            yield from super().__iter__()

    def __enter__(self) -> Self:
        with ExitStack() as stack:
            stack.enter_context(_redirect_ctx())
            stack.push(super().__exit__)
            pbar = super().__enter__()
            self._stack = stack.pop_all()
            return pbar

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        if self._stack is not None:
            self._stack.__exit__(exc_type, exc_val, exc_tb)
            self._stack = None


# fmt: off
@overload
async def tqdm_gather[T1](coro1: Awaitable[T1], /, *, progress_desc: str | None = None) -> tuple[T1]: ...
@overload
async def tqdm_gather[T1, T2](coro1: Awaitable[T1], coro2: Awaitable[T2], /, *, progress_desc: str | None = None) -> tuple[T1, T2]: ...
@overload
async def tqdm_gather[T1, T2, T3](coro1: Awaitable[T1], coro2: Awaitable[T2], coro3: Awaitable[T3], /, *, progress_desc: str | None = None) -> tuple[T1, T2, T3]: ...
@overload
async def tqdm_gather[T1, T2, T3, T4](coro1: Awaitable[T1], coro2: Awaitable[T2], coro3: Awaitable[T3], coro4: Awaitable[T4], /, *, progress_desc: str | None = None) -> tuple[T1, T2, T3, T4]: ...
@overload
async def tqdm_gather[T1, T2, T3, T4, T5](coro1: Awaitable[T1], coro2: Awaitable[T2], coro3: Awaitable[T3], coro4: Awaitable[T4], coro5: Awaitable[T5], /, *, progress_desc: str | None = None) -> tuple[T1, T2, T3, T4, T5]: ...
@overload
async def tqdm_gather[T1, T2, T3, T4, T5, T6](coro1: Awaitable[T1], coro2: Awaitable[T2], coro3: Awaitable[T3], coro4: Awaitable[T4], coro5: Awaitable[T5], coro6: Awaitable[T6], /, *, progress_desc: str | None = None) -> tuple[T1, T2, T3, T4, T5, T6]: ...
@overload
async def tqdm_gather[T](*coros: Awaitable[T], progress_desc: str | None = None) -> list[T]: ...
@overload
async def tqdm_gather(*, progress_desc: str | None = None) -> list[Any]: ...
# fmt: on


async def tqdm_gather[T](
    *coros: Awaitable[T],
    progress_desc: str | None = None,
) -> Any:
    if not coros:
        return []

    with (
        tqdm(total=len(coros), desc=progress_desc or None)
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

    return [t.result() for t in tasks]
