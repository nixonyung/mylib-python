import re
from typing import Literal

type _Color = Literal["black", "red", "green", "yellow", "blue", "magenta", "cyan", "white"]

_COLOR_CODES: dict[_Color, tuple[str, str]] = {
    "black": ("30", "90"),
    "red": ("31", "91"),
    "green": ("32", "92"),
    "yellow": ("33", "93"),
    "blue": ("34", "94"),
    "magenta": ("35", "95"),
    "cyan": ("36", "96"),
    "white": ("37", "97"),
}

_RESET = "\x1b[0m"

# Standard ECMA-48 CSI pattern:
# <ESC> <[> <parameter bytes (0x30-0x3F)> <intermediate bytes (0x20-0x2F)> <final byte (0x40-0x7E)>
_ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")


class ANSI:
    CLEAR_LINE = "\r\x1b[K"
    CLEAR_BELOW = "\r\x1b[J"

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
        __slots__ = ("enabled",)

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

            codes: list[str] = []
            if bold:
                codes.append("1")
            if dim:
                codes.append("2")
            if italic:
                codes.append("3")
            if underline:
                codes.append("4")
            if blink:
                codes.append("5")
            if reverse:
                codes.append("7")
            if strike_through:
                codes.append("9")
            if color is not None:
                codes.append(_COLOR_CODES[color][bright])


            return f"\x1b[{';'.join(codes)}m{text}{_RESET}" if codes else text
