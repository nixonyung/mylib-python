from pathlib import Path
from typing import Any, overload

from mylib.pathlib import StrPath, ensure_path_exists
from mylib.pydantic import Schema, from_builtins, to_builtins

try:
    import yaml
except ImportError as _err:
    raise ImportError(
        "Missing dependencies for mylib.pyyaml. Please install with extra flag: 'mylib[pyyaml]'"
    ) from _err

__all__ = [
    "format_yaml",
    "parse_yaml",
    "read_yaml",
    "write_yaml",
]


# fmt: off
@overload
def parse_yaml(data: str | bytes | bytearray, schema: None = None) -> Any: ...
@overload
def parse_yaml[T](data: str | bytes | bytearray, schema: Schema[T]) -> T: ...
# fmt: on


def parse_yaml[T](data: str | bytes | bytearray, schema: Schema[T] | None = None) -> T | Any:
    data = yaml.safe_load(bytes(data) if isinstance(data, bytearray) else data)

    return from_builtins(data, schema) if schema is not None else data


def format_yaml(
    value: Any,
    *,
    indent: int | None = 2,
    sort_keys: bool = False,
) -> str:
    return yaml.safe_dump(
        to_builtins(value),
        allow_unicode=True,
        indent=indent,
        sort_keys=sort_keys,
    )


# fmt: off
@overload
def read_yaml(path: StrPath, schema: None = None) -> Any: ...
@overload
def read_yaml[T](path: StrPath, schema: Schema[T]) -> T: ...
# fmt: on


def read_yaml[T](path: StrPath, schema: Schema[T] | None = None) -> T | Any:
    with Path(path).open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f)

    return from_builtins(data, schema) if schema is not None else data


def write_yaml(
    value: Any,
    path: StrPath,
    *,
    indent: int | None = 2,
    sort_keys: bool = False,
) -> None:
    with ensure_path_exists(path).open("w", encoding="utf-8") as f:
        yaml.safe_dump(
            to_builtins(value),
            f,
            allow_unicode=True,
            indent=indent,
            sort_keys=sort_keys,
        )
