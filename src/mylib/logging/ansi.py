import re
from typing import ClassVar, Literal

from devtools import sformat
from devtools.ansi import Style


class ANSI:
    CLEAR_LINE = "\r\x1b[K"
    CLEAR_DOWN = "\r\x1b[J"

    @staticmethod
    def cursor_up(n: int = 1) -> str:
        return f"\x1b[{n}A" if n > 0 else ""

    @staticmethod
    def cursor_down(n: int = 1) -> str:
        return f"\x1b[{n}B" if n > 0 else ""

    # the standard ECMA-48 CSI pattern
    _ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")

    @staticmethod
    def strip(value: str) -> str:
        return ANSI._ANSI_RE.sub("", value)

    Color = Literal["black", "red", "green", "yellow", "blue", "magenta", "cyan", "white"]

    class Styler:
        _COLOR_CODES: ClassVar[dict[ANSI.Color, int]] = {
            "black": 30,
            "red": 31,
            "green": 32,
            "yellow": 33,
            "blue": 34,
            "magenta": 35,
            "cyan": 36,
            "white": 37,
        }

        def __init__(self, enabled: bool = True) -> None:
            self.enabled = enabled

        def __call__(
            self,
            text: str | None,
            color: ANSI.Color | None = None,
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
            if not self.enabled or not text:
                return ""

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
                styles.append(self._COLOR_CODES[color] + (60 if bright else 0))

            return sformat(text, *styles, apply=True) if styles else text
