import re
from typing import Literal

from devtools import sformat
from devtools.ansi import Style

type _Color = Literal["black", "red", "green", "yellow", "blue", "magenta", "cyan", "white"]

# the standard ECMA-48 CSI pattern
_ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")

_COLOR_CODES: dict[_Color, int] = {
    "black": 30,
    "red": 31,
    "green": 32,
    "yellow": 33,
    "blue": 34,
    "magenta": 35,
    "cyan": 36,
    "white": 37,
}


class ANSI:
    CLEAR_LINE = "\r\x1b[K"
    CLEAR_DOWN = "\r\x1b[J"

    type Color = _Color

    @staticmethod
    def cursor_up(n: int = 1) -> str:
        return f"\x1b[{n}A" if n > 0 else ""

    @staticmethod
    def cursor_down(n: int = 1) -> str:
        return f"\x1b[{n}B" if n > 0 else ""

    @staticmethod
    def strip(value: str) -> str:
        return _ANSI_RE.sub("", value)

    class Styler:
        def __init__(self, enabled: bool = True) -> None:
            self.enabled = enabled

        # fmt: off
        def __call__(
            self,
            text: str | None,           color: _Color | None = None,
            *,
            bright: bool = False,       dim: bool = False,
            bold: bool = False,         italic: bool = False,       underline: bool = False,    strike_through: bool = False,
            blink: bool = False,        reverse: bool = False,
        ) -> str:
        # fmt: on
            if not self.enabled or not text:
                return text or ""

            flags = (
                (bold, sformat.bold),
                (dim, sformat.dim),
                (italic, sformat.italic),
                (underline, sformat.underline),
                (blink, sformat.blink),
                (reverse, sformat.reverse),
                (strike_through, sformat.strike_through),
            )

            styles: list[Style | int | str] = [code for active, code in flags if active]
            if color is not None:
                styles.append(_COLOR_CODES[color] + (60 if bright else 0))

            return sformat(text, *styles, apply=True) if styles else text
