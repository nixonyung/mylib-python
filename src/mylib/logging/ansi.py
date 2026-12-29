import re
from typing import Literal

from devtools import sformat

# Cursor & erase sequences
ANSI_CLEAR_LINE = "\r\x1b[K"
ANSI_CLEAR_DOWN = "\r\x1b[J"
ANSI_CURSOR_UP = "\x1b[{}A"
ANSI_CURSOR_DOWN = "\x1b[{}B"


AnsiColor = Literal["black", "red", "green", "yellow", "blue", "magenta", "cyan", "white"]

_COLOR_CODES: dict[AnsiColor, int] = {
    "black": 30,
    "red": 31,
    "green": 32,
    "yellow": 33,
    "blue": 34,
    "magenta": 35,
    "cyan": 36,
    "white": 37,
}


class Styler:
    def __init__(self, enabled: bool = True) -> None:
        self.enabled = enabled

    def __call__(
        self,
        text: str,
        color: AnsiColor | None = None,
        *,
        bright: bool = False,
        bold: bool = False,
        dim: bool = False,
        italic: bool = False,
        underline: bool = False,
        blink: bool = False,
        reverse: bool = False,
        strike_through: bool = False,
    ) -> str:
        if not self.enabled:
            return text

        styles: list[int] = []
        if bold:
            styles.append(sformat.bold)
        if dim:
            styles.append(sformat.dim)
        if italic:
            styles.append(sformat.italic)
        if underline:
            styles.append(sformat.underline)
        if blink:
            styles.append(sformat.blink)
        if reverse:
            styles.append(sformat.reverse)
        if strike_through:
            styles.append(sformat.strike_through)
        if color is not None:
            code = _COLOR_CODES[color] + (60 if bright else 0)
            styles.append(code)

        if not styles:
            return text

        return sformat(text, *styles, apply=True)


_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[mKJAB]")


def strip_ansi(value: str) -> str:
    """Remove ANSI SGR, erase, and cursor escape sequences from text."""
    return _ANSI_RE.sub("", value)
