from pathlib import Path

from bugagent.repo.chunker import MAX_LINES, Chunk, chunk_file

PY_SOURCE = '''import os

X = 1


def top(a):
    return a


class Foo:
    """doc"""

    def m1(self):
        return 1

    def m2(self):
        return 2
'''

TS_SOURCE = """export function f(a: number) { return a; }

class K {
  m() { return 1; }
}
"""


def _write(repo: Path, name: str, source: str) -> Path:
    (repo / name).write_text(source)
    return Path(name)


def _by_name(chunks: list[Chunk]) -> dict[str | None, Chunk]:
    return {c.symbol_name: c for c in chunks}


def test_unsupported_extension_returns_no_chunks(tmp_path: Path):
    assert chunk_file(tmp_path, _write(tmp_path, "notes.md", "# hi\n")) == []


def test_python_functions_classes_and_nested_methods(tmp_path: Path):
    rel = _write(tmp_path, "a.py", PY_SOURCE)

    chunks = _by_name(chunk_file(tmp_path, rel))

    assert set(chunks) == {"a", "top", "Foo", "m1", "m2"}
    assert chunks["top"].symbol_type == "function"
    assert chunks["Foo"].symbol_type == "class"
    assert all(c.file_path == rel for c in chunks.values())


def test_line_numbers_are_one_based_and_match_text(tmp_path: Path):
    rel = _write(tmp_path, "a.py", PY_SOURCE)
    lines = PY_SOURCE.splitlines()

    for chunk in chunk_file(tmp_path, rel):
        expected = "\n".join(lines[chunk.start_line - 1:chunk.end_line])
        assert chunk.text == expected

    top = _by_name(chunk_file(tmp_path, rel))["top"]
    assert (top.start_line, top.end_line) == (6, 7)
    assert top.text == "def top(a):\n    return a"


def test_typescript_function_class_and_method(tmp_path: Path):
    rel = _write(tmp_path, "b.ts", TS_SOURCE)

    chunks = _by_name(chunk_file(tmp_path, rel))

    assert chunks["f"].symbol_type == "function"
    assert chunks["K"].symbol_type == "class"
    assert chunks["m"].symbol_type == "method"


def test_long_function_is_split_into_max_lines_pieces(tmp_path: Path):
    body = "".join(f"    x{i} = {i}\n" for i in range(MAX_LINES + 10))
    rel = _write(tmp_path, "long.py", f"def big():\n{body}")

    chunks = chunk_file(tmp_path, rel)

    assert [(c.start_line, c.end_line) for c in chunks] == [
        (1, MAX_LINES),
        (MAX_LINES + 1, MAX_LINES + 11),
    ]
    assert all(c.symbol_name == "big" for c in chunks)
    assert all(c.end_line - c.start_line + 1 <= MAX_LINES for c in chunks)


DECORATED_PY_SOURCE = '''@register
class Foo(Base):
    """doc"""

    limit = 3

    @staticmethod
    def m1():
        return 1

    def m2(self):
        return 2
'''

DECORATED_TS_SOURCE = """@Comp()
export class K extends B {
  private x = 1;

  @dec()
  m() { return 1; }
}
"""


def test_class_chunk_stops_before_first_method(tmp_path: Path):
    rel = _write(tmp_path, "a.py", PY_SOURCE)

    foo = _by_name(chunk_file(tmp_path, rel))["Foo"]

    assert (foo.start_line, foo.end_line) == (10, 11)
    assert foo.text == 'class Foo:\n    """doc"""'


def test_class_chunk_keeps_attributes_and_decorators_go_with_their_symbol(tmp_path: Path):
    rel = _write(tmp_path, "a.py", DECORATED_PY_SOURCE)

    chunks = _by_name(chunk_file(tmp_path, rel))

    assert (chunks["Foo"].start_line, chunks["Foo"].end_line) == (1, 5)
    assert chunks["Foo"].text.endswith("limit = 3")
    assert "def " not in chunks["Foo"].text
    assert (chunks["m1"].start_line, chunks["m1"].end_line) == (7, 9)
    assert chunks["m1"].text.startswith("    @staticmethod")
    assert (chunks["m2"].start_line, chunks["m2"].end_line) == (11, 12)


def test_class_without_methods_is_one_whole_chunk(tmp_path: Path):
    rel = _write(tmp_path, "a.py", "class Cfg:\n    a = 1\n    b = 2\n")

    chunks = chunk_file(tmp_path, rel)

    assert [(c.symbol_name, c.start_line, c.end_line) for c in chunks] == [("Cfg", 1, 3)]


def test_class_with_long_methods_gives_a_single_class_chunk(tmp_path: Path):
    body = "".join(f"        x{i} = {i}\n" for i in range(MAX_LINES * 2))
    rel = _write(tmp_path, "a.py", f"class Big:\n    def run(self):\n{body}")

    chunks = chunk_file(tmp_path, rel)

    class_chunks = [c for c in chunks if c.symbol_type == "class"]
    assert [(c.start_line, c.end_line) for c in class_chunks] == [(1, 1)]
    assert len([c for c in chunks if c.symbol_name == "run"]) == 3


def test_typescript_class_chunk_stops_before_first_method(tmp_path: Path):
    rel = _write(tmp_path, "b.ts", DECORATED_TS_SOURCE)

    chunks = _by_name(chunk_file(tmp_path, rel))

    assert (chunks["K"].start_line, chunks["K"].end_line) == (1, 3)
    assert chunks["K"].text.endswith("private x = 1;")
    assert (chunks["m"].start_line, chunks["m"].end_line) == (5, 6)


def _module_chunks(chunks: list[Chunk]) -> list[Chunk]:
    return [c for c in chunks if c.symbol_type == "module"]


def test_imports_and_constants_go_into_a_module_chunk(tmp_path: Path):
    rel = _write(tmp_path, "a.py", PY_SOURCE)

    chunks = chunk_file(tmp_path, rel)
    module = _module_chunks(chunks)

    assert [(c.start_line, c.end_line, c.symbol_name) for c in module] == [(1, 3, "a")]
    assert module[0].text == "import os\n\nX = 1"
    assert chunks[0] is module[0]
    assert [c.start_line for c in chunks] == sorted(c.start_line for c in chunks)


def test_module_code_between_symbols_gets_its_own_chunk(tmp_path: Path):
    source = (
        '"""Module doc."""\n'
        "import os\n"
        "\n"
        "def f():\n"
        "    return 1\n"
        "\n"
        "LIMIT = 3\n"
        "try:\n"
        "    import json\n"
        "except ImportError:\n"
        "    json = None\n"
        "\n"
        "class K:\n"
        "    pass\n"
    )
    rel = _write(tmp_path, "a.py", source)

    module = _module_chunks(chunk_file(tmp_path, rel))

    assert [(c.start_line, c.end_line) for c in module] == [(1, 2), (7, 11)]
    assert all("def f" not in c.text and "class K" not in c.text for c in module)


def test_no_module_chunk_for_comments_only_or_symbols_only(tmp_path: Path):
    rel = _write(tmp_path, "a.py", "# helper\ndef f():\n    return 1\n")

    chunks = chunk_file(tmp_path, rel)

    assert [c.symbol_name for c in chunks] == ["f"]


def test_long_module_section_is_split(tmp_path: Path):
    source = "".join(f"C{i} = {i}\n" for i in range(MAX_LINES + 5))
    rel = _write(tmp_path, "a.py", source)

    module = _module_chunks(chunk_file(tmp_path, rel))

    assert [(c.start_line, c.end_line) for c in module] == [
        (1, MAX_LINES),
        (MAX_LINES + 1, MAX_LINES + 5),
    ]


def test_typescript_imports_and_constants_module_chunk(tmp_path: Path):
    source = (
        'import { a } from "./a";\n'
        "export const LIMIT = 3;\n"
        "\n"
        "export function f() { return a; }\n"
        "\n"
        "@Comp()\n"
        "export class K {}\n"
    )
    rel = _write(tmp_path, "b.ts", source)

    chunks = chunk_file(tmp_path, rel)
    module = _module_chunks(chunks)

    assert [(c.start_line, c.end_line) for c in module] == [(1, 2)]
    assert module[0].text.endswith("export const LIMIT = 3;")
    assert {c.symbol_name for c in chunks} == {"b", "f", "K"}


def test_module_chunk_is_named_after_the_file_without_extension(tmp_path: Path):
    (tmp_path / "pkg").mkdir()
    rel = _write(tmp_path, "pkg/sessions.py", "import os\n\nLIMIT = 3\n")

    chunks = chunk_file(tmp_path, rel)

    assert [(c.symbol_type, c.symbol_name) for c in chunks] == [("module", "sessions")]
