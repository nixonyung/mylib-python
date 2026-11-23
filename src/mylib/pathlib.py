from collections.abc import Buffer, Collection
from os import PathLike
from pathlib import Path

__all__ = [
    "Path",
    "StrPath",
    "ensure_path_exists",
    "read_bytes",
    "read_text",
    "rglob_with_suffices",
    "write_bytes",
    "write_text",
]

type StrPath = str | PathLike[str]


def rglob_with_suffices(path: StrPath, suffices: Collection[str]):
    suffices = {f".{s.lower().removeprefix('.')}" for s in suffices}
    return (p for p in Path(path).rglob("*") if p.is_file() and p.suffix.lower() in suffices)


_EXTENSIONLESS_FILENAMES = frozenset(
    {
        "codeowners",
        "dockerfile",
        "jenkinsfile",
        "justfile",
        "license",
        "makefile",
        "procfile",
        "readme",
        "vagrantfile",
    }
)


def ensure_path_exists(path: StrPath) -> Path:
    path = Path(path)

    if path.is_dir():
        raise IsADirectoryError(f"Destination is an existing directory: {path}")
    if (
        not path.suffix
        and not path.name.startswith(".")
        and path.name.lower() not in _EXTENSIONLESS_FILENAMES
    ):
        raise ValueError(f"Destination must have a file extension: {path}")

    path.parent.mkdir(parents=True, exist_ok=True)

    return path


def read_bytes(path: StrPath):
    return Path(path).read_bytes()


def read_text(
    path: StrPath,
    *,
    encoding: str = "utf-8",
    errors: str | None = None,
    newline: str | None = None,
):
    return Path(path).read_text(encoding, errors, newline)


def write_bytes(data: Buffer, path: StrPath):
    return ensure_path_exists(path).write_bytes(data)


def write_text(
    data: str,
    path: StrPath,
    *,
    encoding: str | None = "utf-8",
    errors: str | None = None,
    newline: str | None = None,
):
    return ensure_path_exists(path).write_text(data, encoding, errors, newline)
