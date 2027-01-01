import textwrap
from collections.abc import Iterable


def surround(text: str | None, prefix: str = "", postfix: str = "") -> str:
    return f"{prefix}{text}{postfix}" if text else ""


def truncate(text: str | None, max_len: int, suffix: str = "…") -> str:
    if not text or max_len <= 0:
        return ""
    if len(text) <= max_len:
        return text
    if len(suffix) >= max_len:
        return suffix[:max_len]
    return f"{text[: max_len - len(suffix)]}{suffix}"


def indent_lines(lines: Iterable[str], indent: int | str = 4) -> str:
    return textwrap.indent(
        "\n".join(lines),
        " " * indent if isinstance(indent, int) else indent,
    )
