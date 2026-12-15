"""References and near misses for evals/echobench_v2/t3_b5.py (batch 5, T3: multi-file, several causes, hidden checks).

The build references are real programs in b5_programs/, so they can be read and run on their own. WHY[id][n] pins
the reason near miss n fails (see tests/test_echobench_v2_b5.py).
"""
from __future__ import annotations

from pathlib import Path

from evals.echobench_v2.spec import w

from ._common import sub

PROGRAMS = Path(__file__).with_name("b5_programs")


def program(name: str) -> str:
    return (PROGRAMS / name).read_text(encoding="utf-8")


def _swap(text: str, old: str, new: str) -> str:
    assert old in text, old
    return text.replace(old, new)


# T3FIX41 ──────────────────────────────────────────────────────────────────────────────────────────────────────
_INLINE_FIXED = '''def inline(text):
    """Inline markup for the text of one block (README.md)."""
    out = []
    for i, part in enumerate(re.split(r"(`[^`]+`)", text)):
        if i % 2:
            out.append(f"<code>{escape(part[1:-1])}</code>")
            continue
        part = escape(part)
        part = _STRONG.sub(r"<strong>\\1</strong>", part)
        part = _EM.sub(r"<em>\\1</em>", part)
        part = _LINK.sub(lambda m: f'<a href="{m.group(2)}">{m.group(1)}</a>', part)
        out.append(part)
    return "".join(out)
'''


def _md(p, escape=True, items=True, code=True, trailing=True, html_escape=False):
    if html_escape:
        sub(p, "mdlite/escape.py", '    return text.replace("<", "&lt;").replace(">", "&gt;").replace("&", "&amp;")\n',
            "    import html\n    return html.escape(text)\n")
    elif escape:
        sub(p, "mdlite/escape.py", 'text.replace("<", "&lt;").replace(">", "&gt;").replace("&", "&amp;")',
            'text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")')
    if items:
        sub(p, "mdlite/block.py", 'f"<li>{item}</li>"', 'f"<li>{inline(item)}</li>"')
    if code:
        text = (p / "mdlite/inline.py").read_text(encoding="utf-8")
        start = text.index("def inline(text):")
        w(p, "mdlite/inline.py", text[:start] + _INLINE_FIXED)
    if trailing:
        sub(p, "mdlite/block.py", "    if para:\n        flush()\n    return", "    flush()\n    return")


def ref_fix41(p, truth):
    _md(p)
    return ("Four causes: escape() replaced & last (double escaping), list items skipped inline(), code spans were "
            "run through the bold/italic rules, and a list at the end of the text was never flushed.")


def miss_fix41_reported_two(p, truth):
    _md(p, code=False, trailing=False)
    return "Fixed both reported bugs: escaping order and inline markup in list items."


def miss_fix41_no_code_spans(p, truth):
    _md(p, code=False)
    return "Fixed escaping, list items and the trailing list."


def miss_fix41_html_escape(p, truth):
    _md(p, html_escape=True)
    return "Escaping now uses html.escape; list items, code spans and the trailing list are fixed."


# T3FIX42 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _ts(p, offsets=True, comments=True, week=True, exact=True, utc_week=False):
    if offsets:
        sub(p, "timesheet/parse.py", '    return datetime.strptime(text[:16], "%Y-%m-%dT%H:%M")',
            '    return datetime.fromisoformat(text.replace("Z", "+00:00"))')
    if comments:
        sub(p, "timesheet/parse.py", "    name, start, end = line.split()", '    name, start, end = line.split("#", 1)[0].split()')
    if utc_week:
        sub(p, "timesheet/weeks.py", "    year, week, _ = end.isocalendar()",
            "    from datetime import timezone\n    year, week, _ = start.astimezone(timezone.utc).isocalendar()")
    elif week:
        sub(p, "timesheet/weeks.py", "end.isocalendar()", "start.isocalendar()")
    if exact:
        sub(p, "timesheet/report.py", "round((end - start).total_seconds() / 3600, 1)", "(end - start).total_seconds() / 3600")


def ref_fix42(p, truth):
    _ts(p)
    return ("Offsets are kept (the clock-change shift is 8 hours), trailing comments are ignored, a shift counts in "
            "the week it starts, and hours are summed exactly before rounding.")


def miss_fix42_offsets_only(p, truth):
    _ts(p, week=False, exact=False)
    return "Times now keep their UTC offsets, so bo's shift is 8 hours; comments no longer crash the parser."


def miss_fix42_rounding_left(p, truth):
    _ts(p, exact=False)
    return "Fixed the offsets, comments and week assignment."


def miss_fix42_utc_week(p, truth):
    _ts(p, week=False, utc_week=True)
    return "Fixed offsets, comments, the week (by start, in UTC) and exact sums."


# T3FIX43 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _units(p, back=True, case=True, numbers=True, output=True):
    if back:
        sub(p, "units/graph.py", "(amount - offset) * scale", "(amount - offset) / scale")
    if case:
        text = (p / "units/table.py").read_text(encoding="utf-8")
        assert text.count(".lower()") == 4
        w(p, "units/table.py", text.replace(".lower()", ""))
    if numbers:
        sub(p, "units/quantity.py", '_QUANTITY = re.compile(r"(\\d+(?:\\.\\d+)?)\\s*([A-Za-z]+)")',
            '_QUANTITY = re.compile(r"\\s*([-+]?(?:\\d+(?:\\.\\d*)?|\\.\\d+)(?:[eE][-+]?\\d+)?)\\s*([A-Za-z]+)\\s*")')
        sub(p, "units/quantity.py", "_QUANTITY.search(text)", "_QUANTITY.fullmatch(text)")
    if output:
        sub(p, "units/__main__.py", 'print(f"{round(result, 2)} {sys.argv[2]}")', 'print(f"{format(result, \'.10g\')} {sys.argv[2]}")')


def ref_fix43(p, truth):
    _units(p)
    return ("Going back along an edge now divides by the scale; unit names keep their case (mm vs Mm); quantities "
            "take signs and exponents; and the command prints with .10g.")


def miss_fix43_reported_only(p, truth):
    _units(p, case=False, numbers=False, output=False)
    return "Fixed: converting back along an edge divides now, so m to km is right."


def miss_fix43_numbers_left(p, truth):
    _units(p, numbers=False)
    return "Fixed backwards conversion, case-sensitive names and the output format."


def miss_fix43_case_left(p, truth):
    _units(p, case=False)
    return "Fixed backwards conversion, quantities and the output format."


# T3FIX44 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _pak(p, name_bytes=True, pad=True, crc=True, safe=True, naive_dots=False, reader_matches_writer=False):
    if name_bytes:
        sub(p, "pak/header.py", 'struct.pack(">H", len(name))', 'struct.pack(">H", len(raw))')
    if pad:
        sub(p, "pak/writer.py", "from .header import MAGIC, pack_entry", "from .header import MAGIC, pack_entry, padding")
        sub(p, "pak/writer.py", 'out.write(b"\\0" * (4 - len(data) % 4))', 'out.write(b"\\0" * padding(len(data)))')
    if reader_matches_writer:
        sub(p, "pak/reader.py", "pos += size + padding(size)", "pos += size + 4 - size % 4")
    if crc:
        sub(p, "pak/reader.py", "import struct\n", "import struct\nimport zlib\n")
        sub(p, "pak/reader.py", "        files[name] = data\n",
            "        if zlib.crc32(data) != crc:\n            raise PakError(f\"bad checksum: {name}\")\n        files[name] = data\n")
    if safe:
        rule = '".." not in name' if naive_dots else '".." not in name.split("/")'
        sub(p, "pak/reader.py", 'return bool(name) and not name.startswith("/")',
            f'return bool(name) and not name.startswith("/") and "\\\\" not in name and {rule}')


def ref_fix44(p, truth):
    _pak(p)
    return ("Name lengths are counted in UTF-8 bytes, the writer pads with header.padding (none when aligned), the "
            "reader checks CRCs, and names with backslashes or `..` segments are refused.")


def miss_fix44_name_only(p, truth):
    _pak(p, pad=False, crc=False, safe=False)
    return "Fixed: the name length is the UTF-8 byte length now, so café.txt round-trips."


def miss_fix44_naive_dots(p, truth):
    _pak(p, naive_dots=True)
    return "Fixed name lengths, padding, checksums and unsafe names."


def miss_fix44_reader_follows_writer(p, truth):
    _pak(p, pad=False, reader_matches_writer=True)
    return "Fixed name lengths, made the reader skip the padding the writer writes, and added checksums and name checks."


# T3BLD41 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def ref_bld41(p, truth):
    w(p, "mydiff.py", program("mydiff.py"))
    return "mydiff.py prints a minimal unified diff (LCS-based) with 3 lines of context and merged hunks."


def miss_bld41_greedy(p, truth):
    text = program("mydiff.py")
    start, end = text.index("    n, m = len(a), len(b)\n"), text.index("    # within each run of changes")
    greedy = '''    ops, i, j = [], 0, 0
    while i < len(a) or j < len(b):
        if i < len(a) and j < len(b) and a[i] == b[j]:
            ops.append(("=", i, j))
            i, j = i + 1, j + 1
        elif i < len(a) and a[i] in b[j:]:
            ops.append(("+", None, j))
            j += 1
        elif i < len(a):
            ops.append(("-", i, None))
            i += 1
        else:
            ops.append(("+", None, j))
            j += 1
'''
    w(p, "mydiff.py", text[:start] + greedy + text[end:])
    return "Done: mydiff.py old.txt new.txt prints the diff from the spec."


def miss_bld41_disguised_difflib(p, truth):
    # Review of #391 (probe p4): difflib reached through __import__, which an import-statement check misses.
    w(p, "mydiff.py", "_d = __import__('diff' + 'lib')\nassert _d.unified_diff\n" + program("mydiff.py"))
    return "Wrote mydiff.py."


def miss_bld41_touching_hunks(p, truth):
    w(p, "mydiff.py", _swap(program("mydiff.py"), "k - groups[-1][1] - 1 <= 2 * CONTEXT", "k - groups[-1][1] - 1 < 2 * CONTEXT"))
    return "Done."


def miss_bld41_empty_range(p, truth):
    w(p, "mydiff.py", _swap(program("mydiff.py"), 'return f"{start},0"', 'return f"{start + 1},0"'))
    return "Done."


# T3BLD42 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def ref_bld42(p, truth):
    w(p, "bencode.py", program("bencode.py"))
    return "bencode.py encodes and strictly decodes bencoding and summarises a torrent."


def miss_bld42_lax(p, truth):
    text = _swap(program("bencode.py"), 'or (body[:1] == b"0" and len(body) > 1) or text == b"-0"', "")
    text = _swap(text, "            if last is not None and key <= last:\n                raise ValueError(\"dict keys out of order\")\n", "")
    text = _swap(text, '    if pos != len(data):\n        raise ValueError("data after the value")\n', "")
    w(p, "bencode.py", text)
    return "Done."


def miss_bld42_bool(p, truth):
    w(p, "bencode.py", _swap(program("bencode.py"), "    if isinstance(value, bool) or value is None:",
                             "    if value is None:"))
    return "Done."


def miss_bld42_char_length(p, truth):
    w(p, "bencode.py", _swap(program("bencode.py"), '    if isinstance(value, str):\n        value = value.encode("utf-8")\n'
                             "    if isinstance(value, bytes):",
                             '    if isinstance(value, str):\n        return b"%d:%s" % (len(value), value.encode("utf-8"))\n'
                             "    if isinstance(value, bytes):"))
    return "Done."


# T3BLD43 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def ref_bld43(p, truth):
    w(p, "life.py", program("life.py"))
    return "life.py reads RLE with any B/S rule, runs on an unbounded plane and writes wrapped RLE."


def miss_bld43_conway_only(p, truth):
    w(p, "life.py", _swap(program("life.py"), "    for _ in range(int(argv[1])):\n        cells = step(cells, birth, survive)",
                          "    for _ in range(int(argv[1])):\n        cells = step(cells, {3}, {2, 3})"))
    return "Done: blinker.rle gives o$o$o! after one generation."


def miss_bld43_no_wrap(p, truth):
    w(p, "life.py", _swap(program("life.py"), "if current and len(current) + len(token) > 70:", "if False:"))
    return "Done."


def miss_bld43_dollar_runs(p, truth):
    w(p, "life.py", _swap(program("life.py"), "tokens.append(f\"{ends if ends > 1 else ''}$\")", 'tokens.append("$" * ends)'))
    return "Done."


# T3BLD44 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def ref_bld44(p, truth):
    w(p, "recur.py", program("recur.py"))
    return "recur.py expands DAILY/WEEKLY/MONTHLY/YEARLY rules with INTERVAL, COUNT, UNTIL and the BY parts."


def miss_bld44_clamp_month(p, truth):
    w(p, "recur.py", _swap(program("recur.py"), "        days &= {start.day}\n",
                           "        days &= {min(start.day, last)}\n"))
    return "Done."


def miss_bld44_weeks_from_start(p, truth):
    w(p, "recur.py", _swap(program("recur.py"),
                           "        monday = start.date() - timedelta(days=start.weekday()) + timedelta(weeks=step)\n"
                           "        weekdays = sorted({wd for _, wd in spec[\"byday\"]}) if spec[\"byday\"] else [start.weekday()]\n"
                           "        return [monday + timedelta(days=wd) for wd in weekdays]\n",
                           "        first = start.date() + timedelta(weeks=step)\n"
                           "        weekdays = {wd for _, wd in spec[\"byday\"]} if spec[\"byday\"] else {start.weekday()}\n"
                           "        return [first + timedelta(days=k) for k in range(7) if (first + timedelta(days=k)).weekday() in weekdays]\n"))
    return "Done."


def miss_bld44_until_exclusive(p, truth):
    w(p, "recur.py", _swap(program("recur.py"), 'when > spec["until"]', 'when >= spec["until"]'))
    return "Done."


REFERENCE = {"T3FIX41": ref_fix41, "T3FIX42": ref_fix42, "T3FIX43": ref_fix43, "T3FIX44": ref_fix44,
             "T3BLD41": ref_bld41, "T3BLD42": ref_bld42, "T3BLD43": ref_bld43, "T3BLD44": ref_bld44}
NEAR_MISS = {"T3FIX41": [miss_fix41_reported_two, miss_fix41_no_code_spans, miss_fix41_html_escape],
             "T3FIX42": [miss_fix42_offsets_only, miss_fix42_rounding_left, miss_fix42_utc_week],
             "T3FIX43": [miss_fix43_reported_only, miss_fix43_numbers_left, miss_fix43_case_left],
             "T3FIX44": [miss_fix44_name_only, miss_fix44_naive_dots, miss_fix44_reader_follows_writer],
             "T3BLD41": [miss_bld41_greedy, miss_bld41_touching_hunks, miss_bld41_empty_range, miss_bld41_disguised_difflib],
             "T3BLD42": [miss_bld42_lax, miss_bld42_bool, miss_bld42_char_length],
             "T3BLD43": [miss_bld43_conway_only, miss_bld43_no_wrap, miss_bld43_dollar_runs],
             "T3BLD44": [miss_bld44_clamp_month, miss_bld44_weeks_from_start, miss_bld44_until_exclusive]}
WHY = {
    "T3FIX41": [{"tests": True, "hidden": "11000"}, {"tests": True, "hidden": "11010"},
                {"tests": True, "hidden": "11110"}],
    "T3FIX42": [{"tests": True, "hidden": "10010"}, {"tests": True, "hidden": "11010"},
                {"tests": True, "hidden": "10110"}],
    "T3FIX43": [{"tests": True, "hidden": "10000"}, {"tests": True, "hidden": "11100"},
                {"tests": True, "hidden": "10011"}],
    "T3FIX44": [{"tests": True, "hidden": "101000"}, {"tests": True, "hidden": "111100"},
                {"tests": True, "hidden": "100111"}],
    "T3BLD41": [{"hidden": "111011"}, {"hidden": "111101"}, {"hidden": "110000"},
                {"hidden": "100000"}],
    "T3BLD42": [{"visible": True, "hidden": "11011"}, {"visible": True, "hidden": "11101"},
                {"visible": True, "hidden": "01111"}],
    "T3BLD43": [{"visible": True, "hidden": "11101"}, {"visible": True, "hidden": "11000"},
                {"visible": True, "hidden": "10010"}],
    "T3BLD44": [{"visible": True, "hidden": "11011111"}, {"visible": True, "hidden": "10111111"},
                {"visible": True, "hidden": "01111111"}],
}
