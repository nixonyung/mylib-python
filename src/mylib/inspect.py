import ast
import inspect
from functools import lru_cache
from pathlib import Path
from types import CodeType, FrameType

__all__ = [
    "get_callarg_sources",
    "get_caller_lineinfo",
    "get_caller_source",
]


def _curr_frame(skip_frames: int) -> FrameType | None:
    # Frame stack layout:
    #
    # |  [_curr_frame]            <- (STARTS HERE)  inspect.currentframe()
    # |  [helper of _curr_frame]  <-                skip_frames=1 (e.g. get_caller_xxx)
    # |  [wrapper of helper]      <-                skip_frames=2 (e.g. log.inspect() calling get_caller_xxx())
    # v  [caller of wrapper]      <-                skip_frames=3 (e.g. main() calling log.inspect())

    frame = inspect.currentframe()

    for _ in range(skip_frames):
        frame = frame.f_back if frame else frame

    return frame


# DON'T cache by FrameType as it holds references to all locals and globals,
# and actually each `_curr_frame` call creates a new FrameType so it never hits cache


@lru_cache(maxsize=64)
def _cached_ast(filename: str) -> ast.Module | None:
    try:
        return ast.parse(Path(filename).read_bytes(), filename=filename)
    except OSError, SyntaxError:
        return None


type CodePosition = tuple[
    int | None,  # line
    int | None,  # end_line
    int | None,  # col
    int | None,  # end_col
]


@lru_cache(maxsize=256)  # cache by CodeType, i.e. the surrounding function/module
def _cached_positions(code: CodeType) -> tuple[CodePosition, ...]:
    return tuple(code.co_positions())


@lru_cache(maxsize=256)
def _cached_call_node(tree: ast.Module, position: CodePosition) -> ast.Call | None:
    line, end_line, col, end_col = position
    if line is None:
        return None
    target_end = end_line or line

    def search(node: ast.AST) -> ast.Call | None:
        # Nodes without lineno (e.g. `ast.Module`, `Load()` in `x`, `Add()` in `x + 1`) default to (-1, target_end) so they aren't skipped
        node_line: int = getattr(node, "lineno", -1)
        node_end_line: int = getattr(node, "end_lineno", None) or target_end
        # if node does not overlap with position
        if node_line > target_end or node_end_line < line:
            return None

        # Match the ast.Call node ending at the active CALL bytecode span.
        # Note: For method calls (`obj.method(x)`), CPython sets `col` to `method`,
        # while `ast.Call.col_offset` starts at `obj`. Checking `end_lineno` and
        # `end_col_offset` (plus `col_offset <= col`) uniquely identifies the call
        # since every Python call expression ends with its own closing `)`.
        if (
            isinstance(node, ast.Call)
            and node.lineno <= line
            and node.end_lineno == end_line
            and (col is None or node.col_offset <= col)
            and node.end_col_offset == end_col
        ):
            return node

        for child in ast.iter_child_nodes(node):
            if found := search(child):
                return found
        return None

    return search(tree)


def _locate_call_node(frame: FrameType | None) -> ast.Call | None:
    if frame is None:
        return None

    # get code positions from the caller's parent function/module
    # (f_code is the compiled CodeType for the frame's parent function/module)
    positions = _cached_positions(frame.f_code)
    # locate the code position of the currently executing instruction
    # (f_lasti is the byte offset for the positions, and CPython instructions are 2 bytes each)
    idx = frame.f_lasti // 2
    if idx < 0 or idx >= len(positions):
        return None

    tree = _cached_ast(frame.f_code.co_filename)
    if tree is None:
        return None

    return _cached_call_node(tree, positions[idx])


def get_caller_lineinfo(
    extra_frames: int = 0,
    *,
    cwd: Path | None = None,
) -> str | None:
    frame = _curr_frame(extra_frames + 3)
    if frame is None:
        return None

    cwd = cwd or Path.cwd()
    path = Path(frame.f_code.co_filename)

    return f"{path.relative_to(cwd) if path.is_relative_to(cwd) else path.name}:{frame.f_lineno}"


def get_caller_source(extra_frames: int = 0) -> str | None:
    frame = _curr_frame(extra_frames + 3)
    node = _locate_call_node(frame)

    return ast.unparse(node) if node is not None else None


def get_callarg_sources(
    num_args: int,
    *,
    extra_frames: int = 0,
) -> tuple[str | None, ...]:
    if not num_args:
        return ()

    frame = _curr_frame(extra_frames + 3)
    node = _locate_call_node(frame)

    if node is None or len(node.args) != num_args:
        return (None,) * num_args

    return tuple(
        None
        if isinstance(arg, ast.Constant)  # no arg names for constants like 123, "hello", None
        else ast.unparse(arg)  # reconstruct source text for variables and expressions
        for arg in node.args
    )
