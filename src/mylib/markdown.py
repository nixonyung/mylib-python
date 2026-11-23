from collections.abc import Iterable, Sequence
from html import escape as html_escape
from itertools import chain

__all__ = [
    "md",
]


class md:
    class Escaped(str):
        """Marks a string as pre-formatted Markdown/HTML so it won't be double-md.Escaped."""

    @staticmethod
    def escape(text: str) -> md.Escaped:
        if isinstance(text, md.Escaped):
            return text

        return md.Escaped(
            text.replace("\\", "\\\\")
            .replace("|", r"\|")
            .replace("`", r"\`")
            .replace("*", r"\*")
            .replace("[", r"\[")
            .replace("]", r"\]")
            .replace("\n", "<br>")
        )

    @staticmethod
    def raw(content: str) -> md.Escaped:
        return md.Escaped(content)

    @staticmethod
    def bold(text: str) -> md.Escaped:
        return md.Escaped(f"**{md.escape(text)}**")

    @staticmethod
    def italic(text: str) -> md.Escaped:
        return md.Escaped(f"*{md.escape(text)}*")

    @staticmethod
    def code(text: str) -> md.Escaped:
        return (
            md.Escaped(f"`{text}`")
            if isinstance(text, md.Escaped) or "`" not in text
            else md.Escaped(f"`` {text} ``")
        )

    @staticmethod
    def link(text: str, url: str) -> md.Escaped:
        return md.Escaped(f"[{md.escape(text)}]({url.replace(')', '%29').replace(' ', '%20')})")

    @staticmethod
    def image(name: str, src: str, size: int = 32) -> md.Escaped:
        name = html_escape(name, quote=True)

        return md.Escaped(
            f"<img"
            f' src="{html_escape(src, quote=True)}"'
            f' alt="{name}"'
            f' title="{name}"'
            f' style="width: {size}px; height: {size}px; max-width: none; margin: 0 2px;"'
            ">"
        )

    @staticmethod
    def heading(text: str, level: int = 1) -> md.Escaped:
        if not 1 <= level <= 6:
            raise ValueError("Heading level must be between 1 and 6")

        return md.Escaped(f"{'#' * level} {md.escape(text)}")

    @staticmethod
    def bullet_list(items: Iterable[str]) -> md.Escaped:
        return md.Escaped("\n".join(f"- {md.escape(item)}" for item in items))

    @staticmethod
    def code_block(source: str, lang: str = "") -> md.Escaped:
        return md.Escaped(f"```{lang}\n{source.rstrip()}\n```")

    @staticmethod
    def table(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> md.Escaped:
        return md.Escaped(
            "\n".join(
                chain(
                    ("| " + " | ".join(md.escape(h) for h in headers) + " |",),
                    ("| " + " | ".join("---" for _ in headers) + " |",),
                    ("| " + " | ".join(md.escape(cell) for cell in row) + " |" for row in rows),
                )
            )
        )

    @staticmethod
    def join(blocks: Iterable[str], sep: str = "") -> md.Escaped:
        return md.Escaped(sep.join(md.escape(b) for b in blocks if b))
