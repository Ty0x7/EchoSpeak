"""#248: a long file read without a range answers with the file's map and its opening lines (lean_read_outline_first).

Found in the 12 December RR1 runs at 32K (campaign round 2, why_reread.py). Only 1-2 re-read calls per case asked for
lines the model could still see. The rest re-fetched what the harness had dropped: the middle of a 400-line page
over 14,000 characters (a read_output call), older pages trimmed inside the turn to "Outline: L8 class Product"
(built only from lines 1-400, so the function at line 505 the model needed wasn't named), and earlier turns' pages.
A default page of catalog.py is ~17K characters (~5K tokens) of a ~12-16K-token working budget, and is mostly a data
table the task never needs.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from agent.lean import coding, read_outline


def _catalog(n_products: int = 485) -> str:
    lines = ['"""Product catalog."""', "from __future__ import annotations", "", "from dataclasses import dataclass", "",
             "", "@dataclass(frozen=True)", "class Product:", "    sku: str", "    price_cents: int", "", "", "",
             "# One entry per product.", "", "", "", "", "PRODUCTS = {"]
    lines += [f'    "SKU-{i:04d}": Product("SKU-{i:04d}", {100 + i}),' for i in range(n_products)]
    lines += ["}", "", "", "def lookup(sku: str) -> Product:", "    return PRODUCTS[sku]", "", "",
              "def unit_price_cents(sku: str, qty: int) -> int:", "    product = lookup(sku)",
              "    return product.price_cents * qty", ""]
    return "\n".join(lines) + "\n"


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setattr(coding, "_resolve", lambda path, read=False: (tmp_path / path, ""))
    (tmp_path / "catalog.py").write_text(_catalog())
    (tmp_path / "small.py").write_text("".join(f"def f{i}():\n    return {i}\n\n" for i in range(40)))
    return tmp_path


def test_a_long_file_read_without_a_range_gives_its_map_and_opening_lines(project, monkeypatch):
    monkeypatch.setenv("LEAN_READ_OUTLINE_FIRST", "1")
    out = coding.file_read({"path": "catalog.py"})
    total = len(_catalog().splitlines())
    assert out.splitlines()[0].endswith(f"catalog.py ({total} lines)")
    map_line = next(line for line in out.splitlines() if line.startswith("Map: "))
    source = _catalog().splitlines()
    start = source.index("PRODUCTS = {") + 1
    end = start + 1 + source[start:].index("}")  # the closing line, 1-based
    unit = next(n for n, line in enumerate(source, 1) if line.startswith("def unit_price_cents"))
    assert f"L{start}-{end} PRODUCTS" in map_line   # the data table, as one block
    assert f"L{unit} unit_price_cents()" in map_line  # a definition past the first page is named
    parsed = read_outline.parse(out)
    assert parsed is not None and parsed[2][0][0] == 1 and len(parsed[2]) <= 60  # numbered opening lines only
    assert "offset=" in out and "file_search" in out
    assert len(out) < 4000, len(out)


def test_a_range_read_and_a_short_file_are_unchanged(project, monkeypatch):
    monkeypatch.setenv("LEAN_READ_OUTLINE_FIRST", "1")
    page = coding.file_read({"path": "catalog.py", "offset": 500, "limit": 20})
    assert "Map: " not in page and read_outline.parse(page)[2][0][0] == 500
    explicit = coding.file_read({"path": "catalog.py", "limit": 400})
    assert "Map: " not in explicit and len(read_outline.parse(explicit)[2]) == 400
    small = coding.file_read({"path": "small.py"})
    assert "Map: " not in small and len(read_outline.parse(small)[2]) == 120


def test_on_by_default_and_the_setting_turns_it_off(project, monkeypatch):
    monkeypatch.delenv("LEAN_READ_OUTLINE_FIRST", raising=False)
    assert "Map: " in coding.file_read({"path": "catalog.py"})
    monkeypatch.setenv("LEAN_READ_OUTLINE_FIRST", "0")
    out = coding.file_read({"path": "catalog.py"})
    assert "Map: " not in out and len(read_outline.parse(out)[2]) == 400


def test_a_trimmed_map_read_keeps_the_whole_file_map(project, monkeypatch):
    monkeypatch.setenv("LEAN_READ_OUTLINE_FIRST", "1")
    out = coding.file_read({"path": "catalog.py"})
    short = read_outline.summary(out, "trimmed", max_chars=400)
    assert short is not None and "unit_price_cents" in short and len(short) <= 450, short


def test_look_alike_definitions_collapse_so_the_unique_code_stays_on_the_map(tmp_path, monkeypatch):
    """RR1's pricing.py: 80 generated tax notes and footers pushed order_total_cents past the map's limit."""
    monkeypatch.setattr(coding, "_resolve", lambda path, read=False: (tmp_path / path, ""))
    monkeypatch.setenv("LEAN_READ_OUTLINE_FIRST", "1")
    body = "".join(f"def tax_note_{r}_{i}():\n    return '{r}'\n\n\ndef invoice_footer_{r}_{i}():\n    return ''\n\n\n"
                   for i in range(16) for r in ("north", "south", "east", "west", "central"))
    (tmp_path / "pricing.py").write_text(body + "def order_total_cents(lines):\n    return sum(lines)\n")
    map_line = next(l for l in coding.file_read({"path": "pricing.py"}).splitlines() if l.startswith("Map: "))
    assert "tax_note_*() ×80" in map_line and "invoice_footer_*() ×80" in map_line
    assert "order_total_cents()" in map_line and "more (file_search" not in map_line
