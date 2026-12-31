def surround(text: str | None, prefix: str = "", postfix: str = "") -> str:
    return f"{prefix}{text}{postfix}" if text else ""
