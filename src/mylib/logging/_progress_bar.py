import math
import shutil
import sys
import threading
import time
from datetime import datetime
from typing import Any, ClassVar, Literal, Self

from mylib.formatting import truncate

from ._ansi import ANSI

_BLOCKS = " ▏▎▍▌▋▊▉█"

_ProgressUnit = Literal["it", "B", "req", "row", "file", "item", "task", "step"] | str
_ProgressScaleMode = Literal["si", "binary"]


class _ProgressBar:
    _active: ClassVar[list[_ProgressBar]] = []
    _lock: ClassVar = threading.RLock()

    # fmt: off
    def __init__(
        self,
        *,
        desc: str | None = None,    total: float | None = None,         initial: float = 0,
        unit: _ProgressUnit = "it", scale: _ProgressScaleMode | None = None,
        smoothing: float = 0.3,     mininterval: float = 0.05,
        color: bool = False,        keep: bool = True,                  disable: bool = False,
    ) -> None:
    # fmt: on
        self.desc = desc or ""
        self.total = total
        self.initial = initial
        self.unit = unit
        self.scale = scale
        self.smoothing = min(max(smoothing, 0.0), 1.0)
        self.mininterval = mininterval
        self.color = color
        self.keep = keep
        self.disable = disable or not bool(sys.stderr.isatty())

        self._styler = ANSI.Styler(enabled=self.color)
        self._postfix = ""
        self._curr_iter: float = initial
        self._prev_iter: float = initial
        self._miniters: float = 1
        self._ema_rate: float | None = None
        self._start_t = time.monotonic()
        self._prev_t = 0.0

        if not self.disable:
            # Lock prevents concurrent threads/tasks from corrupting _pos or interleaving ANSI codes
            with self._lock:
                self._pos = len(self._active)
                self._active.append(self)

                # Start on a new line if nested below an already-active bar
                if self._pos > 0:
                    sys.stderr.write("\n")
                self._render()
        else:
            self._pos = 0

    def __enter__(self) -> Self:
        return self

    @classmethod
    def _erase_at(cls, pos: int) -> None:
        offset = len(cls._active) - 1 - pos

        sys.stderr.write(
            f"{ANSI.cursor_up(offset)}{ANSI.CLEAR_LINE}{ANSI.cursor_down(offset)}\r"
        )


    def __exit__(self, *_: object) -> None:
        if self.disable:
            return

        with self._lock:
            if self in self._active:
                idx = self._active.index(self)

                if self.keep:
                    self._render()

                    # Remove this bar and shift any lower nested bars up by one row
                    self._active.pop(idx)
                    for i in range(idx, len(self._active)):
                        self._active[i]._pos = i
                        self._active[i]._render()

                    if idx == len(self._active):
                        sys.stderr.write("\n")
                else:
                    # Cursor sits at old bottom row (len - 1); clear it if other bars remain
                    self._erase_at(idx)
                    self._active.pop(idx)
                    if self._active:
                        sys.stderr.write(f"{ANSI.CLEAR_LINE}{ANSI.cursor_up(1)}\r")
                        for i in range(idx, len(self._active)):
                            self._active[i]._pos = i
                            self._active[i]._render()

                sys.stderr.flush()

    def reset(self, total: float | None = None, *, initial: float = 0) -> None:
        with self._lock:
            if total is not None:
                self.total = total
            self.initial = initial
            self._curr_iter = initial
            self._prev_iter = initial
            self._miniters = 1
            self._ema_rate = None
            self._start_t = time.monotonic()
            self._prev_t = 0.0
            if not self.disable:
                self._render()

    def set_description(self, desc: str | None = None) -> None:
        self.desc = desc or ""
        if not self.disable:
            self._render()

    def set_postfix(self, ordered_dict: dict[str, Any] | None = None, **kwargs: Any) -> None:
        self._postfix = ", ".join(
            f"{k}={v}" for k, v in (ordered_dict | kwargs if ordered_dict else kwargs).items()
        )
        if not self.disable:
            self._render()

    def update(self, n: float = 1) -> None:
        if self.disable:
            return

        self._curr_iter += n

        # Fast-path integer/float check avoids time.monotonic() syscalls on tight loops
        if self._curr_iter - self._prev_iter < self._miniters:
            return

        now = time.monotonic()
        dt = now - self._prev_t
        if dt < self.mininterval:
            return

        if dt > 0:
            dn = self._curr_iter - self._prev_iter
            # Update EMA rate when previous render timestamp exists
            if self._prev_t > 0:
                inst_rate = dn / dt
                self._ema_rate = (
                    inst_rate
                    if self._ema_rate is None
                    else self.smoothing * inst_rate + (1 - self.smoothing) * self._ema_rate
                )
            # Scale _miniters so next render lands ~80% of mininterval from now
            self._miniters = max(1.0, dn * (self.mininterval / dt) * 0.8)
        self._render()

    @classmethod
    def _visible_len(cls, s: str) -> int:
        # Strip ANSI escape codes to measure actual printed column width
        return len(ANSI.strip(s))

    def _format_num(self, num: float, *, decimals: int = 0) -> str:
        if self.scale is not None:
            base, units = (
                (1024.0, ("", "Ki", "Mi", "Gi", "Ti", "Pi"))
                if self.scale == "binary"
                else (1000.0, ("", "k", "M", "G", "T", "P"))
            )
            for unit in units:
                if abs(num) < base:
                    if unit:
                        return f"{num:3.1f}{unit}"
                    break
                num /= base
            else:
                return f"{num:.1f}{units[-1]}"

        if num != 0 and (abs(num) < 0.01 or abs(num) >= 10000):
            return f"{num:.2e}"
        return f"{num:.{decimals}f}" if decimals else f"{num:g}"

    @staticmethod
    def _format_time(seconds: float) -> str:
        if not math.isfinite(seconds) or seconds < 0:
            return "?"
        m, s = divmod(int(seconds), 60)
        h, m = divmod(m, 60)
        return f"{h:d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"

    def _format_line(self, width: int) -> str:
        elapsed = max(time.monotonic() - self._start_t, 1e-6)
        avg_rate = (self._curr_iter - self.initial) / elapsed
        rate = self._ema_rate if self._ema_rate is not None else avg_rate

        fmt_n = self._format_num(self._curr_iter)
        fmt_rate = f"{self._format_num(rate, decimals=2)}{self.unit}/s"
        elapsed_str = self._format_time(elapsed)

        prefix = (
            f"{self._styler(datetime.now().strftime('%X'), dim=True)}"
            f" [{self._styler('INFO', 'green', bold=True)}] "
        )
        desc_part = f"{self.desc}: " if self.desc else ""
        postfix_part = f", {self._postfix}" if self._postfix else ""

        if self.total and self.total > 0:
            frac = min(max(self._curr_iter / self.total, 0.0), 1.0)
            pct = f"{frac * 100:3.0f}%"
            fmt_tot = self._format_num(self.total)
            rem = (self.total - self._curr_iter) / rate if rate > 0 else float("inf")
            r_bar = f" {fmt_n}/{fmt_tot} [{elapsed_str}<{self._format_time(rem)}, {fmt_rate}{postfix_part}]"
            l_bar = f"{desc_part}{pct}|"

            # Shrink bar width dynamically to fit terminal columns without wrapping
            fixed_len = self._visible_len(prefix) + len(l_bar) + len(r_bar) + 1
            bar_width = max(min(24, width - fixed_len), 0)
            if bar_width > 0:
                filled_exact = frac * bar_width
                full = int(filled_exact)
                rem_block = int((filled_exact - full) * 8)
                mid = _BLOCKS[rem_block] if full < bar_width else ""
                empty = " " * max(bar_width - full - len(mid), 0)
                bar_str = f"{'█' * full}{mid}{empty}|"
            else:
                bar_str = ""
            body = f"{l_bar}{bar_str}{r_bar}"
        else:
            body = f"{desc_part}{fmt_n}{self.unit} [{elapsed_str}, {fmt_rate}{postfix_part}]"

        body = truncate(body, max(width - self._visible_len(prefix) - 1, 10))
        return f"{prefix}{self._styler(body, dim=True)}"

    def _render(self) -> None:
        with self._lock:
            if self not in self._active:
                return

            self._prev_t = time.monotonic()
            self._prev_iter = self._curr_iter

            width = shutil.get_terminal_size((80, 20)).columns
            line = self._format_line(width)

            # Cursor sits on the bottom-most bar; move up `offset` rows for upper nested bars, then return
            offset = len(self._active) - 1 - self._pos
            if offset > 0:
                sys.stderr.write(
                    f"{ANSI.cursor_up(offset)}{ANSI.CLEAR_LINE}{line}{ANSI.cursor_down(offset)}\r"
                )
            else:
                sys.stderr.write(f"{ANSI.CLEAR_LINE}{line}")
            sys.stderr.flush()
