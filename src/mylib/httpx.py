import logging
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager, nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TypedDict, overload

from mylib.pathlib import StrPath, write_bytes
from mylib.pydantic import BaseModel, Schema, parse_json, read_json, write_json
from mylib.tqdm import tqdm

try:
    from aiolimiter import AsyncLimiter
    from httpx2 import (
        AsyncClient,
        HTTPStatusError,
        Limits,
        NetworkError,
        Response,
        TimeoutException,
    )
    from httpx2._config import DEFAULT_LIMITS
    from httpx2._types import (
        AuthTypes,
        CookieTypes,
        HeaderTypes,
        QueryParamTypes,
        RequestContent,
        RequestData,
        RequestFiles,
        TimeoutTypes,
        URLTypes,
    )
    from httpx2._urls import URL
    from tenacity import (
        RetryCallState,
        retry_if_exception,
        stop_after_attempt,
        wait_random_exponential,
    )
    from tenacity import retry as tenacity_retry
except ImportError as _err:
    raise ImportError(
        "Missing dependencies for mylib.httpx. Please install with extra flag: 'mylib[httpx]'"
    ) from _err


__all__ = [
    "AsyncClient",
    "AsyncLimiter",
    "Fetcher",
    "FetcherRetry",
]


# region retry helpers


@dataclass(frozen=True, slots=True)
class FetcherRetry:
    attempts: int = 3
    min_wait: float = 0.5
    max_wait: float = 10.0
    log: logging.Logger | bool = True


_DEFAULT_RETRY = FetcherRetry()

_RETRYABLE_STATUS_CODES = {
    408,  # Request Timeout
    429,  # Too Many Requests
    500,  # Internal Server Error
    502,  # Bad Gateway
    503,  # Service Unavailable
    504,  # Gateway Timeout
}


def _is_retryable(exc: BaseException) -> bool:
    if isinstance(exc, (TimeoutException, NetworkError)):
        return True
    if isinstance(exc, HTTPStatusError):
        return exc.response.status_code in _RETRYABLE_STATUS_CODES
    return False


def _before_sleep(log: logging.Logger | bool) -> Callable[[RetryCallState], None] | None:
    if not log:
        return None

    def before_sleep(state: RetryCallState) -> None:
        exc = state.outcome.exception() if state.outcome else None
        url = getattr(getattr(exc, "request", None), "url", "")
        wait = state.next_action.sleep if state.next_action else 0.0

        msg = f"[Retry {state.attempt_number}] Request{f' ({url})' if url else ''} failed with {exc!r}; retrying in {wait:.2f}s..."

        if isinstance(log, logging.Logger):
            log.warning(msg)
        else:
            tqdm.write(msg)

    return before_sleep


# endregion


# region cache helpers


class CacheMeta(BaseModel):
    url: str
    status_code: int
    fetched_at: datetime
    headers: dict[str, str]


class CacheEntry[T](CacheMeta):
    payload: T


_CACHED_HEADERS = frozenset({"etag", "last-modified", "content-type"})


def _build_meta(res: Response) -> dict[str, Any]:
    return {
        "url": str(res.url),
        "status_code": res.status_code,
        "fetched_at": datetime.now(UTC),
        "headers": {k: v for k, v in res.headers.items() if k.lower() in _CACHED_HEADERS},
    }


# endregion


class _RequestKwargs(TypedDict, total=False):
    params: QueryParamTypes | None
    headers: HeaderTypes | None
    cookies: CookieTypes | None
    cache_path: StrPath | None
    overwrite_cache: bool | None


class _BodyRequestKwargs(_RequestKwargs, total=False):
    content: RequestContent | None
    data: RequestData | None
    files: RequestFiles | None
    json: Any | None


class Fetcher(AbstractAsyncContextManager["Fetcher"]):
    def __init__(
        self,
        *,
        base_url: URLTypes = "",
        headers: HeaderTypes | None = None,
        auth: AuthTypes | None = None,
        timeout: TimeoutTypes = 10.0,
        follow_redirects: bool = True,
        limits: Limits = DEFAULT_LIMITS,
        rate_limiter: AsyncLimiter | None = None,
        retry: FetcherRetry | None = _DEFAULT_RETRY,
        overwrite_cache: bool = False,
    ) -> None:
        self._client = AsyncClient(
            base_url=base_url,
            headers=headers,
            auth=auth,
            timeout=timeout,
            follow_redirects=follow_redirects,
            limits=limits,
        )
        self._rate_limiter = rate_limiter or nullcontext()
        self._retry = (
            tenacity_retry(
                reraise=True,
                stop=stop_after_attempt(retry.attempts),
                wait=wait_random_exponential(
                    multiplier=retry.min_wait,
                    max=retry.max_wait,
                ),
                retry=retry_if_exception(_is_retryable),
                before_sleep=_before_sleep(retry.log),
            )
            if retry is not None
            else tenacity_retry(enabled=False)
        )
        self._overwrite_cache = overwrite_cache

    async def __aenter__(self):
        await self._client.__aenter__()
        return self

    async def __aexit__(self, *args: object) -> None:
        await self._client.aclose()

    async def _fetch(
        self,
        fn: Callable[[], Awaitable[Response]],
        *,
        cache_path: StrPath | None = None,
        overwrite_cache: bool | None = None,
        schema: Schema[Any] | None = None,
    ) -> Any:
        path = Path(cache_path) if cache_path is not None else None
        overwrite_cache = overwrite_cache if overwrite_cache is not None else self._overwrite_cache

        if not overwrite_cache and path is not None and path.is_file():
            return (
                read_json(path, CacheEntry[schema]).payload
                if schema is not None
                else path.read_bytes()
            )

        @self._retry
        async def _attempt() -> Response:
            async with self._rate_limiter:
                res = await fn()
                res.raise_for_status()
                return res

        res = await _attempt()

        if schema is None:
            if path is not None:
                write_bytes(res.content, path)
                write_json(
                    CacheMeta(**_build_meta(res)),
                    path.with_suffix(f"{path.suffix}.meta.json"),
                )

            return res.content
        else:
            payload = parse_json(res.content, schema)

            if path is not None:
                write_json(
                    CacheEntry[Any](**_build_meta(res), payload=payload),
                    path,
                )

            return payload

    # region bodyless methods

    # fmt: off
    @overload
    async def get(self, url: URL | str, *, params: QueryParamTypes | None = None, headers: HeaderTypes | None = None, cookies: CookieTypes | None = None, cache_path: StrPath | None = None, overwrite_cache: bool | None = None,
        schema: None = None,
    ) -> bytes: ...
    @overload
    async def get[T](self, url: URL | str, *, params: QueryParamTypes | None = None, headers: HeaderTypes | None = None, cookies: CookieTypes | None = None, cache_path: StrPath | None = None, overwrite_cache: bool | None = None,
        schema: Schema[T],
    ) -> T: ...
    # fmt: on

    async def get(
        self,
        url: URL | str,
        *,
        params: QueryParamTypes | None = None,
        headers: HeaderTypes | None = None,
        cookies: CookieTypes | None = None,
        cache_path: StrPath | None = None,
        overwrite_cache: bool | None = None,
        schema: Schema[Any] | None = None,
    ) -> Any:
        return await self._fetch(
            lambda: self._client.get(url, params=params, headers=headers, cookies=cookies),
            cache_path=cache_path,
            overwrite_cache=overwrite_cache,
            schema=schema,
        )

    # fmt: off
    @overload
    async def delete(self, url: URL | str, *, params: QueryParamTypes | None = None, headers: HeaderTypes | None = None, cookies: CookieTypes | None = None, cache_path: StrPath | None = None, overwrite_cache: bool | None = None,
        schema: None = None,
    ) -> bytes: ...
    @overload
    async def delete[T](self, url: URL | str, *, params: QueryParamTypes | None = None, headers: HeaderTypes | None = None, cookies: CookieTypes | None = None, cache_path: StrPath | None = None, overwrite_cache: bool | None = None,
        schema: Schema[T],
    ) -> T: ...
    # fmt: on

    async def delete(
        self,
        url: URL | str,
        *,
        params: QueryParamTypes | None = None,
        headers: HeaderTypes | None = None,
        cookies: CookieTypes | None = None,
        cache_path: StrPath | None = None,
        overwrite_cache: bool | None = None,
        schema: Schema[Any] | None = None,
    ) -> Any:
        return await self._fetch(
            lambda: self._client.delete(url, params=params, headers=headers, cookies=cookies),
            cache_path=cache_path,
            overwrite_cache=overwrite_cache,
            schema=schema,
        )

    # fmt: off
    @overload
    async def head(self, url: URL | str, *, params: QueryParamTypes | None = None, headers: HeaderTypes | None = None, cookies: CookieTypes | None = None, cache_path: StrPath | None = None, overwrite_cache: bool | None = None,
        schema: None = None,
    ) -> bytes: ...
    @overload
    async def head[T](self, url: URL | str, *, params: QueryParamTypes | None = None, headers: HeaderTypes | None = None, cookies: CookieTypes | None = None, cache_path: StrPath | None = None, overwrite_cache: bool | None = None,
        schema: Schema[T],
    ) -> T: ...
    # fmt: on

    async def head(
        self,
        url: URL | str,
        *,
        params: QueryParamTypes | None = None,
        headers: HeaderTypes | None = None,
        cookies: CookieTypes | None = None,
        cache_path: StrPath | None = None,
        overwrite_cache: bool | None = None,
        schema: Schema[Any] | None = None,
    ) -> Any:
        return await self._fetch(
            lambda: self._client.head(url, params=params, headers=headers, cookies=cookies),
            cache_path=cache_path,
            overwrite_cache=overwrite_cache,
            schema=schema,
        )

    # fmt: off
    @overload
    async def options(self, url: URL | str, *, params: QueryParamTypes | None = None, headers: HeaderTypes | None = None, cookies: CookieTypes | None = None, cache_path: StrPath | None = None, overwrite_cache: bool | None = None,
        schema: None = None,
    ) -> bytes: ...
    @overload
    async def options[T](self, url: URL | str, *, params: QueryParamTypes | None = None, headers: HeaderTypes | None = None, cookies: CookieTypes | None = None, cache_path: StrPath | None = None, overwrite_cache: bool | None = None,
        schema: Schema[T],
    ) -> T: ...
    # fmt: on

    async def options(
        self,
        url: URL | str,
        *,
        params: QueryParamTypes | None = None,
        headers: HeaderTypes | None = None,
        cookies: CookieTypes | None = None,
        cache_path: StrPath | None = None,
        overwrite_cache: bool | None = None,
        schema: Schema[Any] | None = None,
    ) -> Any:
        return await self._fetch(
            lambda: self._client.options(url, params=params, headers=headers, cookies=cookies),
            cache_path=cache_path,
            overwrite_cache=overwrite_cache,
            schema=schema,
        )

    # endregion

    # region body methods

    # fmt: off
    @overload
    async def post(self, url: URL | str, *, content: RequestContent | None = None, data: RequestData | None = None, files: RequestFiles | None = None, json: Any | None = None, params: QueryParamTypes | None = None, headers: HeaderTypes | None = None, cookies: CookieTypes | None = None, cache_path: StrPath | None = None, overwrite_cache: bool | None = None,
        schema: None = None,
    ) -> bytes: ...
    @overload
    async def post[T](self, url: URL | str, *, content: RequestContent | None = None, data: RequestData | None = None, files: RequestFiles | None = None, json: Any | None = None, params: QueryParamTypes | None = None, headers: HeaderTypes | None = None, cookies: CookieTypes | None = None, cache_path: StrPath | None = None, overwrite_cache: bool | None = None,
        schema: Schema[T],
    ) -> T: ...
    # fmt: on

    async def post(
        self,
        url: URL | str,
        *,
        content: RequestContent | None = None,
        data: RequestData | None = None,
        files: RequestFiles | None = None,
        json: Any | None = None,
        params: QueryParamTypes | None = None,
        headers: HeaderTypes | None = None,
        cookies: CookieTypes | None = None,
        cache_path: StrPath | None = None,
        overwrite_cache: bool | None = None,
        schema: Schema[Any] | None = None,
    ) -> Any:
        return await self._fetch(
            lambda: self._client.post(
                url,
                content=content,
                data=data,
                files=files,
                json=json,
                params=params,
                headers=headers,
                cookies=cookies,
            ),
            cache_path=cache_path,
            overwrite_cache=overwrite_cache,
            schema=schema,
        )

    # fmt: off
    @overload
    async def put(self, url: URL | str, *, content: RequestContent | None = None, data: RequestData | None = None, files: RequestFiles | None = None, json: Any | None = None, params: QueryParamTypes | None = None, headers: HeaderTypes | None = None, cookies: CookieTypes | None = None, cache_path: StrPath | None = None, overwrite_cache: bool | None = None,
        schema: None = None,
    ) -> bytes: ...
    @overload
    async def put[T](self, url: URL | str, *, content: RequestContent | None = None, data: RequestData | None = None, files: RequestFiles | None = None, json: Any | None = None, params: QueryParamTypes | None = None, headers: HeaderTypes | None = None, cookies: CookieTypes | None = None, cache_path: StrPath | None = None, overwrite_cache: bool | None = None,
        schema: Schema[T],
    ) -> T: ...
    # fmt: on

    async def put(
        self,
        url: URL | str,
        *,
        content: RequestContent | None = None,
        data: RequestData | None = None,
        files: RequestFiles | None = None,
        json: Any | None = None,
        params: QueryParamTypes | None = None,
        headers: HeaderTypes | None = None,
        cookies: CookieTypes | None = None,
        cache_path: StrPath | None = None,
        overwrite_cache: bool | None = None,
        schema: Schema[Any] | None = None,
    ) -> Any:
        return await self._fetch(
            lambda: self._client.put(
                url,
                content=content,
                data=data,
                files=files,
                json=json,
                params=params,
                headers=headers,
                cookies=cookies,
            ),
            cache_path=cache_path,
            overwrite_cache=overwrite_cache,
            schema=schema,
        )

    # fmt: off
    @overload
    async def patch(self, url: URL | str, *, content: RequestContent | None = None, data: RequestData | None = None, files: RequestFiles | None = None, json: Any | None = None, params: QueryParamTypes | None = None, headers: HeaderTypes | None = None, cookies: CookieTypes | None = None, cache_path: StrPath | None = None, overwrite_cache: bool | None = None,
        schema: None = None,
    ) -> bytes: ...
    @overload
    async def patch[T](self, url: URL | str, *, content: RequestContent | None = None, data: RequestData | None = None, files: RequestFiles | None = None, json: Any | None = None, params: QueryParamTypes | None = None, headers: HeaderTypes | None = None, cookies: CookieTypes | None = None, cache_path: StrPath | None = None, overwrite_cache: bool | None = None,
        schema: Schema[T],
    ) -> T: ...
    # fmt: on

    async def patch(
        self,
        url: URL | str,
        *,
        content: RequestContent | None = None,
        data: RequestData | None = None,
        files: RequestFiles | None = None,
        json: Any | None = None,
        params: QueryParamTypes | None = None,
        headers: HeaderTypes | None = None,
        cookies: CookieTypes | None = None,
        cache_path: StrPath | None = None,
        overwrite_cache: bool | None = None,
        schema: Schema[Any] | None = None,
    ) -> Any:
        return await self._fetch(
            lambda: self._client.patch(
                url,
                content=content,
                data=data,
                files=files,
                json=json,
                params=params,
                headers=headers,
                cookies=cookies,
            ),
            cache_path=cache_path,
            overwrite_cache=overwrite_cache,
            schema=schema,
        )


# endregion
