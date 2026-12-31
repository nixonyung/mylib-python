import ast
import inspect
from functools import lru_cache
from pathlib import Path
from types import CodeType, FrameType

# (lineno, end_lineno, col_offset, end_col_offset) returned by CodeType.co_positions()
# TODO: prefer namedtuple since it becomes public
type CodePosition = tuple[
    int | None,  # line
    int | None,  # end_line
    int | None,  # col
    int | None,  # end_col
]


@lru_cache(maxsize=64)
def _parse_file_ast(filename: str) -> ast.Module | None:
    try:
        return ast.parse(Path(filename).read_bytes(), filename=filename)
    except OSError, SyntaxError:
        return None


@lru_cache(maxsize=256)  # cache by function/module
def _code_positions(code: CodeType) -> tuple[CodePosition, ...]:
    return tuple(code.co_positions())


def get_frame(skip_frames: int = 0) -> FrameType | None:
    # Frame stack layout (bottom -> top):
    #   [target caller] <- skip_frames=1 (e.g. main() calling log.inspect())
    #   [wrapper]       <- skip_frames=0 (e.g. Logger.inspect() calling get_frame())
    #   [get_frame]     <- inspect.currentframe()
    frame = inspect.currentframe()

    for _ in range(skip_frames + 1):
        frame = frame.f_back if frame else frame

    return frame


def get_code_position(frame: FrameType) -> CodePosition | None:
    # get code positions from the caller's parent function/module
    # (f_code is the compiled CodeType for the frame's parent function/module)
    positions = _code_positions(frame.f_code)

    # locate the code position of the currently executing instruction
    # (f_lasti is the byte offset for the positions, and CPython instructions are 2 bytes each)
    idx = frame.f_lasti // 2

    return positions[idx] if idx < len(positions) else None


@lru_cache(maxsize=256)
def _lookup_call_arg_names(
    tree: ast.Module,
    position: CodePosition,
    num_args: int,
) -> tuple[str | None, ...]:
    line, end_line, col, end_col = position
    if line is None:
        return (None,) * num_args

    target_end = end_line or line

    def search(node: ast.AST) -> ast.Call | None:
        # Nodes without lineno (e.g. `ast.Module`, `Load()` in `x`, `Add()` in `x + 1`) default to (-1, target_end) so they aren't skipped
        node_line: int = getattr(node, "lineno", -1)
        node_end_line: int = getattr(node, "end_lineno", None) or target_end
        # if node does not overlap with position
        if node_line > target_end or node_end_line < line:
            return None

        # Match the exact ast.Call node whose source span equals the active CALL bytecode span
        if (
            isinstance(node, ast.Call)
            and len(node.args) == num_args
            and node.lineno == line
            and node.end_lineno == end_line
            and node.col_offset == col
            and node.end_col_offset == end_col
        ):
            return node

        for child in ast.iter_child_nodes(node):
            if found := search(child):
                return found
        return None

    if call := search(tree):
        return tuple(
            None
            if isinstance(arg, ast.Constant)
            else ast.unparse(arg)  # reconstruct source text for variables and expressions
            for arg in call.args
        )

    return (None,) * num_args


def inspect_call(
    num_args: int,
    *,
    skip_frames: int = 0,
) -> tuple[
    FrameType | None,
    tuple[str | None, ...],
]:
    frame = get_frame(skip_frames + 1)
    if frame is None:
        return None, (None,) * num_args

    if not num_args:
        return frame, ()

    position = get_code_position(frame)
    if position is None:
        return frame, (None,) * num_args

    # f_code.co_filename holds the source path associated with the compiled code object
    tree = _parse_file_ast(frame.f_code.co_filename)
    if tree is None:
        return frame, (None,) * num_args

    return frame, _lookup_call_arg_names(tree, position, num_args)
