from collections.abc import Callable
from functools import lru_cache
from pathlib import Path
from typing import Any, Self, TypeIs, cast, overload

from pydantic import BaseModel, Field, TypeAdapter, ValidationError
from pydantic_core import from_json, to_json, to_jsonable_python
from pydantic_settings import BaseSettings as _BaseSettings
from pydantic_settings import (
    CliImplicitFlag,
    CliPositionalArg,
    CliSuppress,
    SettingsConfigDict,
)
from typing_extensions import TypeForm  # noqa: UP035

from .pathlib import StrPath, ensure_path_exists

__all__ = [
    "BaseModel",
    "BaseSettings",
    "CliFlag",
    "CliPositional",
    "Env",
    "Field",
    "Schema",
    "TypeAdapter",
    "TypeForm",
    "ValidationError",
    "format_json",
    "from_builtins",
    "parse_json",
    "read_json",
    "to_builtins",
    "write_json",
]


# region Schema helpers

type Schema[T] = TypeAdapter[T] | TypeForm[T]


def _is_model_cls(schema: object) -> TypeIs[type[BaseModel]]:
    return isinstance(schema, type) and issubclass(schema, BaseModel)


@lru_cache(maxsize=256)
def _cached_adapter(schema: Any) -> TypeAdapter[Any]:
    return TypeAdapter(schema)


def _adapter[T](schema: Schema[T]) -> TypeAdapter[T]:
    if isinstance(schema, TypeAdapter):
        return schema
    try:
        return _cached_adapter(schema)
    except TypeError:  # if schema fails to enter cache
        return TypeAdapter[T](schema)


def from_builtins[T](data: Any, schema: Schema[T]) -> T:
    return (
        cast(T, schema.model_validate(data))
        if _is_model_cls(schema)
        else _adapter(schema).validate_python(data)
    )


def to_builtins(value: Any, *, fallback: Callable[[Any], Any] | None = str) -> Any:
    return to_jsonable_python(value, fallback=fallback)


# fmt: off
@overload
def parse_json(data: str | bytes | bytearray, schema: None = None) -> Any: ...
@overload
def parse_json[T](data: str | bytes | bytearray, schema: Schema[T]) -> T: ...
# fmt: on


def parse_json[T](data: str | bytes | bytearray, schema: Schema[T] | None = None) -> T | Any:
    return (
        (
            cast(T, schema.model_validate_json(data))
            if _is_model_cls(schema)
            else _adapter(schema).validate_json(data)
        )
        if schema is not None
        else from_json(data)
    )


def format_json(
    value: Any,
    *,
    indent: int | None = 2,
    fallback: Callable[[Any], Any] | None = str,
) -> bytes:
    return to_json(value, indent=indent, fallback=fallback)


# fmt: off
@overload
def read_json(path: StrPath, schema: None = None) -> Any: ...
@overload
def read_json[T](path: StrPath, schema: Schema[T]) -> T: ...
# fmt: on


def read_json[T](path: StrPath, schema: Schema[T] | None = None) -> T | Any:
    return parse_json(Path(path).read_bytes(), schema)


def write_json(value: Any, path: StrPath, *, indent: int | None = 2) -> None:
    ensure_path_exists(path).write_bytes(format_json(value, indent=indent))


# endregion

# region Settings helpers

CliFlag = CliImplicitFlag[bool]
CliPositional = CliPositionalArg
Env = CliSuppress


class BaseSettings(_BaseSettings):
    model_config = SettingsConfigDict(
        cli_parse_args=True,
        cli_kebab_case=True,
        env_file=[".env.default", ".env"],
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @classmethod
    def load(cls, **overrides: Any) -> Self:
        try:
            return cls(**overrides)
        except ValidationError as exc:
            # set for logger
            exc._model_cls = cls  # type: ignore[attr-defined]
            raise


# endregion
