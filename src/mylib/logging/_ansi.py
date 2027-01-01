import re
from typing import Literal

type _Color = Literal["black", "red", "green", "yellow", "blue", "magenta", "cyan", "white"]

_SGR_CODES: dict[str, int] = {
    # text attributes
    "bold": 1,
    "dim": 2,
    "italic": 3,
    "underline": 4,
    "blink": 5,
    "reverse": 7,
    "strike_through": 9,
    # foreground colors
    "black": 30,
    "red": 31,
    "green": 32,
    "yellow": 33,
    "blue": 34,
    "magenta": 35,
    "cyan": 36,
    "white": 37,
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

            flags = (
                (bold, _SGR_CODES["bold"]),
                (dim, _SGR_CODES["dim"]),
                (italic, _SGR_CODES["italic"]),
                (underline, _SGR_CODES["underline"]),
                (blink, _SGR_CODES["blink"]),
                (reverse, _SGR_CODES["reverse"]),
                (strike_through, _SGR_CODES["strike_through"]),
            )

            codes: list[int] = [code for flag, code in flags if flag]
            if color is not None:
                # map to bright foreground colors at 90-97
                codes.append(_SGR_CODES[color] + (60 if bright else 0))

            return f"\x1b[{';'.join(str(c) for c in codes)}m{text}{_RESET}" if codes else text
