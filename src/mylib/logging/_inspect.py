import ast
import sys
from functools import lru_cache
from pathlib import Path
from types import CodeType, FrameType

__all__ = [
    "get_callarg_sources",
    "get_caller_lineinfo",
    "get_caller_source",
]


def _curr_frame(steps_back: int) -> FrameType | None:
    # Frame stack layout:
    #
    # |  [_curr_frame]            <- (STARTS HERE)  sys._getframe(0)
    # |  [helper of _curr_frame]  <-                sys._getframe(1) (e.g. get_caller_xxx)
    # |  [wrapper of helper]      <-                sys._getframe(2) (e.g. log.inspect() calling get_caller_xxx())
    # v  [caller of wrapper]      <-                sys._getframe(3) (e.g. main() calling log.inspect())
    try:
        return sys._getframe(steps_back)
    except ValueError:
        return None


type _CodePosition = tuple[
    int | None,  # lineno
    int | None,  # end_lineno
    int | None,  # col_offset
    int | None,  # end_col_offset
]


def _is_literal(node: ast.expr) -> bool:
    return (
        # plain constants (42, "hi", None, True)
        isinstance(node, ast.Constant)
        # signed numeric literals (-1, +1, ~0)
        or (
            isinstance(node, ast.UnaryOp)
            and isinstance(node.op, (ast.UAdd, ast.USub, ast.Invert))
            and isinstance(node.operand, ast.Constant)
        )
    )


def _locate_call(code: CodeType, lasti: int) -> tuple[str, ast.Call] | None:
    if lasti < 0:
        return None

    # get code positions from the caller's parent function/module
    # (f_code is the compiled CodeType for the frame's parent function/module)
    positions = _cached_positions(code)
    # locate the code position of the currently executing instruction
    # (f_lasti is the byte offset for the positions, and CPython instructions are 2 bytes each)
    idx = lasti // 2
    if idx >= len(positions):
        return None

    parsed = _cached_source_and_ast(code.co_filename)
    if parsed is None:
        return None

    source, tree = parsed
    node = _cached_call_node(tree, positions[idx])
    return (source, node) if node is not None else None


# region cached helpers

# DON'T cache by FrameType as it holds references to all locals and globals,
# and actually each `_curr_frame` call creates a new FrameType so it never hits cache


@lru_cache(maxsize=64)
def _cached_source_and_ast(filename: str) -> tuple[str, ast.Module] | None:
    try:
        source = Path(filename).read_text(encoding="utf-8")
        return source, ast.parse(source, filename=filename)
    except OSError, SyntaxError, UnicodeDecodeError:
        return None


@lru_cache(maxsize=256)  # cache by CodeType, i.e. the surrounding function/module
def _cached_positions(code: CodeType) -> tuple[_CodePosition, ...]:
    return tuple(code.co_positions())


@lru_cache(maxsize=256)
def _cached_call_node(tree: ast.Module, position: _CodePosition) -> ast.Call | None:
    line, end_line, _, end_col = position
    # required to locate an ast.CALL:
    if (
        # required for effective pruning
        line is None
        or end_line is None
        # required to uniquely locate an ast.CALL
        or end_col is None
    ):
        return None

    def dfs(node: ast.AST) -> ast.Call | None:
        # Container nodes like `ast.Module` lack `lineno`/`end_lineno`;
        # fall back to (-1, sys.maxsize) as unbounded sentinel bounds so they aren't pruned
        node_line: int = getattr(node, "lineno", -1)
        node_end_line: int = getattr(node, "end_lineno", sys.maxsize)
        # prune if node does not overlap with position
        if node_line > end_line or node_end_line < line:
            return None

        # Match the `ast.Call` whose closing `)` terminates at the active `CALL` instruction:
        #   obj.method(x, y)
        #   ^              ^
        #   |              +-- `ast.Call.end_col_offset` is at closing `)` (`== end_col`)
        #   +----------------- `ast.Call.lineno` starts at or before `position.lineno` (`<= line`)
        if (
            isinstance(node, ast.Call)
            and node.lineno <= line
            and node.end_lineno == end_line
            and node.end_col_offset == end_col
        ):
            return node

        for child in ast.iter_child_nodes(node):
            if found := dfs(child):
                return found
        return None

    return dfs(tree)


@lru_cache(maxsize=256)
def _cached_caller_source(code: CodeType, lasti: int) -> str | None:
    located = _locate_call(code, lasti)
    if located is None:
        return None

    source, node = located
    return ast.get_source_segment(source, node)


@lru_cache(maxsize=256)
def _cached_callarg_sources(code: CodeType, lasti: int, num_args: int) -> tuple[str | None, ...]:
    located = _locate_call(code, lasti)
    if located is None:
        return (None,) * num_args

    source, node = located
    if (
        len(node.args) != num_args
        or node.keywords
        # fn(*args) should return None because source is not well-defined when args has multiple elements
        or any(isinstance(arg, ast.Starred) for arg in node.args)
    ):
        return (None,) * num_args

    return tuple(
        None if _is_literal(arg) else ast.get_source_segment(source, arg) for arg in node.args
    )


# endregion


def get_caller_lineinfo(
    *,
    extra_frames: int = 0,
    cwd: Path | None = None,
) -> str | None:
    frame = _curr_frame(extra_frames + 3)
    if frame is None:
        return None

    cwd = (cwd or Path.cwd()).resolve()

    path = Path(frame.f_code.co_filename)
    if not path.is_absolute():
        path = cwd / path

    return f"{path.relative_to(cwd) if path.is_relative_to(cwd) else path.name}:{frame.f_lineno}"


def get_caller_source(
    *,
    extra_frames: int = 0,
) -> str | None:
    frame = _curr_frame(extra_frames + 3)
    return _cached_caller_source(frame.f_code, frame.f_lasti) if frame is not None else None


def get_callarg_sources(
    *,
    num_args: int,
    extra_frames: int = 0,
) -> tuple[str | None, ...]:
    if not num_args:
        return ()

    frame = _curr_frame(extra_frames + 3)
    if frame is None:
        return (None,) * num_args

    return _cached_callarg_sources(frame.f_code, frame.f_lasti, num_args)
