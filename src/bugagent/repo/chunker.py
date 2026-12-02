from dataclasses import dataclass
from pathlib import Path

from tree_sitter_language_pack import get_parser


LANGUAGES = {".py": "python", ".js": "javascript", ".ts": "typescript", ".tsx": "tsx"}

SYMBOL_TYPES = {
    "function_definition": "function",
    "class_definition": "class",
    "function_declaration": "function",
    "class_declaration": "class",
    "method_definition": "method"}


# Top-level nodes that only wrap a symbol (decorators, `export`).
WRAPPER_TYPES = {"decorated_definition", "export_statement"}

MODULE_TYPE = "module"

MAX_LINES = 60


@dataclass
class Chunk:
    """A chunk of code with its symbol name/type.

    Functions, methods and classes carry their name. Module-level code
    (imports, constants) has symbol_type "module" and is named after the
    file without its extension, e.g. "sessions" for sessions.py.
    """
    file_path: Path
    start_line: int
    end_line: int
    symbol_name: str | None
    symbol_type: str
    text: str


def _start_row(node) -> int:
    """First row of a symbol, counting the decorators written above it."""
    if node.parent is not None and node.parent.type == "decorated_definition":
        return node.parent.start_point[0]  # Python: @decorator wraps the def

    start = node.start_point[0]
    sibling = node.prev_named_sibling
    while sibling is not None and sibling.type == "decorator":  # JS / TS
        start = sibling.start_point[0]
        sibling = sibling.prev_named_sibling
    return start


def _class_end_row(node, start_row: int, lines: list[str]) -> int:
    """Last row of the class's own lines: header, docstring and attributes.

    Stops before the first method or nested class, which get their own chunks.
    A class with no such member keeps its full range.
    """
    body = node.child_by_field_name("body")
    members = body.named_children if body is not None else []
    for member in members:
        symbol = member
        if member.type == "decorated_definition":
            symbol = member.child_by_field_name("definition")
        if symbol is None or symbol.type not in SYMBOL_TYPES:
            continue

        end_row = _start_row(symbol) - 1
        while end_row > start_row and not lines[end_row].strip():
            end_row -= 1  # drop the blank lines left before the member
        return max(end_row, start_row)

    return node.end_point[0]


def _holds_symbol(node) -> bool:
    """True if a top-level node is a function/class, or just wraps one."""
    if node.type in SYMBOL_TYPES:
        return True
    if node.type in WRAPPER_TYPES:
        return any(child.type in SYMBOL_TYPES for child in node.named_children)
    return False


def _module_ranges(root) -> list[tuple[int, int]]:
    """Row ranges of module-level code: imports, constants, other statements.

    Each run of top-level statements between two functions/classes is one
    range. A run made only of comments is skipped.
    """
    ranges: list[tuple[int, int]] = []
    run: list = []

    def flush() -> None:
        if any(node.type != "comment" for node in run):
            ranges.append((run[0].start_point[0], run[-1].end_point[0]))
        run.clear()

    for child in root.named_children:
        if _holds_symbol(child):
            flush()
        else:
            run.append(child)
    flush()
    return ranges


def chunk_file(repo: Path, rel_path: Path) -> list[Chunk]:
    """Parse a file and return its chunks, ordered by start line.

    - function / method: one chunk each, decorators included.
    - class: only the class's own lines; each method is a separate chunk.
    - module: imports, constants and other top-level code between symbols.

    Anything longer than MAX_LINES is split into MAX_LINES pieces.
    """
    ext = rel_path.suffix
    if ext not in LANGUAGES:
        return []

    source = (repo / rel_path).read_bytes()
    tree = get_parser(LANGUAGES[ext]).parse(source)
    lines = source.decode("utf-8", errors="replace").splitlines()
    chunks: list[Chunk] = []

    def add(start_row: int, end_row: int, symbol_name: str | None, symbol_type: str) -> None:
        for chunk_start in range(start_row, end_row + 1, MAX_LINES):
            chunk_end = min(chunk_start + MAX_LINES - 1, end_row)
            chunks.append(Chunk(
                file_path=rel_path,
                start_line=chunk_start + 1,
                end_line=chunk_end + 1,
                symbol_name=symbol_name,
                symbol_type=symbol_type,
                text="\n".join(lines[chunk_start:chunk_end + 1])))

    def walk(node):
        if node.type in SYMBOL_TYPES:
            symbol_type = SYMBOL_TYPES[node.type]
            name_node = node.child_by_field_name("name")
            symbol_name = name_node.text.decode("utf-8") if name_node else None
            start_row = _start_row(node)
            end_row = node.end_point[0]
            if symbol_type == "class":
                end_row = _class_end_row(node, start_row, lines)
            add(start_row, end_row, symbol_name, symbol_type)

        for child in node.children:
            walk(child)

    walk(tree.root_node)

    for start_row, end_row in _module_ranges(tree.root_node):
        add(start_row, end_row, rel_path.stem, MODULE_TYPE)

    chunks.sort(key=lambda chunk: chunk.start_line)
    return chunks
