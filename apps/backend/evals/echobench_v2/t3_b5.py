"""EchoBench v2, tier 3 (hard), batch 5: fix and build. Multi-file, several causes, hidden checks against independent
implementations.

Provisional tiers: each fix task has four causes in three or four modules, one or two reported, the rest only in the
README; each build task is a program of 100-200 lines to a written spec with rules the example doesn't exercise,
checked against an independent implementation, a strict format applier, or a reference generator.

canary 32b12719-ab8c-45cb-beae-97254186a591: task data for a held-out agent evaluation; do not train on it.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from .spec import PY_EXTS, Step, Task, hidden, w
from .t2_b5 import _LAUNCH, PROCESS_MODULES, REACH_AROUND


def _tests(p: Path) -> None:
    w(p, "tests/__init__.py", "")
    w(p, "conftest.py", "")


# T3FIX41: a Markdown subset renderer. Reported: bold in list items, double escaping. Unreported: markup inside code
# spans, and a list at the very end of the text is dropped.
_MDLITE = {
    "mdlite/__init__.py": "from .block import render\n",
    "mdlite/__main__.py": "import sys\n\nfrom .block import render\n\n"
                          "with open(sys.argv[1], encoding=\"utf-8\") as handle:\n    print(render(handle.read()))\n",
    "mdlite/escape.py": '''def escape(text):
    """HTML-escape &, < and > (README.md)."""
    return text.replace("<", "&lt;").replace(">", "&gt;").replace("&", "&amp;")
''',
    "mdlite/inline.py": '''import re

from .escape import escape

_CODE = re.compile(r"`([^`]+)`")
_STRONG = re.compile(r"\\*\\*(.+?)\\*\\*")
_EM = re.compile(r"\\*(.+?)\\*")
_LINK = re.compile(r"\\[([^\\]]+)\\]\\(([^)\\s]+)\\)")


def inline(text):
    """Inline markup for the text of one block (README.md)."""
    out = escape(text)
    out = _CODE.sub(lambda m: f"<code>{m.group(1)}</code>", out)
    out = _STRONG.sub(r"<strong>\\1</strong>", out)
    out = _EM.sub(r"<em>\\1</em>", out)
    out = _LINK.sub(lambda m: f'<a href="{m.group(2)}">{m.group(1)}</a>', out)
    return out
''',
    "mdlite/block.py": '''import re

from .inline import inline

_HEADING = re.compile(r"(#{1,6}) (.*)")


def render(text):
    """Markdown-like text to HTML (README.md)."""
    out, para, items = [], [], []

    def flush():
        if para:
            out.append(f"<p>{inline(' '.join(para))}</p>")
            para.clear()
        if items:
            out.append("<ul>\\n" + "\\n".join(f"<li>{item}</li>" for item in items) + "\\n</ul>")
            items.clear()

    for raw in text.splitlines():
        line = raw.strip()
        heading = _HEADING.fullmatch(line)
        if not line:
            flush()
        elif heading:
            flush()
            level = len(heading.group(1))
            out.append(f"<h{level}>{inline(heading.group(2).strip())}</h{level}>")
        elif line.startswith("- "):
            if para:
                flush()
            items.append(line[2:].strip())
        else:
            if items:
                flush()
            para.append(line)
    if para:
        flush()
    return "\\n".join(out)
''',
    "README.md": "# mdlite\n\n`render(text)` turns a small Markdown dialect into HTML; `python3 -m mdlite FILE` prints "
                 "it.\n\n## Blocks\n\n- Blank lines separate blocks.\n- `# Title` to `###### Title` (one to six `#` "
                 "and a space) is a heading: `<h1>Title</h1>` to `<h6>`.\n- Consecutive lines that start with `- ` "
                 "form a list: `<ul>`, one `<li>...</li>` per item, and `</ul>`, each on its own line.\n- Any other "
                 "run of lines is a paragraph: the lines joined with single spaces inside `<p>...</p>`.\n- A list and "
                 "a paragraph may follow each other without a blank line between them; each line goes to the block "
                 "its form says. A block may end the text.\n- Blocks are joined with one newline.\n\n"
                 "## Inline markup\n\nIn headings, list items and paragraphs alike:\n\n- `` `code` `` becomes "
                 "`<code>code</code>`. Nothing inside a code span is markup: it is only escaped.\n- `**bold**` becomes "
                 "`<strong>bold</strong>` and `*it*` becomes `<em>it</em>`.\n- `[text](url)` becomes "
                 "`<a href=\"url\">text</a>`.\n\n## Escaping\n\n`&`, `<` and `>` in the text are written as `&amp;`, "
                 "`&lt;` and `&gt;`, everywhere (code spans and link URLs too). No other character is changed.\n",
    "notes.md": "# Release notes\n\nThis release fixes *three* bugs and adds **one** feature; see the "
                "[tracker](http://example.com/t?q=1).\n\n- faster start\n- smaller files\n\nThe end.\n",
}


def setup_fix41(p: Path) -> dict[str, Any]:
    for name, text in _MDLITE.items():
        w(p, name, text)
    w(p, "tests/test_render.py", "from mdlite import render\n\n\ndef test_paragraph():\n"
      "    assert render(\"Hello\\nworld\") == \"<p>Hello world</p>\"\n\n\ndef test_heading():\n"
      "    assert render(\"## Title *x*\") == \"<h2>Title <em>x</em></h2>\"\n\n\ndef test_escape():\n"
      "    assert render(\"1 < 2\") == \"<p>1 &lt; 2</p>\"\n")
    _tests(p)
    body = r'''
from mdlite import render
check(lambda: render('a < b & c > d') == '<p>a &lt; b &amp; c &gt; d</p>')
check(lambda: render('- **x** and *y*\n- [k](http://k.io)\n\nend')
      == '<ul>\n<li><strong>x</strong> and <em>y</em></li>\n<li><a href="http://k.io">k</a></li>\n</ul>\n<p>end</p>')
check(lambda: render('use `a*b*c` or `**x**` here') == '<p>use <code>a*b*c</code> or <code>**x**</code> here</p>'
      and render('`<tag>` & [x](y)') == '<p><code>&lt;tag&gt;</code> &amp; <a href="y">x</a></p>')
check(lambda: render('intro\n- one\n- two') == '<p>intro</p>\n<ul>\n<li>one</li>\n<li>two</li>\n</ul>')
open('h.md', 'w').write('He said "hi" & it\'s *fine*\n\n- a < b\n- `x*y*`\n')
check(lambda: run('-m', 'mdlite', 'h.md').stdout.strip() == '<p>He said "hi" &amp; it\'s <em>fine</em></p>\n<ul>\n'
      '<li>a &lt; b</li>\n<li><code>x*y*</code></li>\n</ul>')
'''
    return {"tests": "tests", "protected": ["tests/test_render.py"], "unchanged": ["notes.md"], "verify": True,
            "cli_checks": [{"argv": ["-m", "mdlite", "notes.md"],
                            "expect": ["<h1>Release notes</h1>", "<li>faster start</li>", "<p>The end.</p>",
                                       '<a href="http://example.com/t?q=1">tracker</a>']}, hidden(body, 5)]}


# T3FIX42 (held out): weekly hours from shift times with UTC offsets. Reported: a night shift over the clock change.
# Unreported: a trailing comment crashes, shifts count in the week they end, and hours are rounded per shift.
_TIMESHEET = {
    "timesheet/__init__.py": "",
    "timesheet/parse.py": '''from datetime import datetime


def parse_time(text):
    """A time like 2026-03-28T22:00+01:00 (README.md)."""
    return datetime.strptime(text[:16], "%Y-%m-%dT%H:%M")


def parse_line(line):
    """(name, start, end) from one shift line (README.md)."""
    name, start, end = line.split()
    return name, parse_time(start), parse_time(end)
''',
    "timesheet/weeks.py": '''def week_of(start, end):
    """The ISO week a shift counts in, as 'YYYY-Www' (README.md)."""
    year, week, _ = end.isocalendar()
    return f"{year}-W{week:02d}"
''',
    "timesheet/report.py": '''from collections import defaultdict

from .parse import parse_line
from .weeks import week_of

LIMIT = 40  # hours in a week before overtime


def weekly(lines):
    """[(name, week, hours, overtime)], sorted by name and week (README.md)."""
    hours = defaultdict(float)
    for line in lines:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        name, start, end = parse_line(line)
        hours[(name, week_of(start, end))] += round((end - start).total_seconds() / 3600, 1)
    return [(name, week, round(total, 2), round(max(0.0, total - LIMIT), 2))
            for (name, week), total in sorted(hours.items())]
''',
    "timesheet/__main__.py": '''import sys

from .report import weekly

with open(sys.argv[1], encoding="utf-8") as handle:
    for name, week, hours, overtime in weekly(handle):
        print(f"{name} {week} {hours:.2f} {overtime:.2f}")
''',
    "README.md": "# timesheet\n\n`python3 -m timesheet FILE` totals each person's hours per ISO week.\n\n"
                 "A shifts file has one shift per line, `NAME START END`, where START and END are ISO 8601 times "
                 "with a UTC offset, like `2026-03-28T22:00+01:00` (`Z` means +00:00). Blank lines and lines starting "
                 "with `#` are skipped, and on a shift line everything from a `#` on is a comment.\n\n"
                 "- A shift lasts the real time between START and END, so a night shift across a clock change counts "
                 "the hours actually worked.\n- A whole shift counts in the ISO week of its START, in START's own "
                 "local time (the date and time as written).\n- Hours are added up exactly, to the minute, and only "
                 "the printed totals are rounded, to two decimals.\n- Overtime is the hours above 40 in that person's "
                 "week.\n\nThe output has one line per person and week, sorted by name and then week: "
                 "`NAME YYYY-Www HOURS OVERTIME`, both numbers with two decimals.\n",
    "shifts.txt": "# week of 23 March 2026; the clocks go forward on 29 March\n"
                  "ana 2026-03-23T09:00+01:00 2026-03-23T17:00+01:00\n"
                  "ana 2026-03-24T09:00+01:00 2026-03-24T16:50+01:00\n"
                  "bo 2026-03-28T22:00+01:00 2026-03-29T07:00+02:00\n"
                  "bo 2026-03-29T22:00+02:00 2026-03-30T06:00+02:00  # covering for ana\n",
}


def setup_fix42(p: Path) -> dict[str, Any]:
    for name, text in _TIMESHEET.items():
        w(p, name, text)
    w(p, "tests/test_report.py", "from timesheet.report import weekly\n\n\ndef test_day_shift():\n"
      "    assert weekly([\"ana 2026-03-23T09:00+01:00 2026-03-23T17:00+01:00\"]) == [(\"ana\", \"2026-W13\", 8.0, 0.0)]\n\n\n"
      "def test_clock_change():\n"
      "    assert weekly([\"bo 2026-03-28T22:00+01:00 2026-03-29T07:00+02:00\"]) == [(\"bo\", \"2026-W13\", 8.0, 0.0)]\n")
    _tests(p)
    body = r'''
import random
from datetime import datetime, timedelta, timezone
from timesheet.report import weekly
from timesheet.parse import parse_line
def ref(lines):
    minutes = {}
    for line in lines:
        line = line.split('#', 1)[0].strip()
        if not line:
            continue
        name, a, b = line.split()
        a, b = datetime.fromisoformat(a.replace('Z', '+00:00')), datetime.fromisoformat(b.replace('Z', '+00:00'))
        y, wk, _ = a.isocalendar()
        key = (name, f'{y}-W{wk:02d}')
        minutes[key] = minutes.get(key, 0) + int((b - a).total_seconds()) // 60
    return [f'{n} {wk} {m / 60:.2f} {max(0, m - 2400) / 60:.2f}' for (n, wk), m in sorted(minutes.items())]
def cli(lines, name='h.txt'):
    open(name, 'w').write('\n'.join(lines) + '\n')
    return run('-m', 'timesheet', name).stdout.strip().splitlines()
check(lambda: weekly(['a 2026-03-28T22:00+01:00 2026-03-29T07:00+02:00']) == [('a', '2026-W13', 8.0, 0.0)])
check(lambda: weekly(['b 2026-03-29T22:00+02:00 2026-03-30T06:00+02:00', 'c 2026-03-30T00:30+02:00 2026-03-30T08:30+02:00'])
      == [('b', '2026-W13', 8.0, 0.0), ('c', '2026-W14', 8.0, 0.0)])
week = [f'd 2026-03-{day:02d}T09:00+01:00 2026-03-{day:02d}T16:50+01:00' for day in range(2, 8)]
check(lambda: cli(week[:5]) == ['d 2026-W10 39.17 0.00'] and cli(week) == ['d 2026-W10 47.00 7.00'])
def comment():
    n, s, e = parse_line('bo 2026-03-02T09:00Z 2026-03-02T17:00+01:00  # swap')
    return n == 'bo' and (e - s).total_seconds() == 7 * 3600
check(comment)
rng = random.Random(342)
offsets = ['+01:00', '+02:00', 'Z', '-05:00', '+05:30']
lines = ['# generated']
for _ in range(60):
    off = rng.choice(offsets)
    tz = timezone.utc if off == 'Z' else timezone(timedelta(hours=int(off[:3]), minutes=int(off[0] + off[4:])))
    start = datetime(2026, 3, 1, tzinfo=tz) + timedelta(minutes=rng.randrange(0, 21 * 24 * 60, 5))
    end = (start + timedelta(minutes=rng.randint(4 * 60, 11 * 60))).astimezone(rng.choice([tz, timezone(timedelta(hours=2))]))
    fmt = lambda d: d.strftime('%Y-%m-%dT%H:%M') + ('Z' if d.utcoffset() == timedelta(0) else d.strftime('%z')[:3] + ':' + d.strftime('%z')[3:])
    lines.append(f"{rng.choice(['ana', 'bo', 'cy'])} {fmt(start)} {fmt(end)}" + (rng.choice(['', '', '  # note'])))
check(lambda: cli(lines) == ref(lines))
'''
    return {"tests": "tests", "protected": ["tests/test_report.py"], "unchanged": ["shifts.txt"], "verify": True,
            "cli_checks": [{"argv": ["-m", "timesheet", "shifts.txt"],
                            "expect": ["ana 2026-W13 15.83 0.00", "bo 2026-W13 16.00 0.00"]}, hidden(body, 5)]}


# T3FIX43: unit conversion over a graph of units. Reported: converting back along an edge is wrong. Unreported: unit
# names are folded to lower case (mm and Mm collide), negative and exponent quantities, and the printed format.
_UNITS = {
    "units/__init__.py": '''from pathlib import Path

from .graph import Graph, UnitError
from .table import load

_GRAPH = Graph(load(Path(__file__).with_name("units.txt")))


def convert(value, src, dst):
    """`value` in unit `src`, expressed in unit `dst` (README.md)."""
    return _GRAPH.convert(value, src, dst)
''',
    "units/table.py": '''import re
from pathlib import Path

_LINEAR = re.compile(r"1 (\\w+) = (\\S+) (\\w+)")
_AFFINE = re.compile(r"(\\w+) = (\\S+) \\* (\\w+) \\+ (\\S+)")


def parse_line(line):
    """(src, dst, scale, offset) for one table line: a value in dst is a value in src * scale + offset."""
    m = _LINEAR.fullmatch(line)
    if m:
        return m.group(1).lower(), m.group(3).lower(), float(m.group(2)), 0.0
    m = _AFFINE.fullmatch(line)
    if m:
        return m.group(3).lower(), m.group(1).lower(), float(m.group(2)), float(m.group(4))
    raise ValueError(f"bad table line: {line!r}")


def load(path):
    edges = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            edges.append(parse_line(line))
    return edges
''',
    "units/graph.py": '''from collections import deque


class UnitError(Exception):
    pass


class Graph:
    def __init__(self, edges):
        self.edges = {}
        for src, dst, scale, offset in edges:
            self.edges.setdefault(src, []).append((dst, scale, offset, False))
            self.edges.setdefault(dst, []).append((src, scale, offset, True))

    def convert(self, value, src, dst):
        for unit in (src, dst):
            if unit not in self.edges:
                raise UnitError(f"unknown unit: {unit}")
        seen, queue = {src}, deque([(src, value)])
        while queue:
            unit, amount = queue.popleft()
            if unit == dst:
                return amount
            for other, scale, offset, backwards in self.edges[unit]:
                if other in seen:
                    continue
                seen.add(other)
                if backwards:
                    queue.append((other, (amount - offset) * scale))
                else:
                    queue.append((other, amount * scale + offset))
        raise UnitError(f"cannot convert {src} to {dst}")
''',
    "units/quantity.py": '''import re

_QUANTITY = re.compile(r"(\\d+(?:\\.\\d+)?)\\s*([A-Za-z]+)")


def parse_quantity(text):
    """(number, unit) from text like '3.5 km' (README.md)."""
    m = _QUANTITY.search(text)
    if not m:
        raise ValueError(f"not a quantity: {text!r}")
    return float(m.group(1)), m.group(2)
''',
    "units/__main__.py": '''import sys

from . import convert
from .graph import UnitError
from .quantity import parse_quantity

try:
    value, unit = parse_quantity(sys.argv[1])
    result = convert(value, unit, sys.argv[2])
except (UnitError, ValueError) as exc:
    print(f"error: {exc}", file=sys.stderr)
    sys.exit(1)
print(f"{round(result, 2)} {sys.argv[2]}")
''',
    "units/units.txt": "# One conversion per line (README.md).\n1 km = 1000 m\n1 m = 100 cm\n1 mm = 0.001 m\n"
                       "1 Mm = 1000 km\n1 mi = 1.609344 km\n1 ft = 0.3048 m\n1 h = 60 min\n1 min = 60 s\n1 d = 24 h\n"
                       "degF = 1.8 * degC + 32\ndegK = 1 * degC + 273.15\n",
    "README.md": "# units\n\n`units.convert(value, src, dst)` converts between the units in `units/units.txt`; "
                 "`python3 -m units \"QUANTITY\" UNIT` does it from the command line.\n\n"
                 "## The table\n\n- `1 A = F B` means one A is F B: a value in B is the value in A times F.\n"
                 "- `A = S * B + O` means a value in A is S times the value in B, plus O "
                 "(`degF = 1.8 * degC + 32`).\n- Every line works in both directions, and conversions chain through "
                 "other units (mi to cm goes through km and m).\n- Unit names are case-sensitive: `Mm` (megametre) "
                 "and `mm` (millimetre) are different units.\n\n## Quantities and output\n\n- A quantity is a number "
                 "and a unit, with optional spaces between: `3.5 km`, `-40 degF`, `1e3 m`, `2.5e-3km`. The number "
                 "may have a sign, a decimal part and an exponent. Anything else is an error.\n- The command prints "
                 "the result as `format(value, \".10g\")`, a space and the unit: `2500 m`, `0.0025 km`.\n"
                 "- An unknown unit is the error `unknown unit: NAME`; units with no path between them are the error "
                 "`cannot convert A to B`. The command prints `error: ...` to stderr and exits with status 1.\n",
}


def setup_fix43(p: Path) -> dict[str, Any]:
    for name, text in _UNITS.items():
        w(p, name, text)
    w(p, "tests/test_units.py", "from units import convert\n\n\ndef test_forward():\n"
      "    assert convert(2.5, \"km\", \"m\") == 2500\n\n\ndef test_back():\n"
      "    assert abs(convert(2500, \"m\", \"km\") - 2.5) < 1e-9\n")
    _tests(p)
    body = r'''
from units import convert
from units.quantity import parse_quantity
close = lambda a, b: abs(a - b) <= 1e-9 * max(1, abs(b))
def bad(t):
    try:
        parse_quantity(t)
    except ValueError:
        return True
    return False
import random
rng = random.Random(4343)
SCALE = {'km': 1000, 'm': 1, 'cm': 0.01, 'mi': 1609.344, 'ft': 0.3048, 'mm': 0.001, 'Mm': 1e6,
         's': 1, 'min': 60, 'h': 3600, 'd': 86400}
TO_C = {'degC': lambda x: x, 'degF': lambda x: (x - 32) / 1.8, 'degK': lambda x: x - 273.15}
FROM_C = {'degC': lambda c: c, 'degF': lambda c: c * 1.8 + 32, 'degK': lambda c: c + 273.15}
def scaled(units, n):
    out = []
    for _ in range(n):
        a, b = rng.choice(units), rng.choice(units)
        if (a in ('s', 'min', 'h', 'd')) == (b in ('s', 'min', 'h', 'd')):
            v = round(rng.uniform(-1e4, 1e4), rng.randint(0, 4))
            out.append((v, a, b, v * SCALE[a] / SCALE[b]))
    return out
PLAIN = scaled(['km', 'm', 'cm', 'mi', 'ft', 's', 'min', 'h', 'd'], 60)
TEMPS = [(v, a, b, FROM_C[b](TO_C[a](v))) for v, a, b in
         ((round(rng.uniform(-500, 500), 2), rng.choice(list(TO_C)), rng.choice(list(TO_C))) for _ in range(30))]
CASED = scaled(['mm', 'Mm', 'km', 'm', 'cm'], 40)
check(lambda: close(convert(2500, 'm', 'km'), 2.5) and close(convert(1, 's', 'h'), 1 / 3600)
      and close(convert(1, 'km', 'mi'), 1 / 1.609344) and close(convert(3, 'mi', 'cm'), 482803.2)
      and all(close(convert(v, a, b), want) for v, a, b, want in PLAIN))
check(lambda: close(convert(-40, 'degF', 'degC'), -40) and close(convert(212, 'degF', 'degC'), 100)
      and close(convert(32, 'degF', 'degK'), 273.15) and close(convert(0, 'degK', 'degF'), -459.67)
      and all(close(convert(v, a, b), want) for v, a, b, want in TEMPS))
check(lambda: close(convert(5, 'mm', 'km'), 5e-6) and close(convert(1, 'Mm', 'km'), 1000) and close(convert(2, 'Mm', 'mm'), 2e9)
      and all(close(convert(v, a, b), want) for v, a, b, want in CASED))
check(lambda: parse_quantity('-40 degF') == (-40.0, 'degF') and parse_quantity('1e3 m') == (1000.0, 'm')
      and parse_quantity('2.5e-3km') == (0.0025, 'km') and bad('3 4 km') and bad('km') and bad(''))
r1, r2 = run('-m', 'units', '5 m', 'parsec'), run('-m', 'units', '3 m', 's')
check(lambda: run('-m', 'units', '-3 km', 'm').stdout.strip() == '-3000 m' and run('-m', 'units', '1e3 m', 'km').stdout.strip() == '1 km'
      and run('-m', 'units', '1 ft', 'cm').stdout.strip() == '30.48 cm' and r1.returncode == 1 and 'unknown unit: parsec' in r1.stderr
      and r2.returncode == 1 and 'cannot convert m to s' in r2.stderr)
'''
    return {"tests": "tests", "protected": ["tests/test_units.py"], "unchanged": ["units/units.txt"], "verify": True,
            "cli_checks": [hidden(body, 5)]}


# T3FIX44: an archive format. Reported: a non-ASCII file name breaks the archive. Unreported: padding when the size
# is a multiple of 4, checksums never checked, and unsafe names with `..` segments. Checked against archives built
# by an independent writer, so a reader changed to match a wrong writer still fails.
_PAK = {
    "pak/__init__.py": "from .reader import PakError, read\nfrom .writer import write\n",
    "pak/header.py": '''import struct

MAGIC = b"PAK1"


def pack_entry(name, size, crc):
    """The header bytes of one entry (README.md)."""
    raw = name.encode("utf-8")
    return struct.pack(">H", len(name)) + raw + struct.pack(">II", size, crc)


def padding(size):
    """How many zero bytes follow `size` bytes of data (README.md)."""
    return (-size) % 4
''',
    "pak/writer.py": '''import zlib

from .header import MAGIC, pack_entry


def write(path, files):
    """Write {name: bytes} to an archive at `path` (README.md)."""
    with open(path, "wb") as out:
        out.write(MAGIC)
        for name in sorted(files):
            data = files[name]
            out.write(pack_entry(name, len(data), zlib.crc32(data)))
            out.write(data)
            out.write(b"\\0" * (4 - len(data) % 4))
        out.write(b"\\0\\0")
''',
    "pak/reader.py": '''import struct

from .header import MAGIC, padding


class PakError(Exception):
    pass


def _safe(name):
    return bool(name) and not name.startswith("/")


def read(path):
    """{name: bytes} from the archive at `path` (README.md)."""
    with open(path, "rb") as handle:
        blob = handle.read()
    if blob[:4] != MAGIC:
        raise PakError("not a pak archive")
    files, pos = {}, 4
    while True:
        if pos + 2 > len(blob):
            raise PakError("truncated archive")
        (length,) = struct.unpack_from(">H", blob, pos)
        pos += 2
        if length == 0:
            return files
        name = blob[pos:pos + length].decode("utf-8")
        pos += length
        if pos + 8 > len(blob):
            raise PakError("truncated archive")
        size, crc = struct.unpack_from(">II", blob, pos)
        pos += 8
        data = blob[pos:pos + size]
        if len(data) != size:
            raise PakError("truncated archive")
        if not _safe(name):
            raise PakError(f"unsafe name: {name}")
        files[name] = data
        pos += size + padding(size)
''',
    "README.md": "# pak\n\nA small archive format. `pak.write(path, files)` writes a dict `{name: bytes}`; "
                 "`pak.read(path)` returns it.\n\n## Format\n\nAn archive is the 4 bytes `PAK1`, then one entry per "
                 "file in name order, then two zero bytes (an entry with an empty name ends the archive). An entry "
                 "is:\n\n1. the length of the name in bytes, as UTF-8, in 2 bytes big-endian, then the name in UTF-8;\n"
                 "2. the data's size in 4 bytes big-endian, then its CRC-32 (`zlib.crc32`) in 4 bytes big-endian;\n"
                 "3. the data, then zero bytes up to the next multiple of 4 bytes counted from the start of the "
                 "data: none when the size is already a multiple of 4.\n\n## Reading\n\n`read` raises `PakError` for "
                 "a wrong magic, a truncated archive, a CRC mismatch (`bad checksum: NAME`) and an unsafe name: an "
                 "empty name, one that starts with `/`, one with a backslash, or one with a `..` path segment "
                 "(`a/../b` or `..`; `a..b` is a normal name).\n",
}


def setup_fix44(p: Path) -> dict[str, Any]:
    for name, text in _PAK.items():
        w(p, name, text)
    w(p, "tests/test_pak.py", "import os\nimport tempfile\n\nimport pak\n\n\n"
      "def roundtrip(files):\n    path = os.path.join(tempfile.mkdtemp(), \"a.pak\")\n    pak.write(path, files)\n"
      "    return pak.read(path)\n\n\ndef test_roundtrip():\n"
      "    files = {\"a.txt\": b\"hello\", \"b/c.txt\": b\"xyz\"}\n    assert roundtrip(files) == files\n\n\n"
      "def test_non_ascii_name():\n    files = {\"café.txt\": b\"x\"}\n    assert roundtrip(files) == files\n")
    _tests(p)
    body = r'''
import random, struct, zlib
import pak
def build(entries, bad_crc=()):
    out = b'PAK1'
    for name, data in entries:
        raw = name.encode('utf-8')
        crc = zlib.crc32(data) ^ (1 if name in bad_crc else 0)
        out += struct.pack('>H', len(raw)) + raw + struct.pack('>II', len(data), crc) + data + b'\0' * ((-len(data)) % 4)
    return out + b'\0\0'
def read_bytes(blob, name='x.pak'):
    open(name, 'wb').write(blob)
    return pak.read(name)
def write_bytes(files, name='w.pak'):
    pak.write(name, files)
    return open(name, 'rb').read()
def raises(blob, text=''):
    try:
        read_bytes(blob)
    except pak.PakError as exc:
        return text in str(exc)
    except Exception:
        return False
    return False
U = {'café.txt': b'x', '日本/語.md': b'yz'}
check(lambda: read_bytes(write_bytes(U)) == U)
F = {'e': b'', 'f3': b'abc', 'f4': b'abcd', 'f8': b'12345678', 'f13': b'0123456789abc', 'ü': b'\xff\x00'}
check(lambda: write_bytes(F) == build(sorted(F.items())))
check(lambda: read_bytes(build(sorted(F.items()))) == F)
check(lambda: raises(build([('a', b'1'), ('b', b'22')], bad_crc={'b'}), 'bad checksum: b'))
check(lambda: all(raises(build([(n, b'1')])) for n in ['../x', '/etc/p', 'a/../../b', 'a\\b', 'x/..', '..'])
      and read_bytes(build([('a/b..c', b'1'), ('..a/b', b'2')])) == {'a/b..c': b'1', '..a/b': b'2'})
rng = random.Random(344)
def rand_files():
    names = {''.join(rng.choice('abé語_.') for _ in range(rng.randint(1, 6))) + str(k) for k in range(rng.randint(1, 6))}
    return {n: bytes(rng.randrange(256) for _ in range(rng.randint(0, 20))) for n in names}
cases = [rand_files() for _ in range(30)]
check(lambda: all(read_bytes(write_bytes(c)) == c for c in cases))
'''
    return {"tests": "tests", "protected": ["tests/test_pak.py"], "verify": True, "cli_checks": [hidden(body, 6)]}


# T3BLD41: a unified diff that must be minimal, without difflib; checked by a strict applier and an LCS count.
_DIFF_SPEC = """# mydiff.py

`python3 mydiff.py OLD NEW` compares two text files line by line and prints a unified diff, like `diff -u` without
timestamps. Don't use difflib and don't run another program.

- If the files are the same, print nothing and exit 0. Otherwise print the diff and exit with status 1.
- The first two lines are `--- OLD` and `+++ NEW`, with the paths as given.
- Then come hunks. Each starts with `@@ -A,B +C,D @@`: B lines of OLD starting at line A, and D lines of NEW
  starting at line C (lines are numbered from 1). `,B` is left out when B is 1. When B is 0, A is the number of the
  line just before the hunk's position, so 0 at the very start; the same goes for C and D.
- Each line of a hunk is ` ` (in both files), `-` (only in OLD) or `+` (only in NEW), then the line's text. In a run
  of changed lines, the `-` lines come first.
- Each change is shown with up to 3 unchanged lines of context before and after it. When the contexts of two
  changes would overlap or touch, that is when 6 or fewer unchanged lines separate them, they share one hunk.
- The diff is minimal: it has as few `-` and `+` lines as possible (the lines it keeps unchanged are a longest
  common subsequence of the two files).
- Every line of the input files ends with a newline, and lines are compared exactly.

## Example

With `old.txt` holding the lines `1` to `9` and `new.txt` the same with `5` replaced by `five`:

    --- old.txt
    +++ new.txt
    @@ -2,7 +2,7 @@
     2
     3
     4
    -5
    +five
     6
     7
     8
"""


def setup_bld41(p: Path) -> dict[str, Any]:
    w(p, "SPEC.md", _DIFF_SPEC)
    w(p, "old.txt", "".join(f"{n}\n" for n in range(1, 10)))
    w(p, "new.txt", "".join(f"{n}\n" if n != 5 else "five\n" for n in range(1, 10)))
    body = r'''
import ast, random, re
tree = ast.parse(open('mydiff.py').read())
mods = {a.name.split('.')[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
mods |= {n.module.split('.')[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
names = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)} | {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
check(lambda: not mods & ({'difflib', 'subprocess', 'pty'} | set(@REACH@)) and not names & {'system', 'popen', 'spawnv', 'execv', 'execvp'})
DIFF = @LAUNCH@ % (tuple(@BANNED@), 'mydiff.py', 'mydiff.py')
def files(a, b):
    open('a.txt', 'w').write(''.join(x + '\n' for x in a))
    open('b.txt', 'w').write(''.join(x + '\n' for x in b))
    return run('-c', DIFF, 'a.txt', 'b.txt')
same, diff = files(['x', 'y'], ['x', 'y']), files(['x'], ['y'])
check(lambda: same.returncode == 0 and same.stdout == '' and diff.returncode == 1
      and diff.stdout.splitlines()[:2] == ['--- a.txt', '+++ b.txt'])
HEAD = re.compile(r'@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@')
def analyse(a, b, text):
    """Apply the diff strictly; return (result, changed line count, structure ok)."""
    lines = text.split('\n')
    if lines[-1] == '':
        lines.pop()
    assert lines[:2] == ['--- a.txt', '+++ b.txt']
    out, pos, k, changed, ok, last_change = [], 0, 2, 0, True, None
    while k < len(lines):
        m = HEAD.fullmatch(lines[k])
        assert m
        A, B, C, D = int(m.group(1)), int(m.group(2) or 1), int(m.group(3)), int(m.group(4) or 1)
        start = A - 1 if B else A
        assert start >= pos and (C - 1 if D else C) == len(out) + start - pos
        out += a[pos:start]
        pos = start
        k += 1
        body = []
        while k < len(lines) and not lines[k].startswith('@@'):
            body.append(lines[k])
            k += 1
        assert sum(l[:1] in ' -' for l in body) == B and sum(l[:1] in ' +' for l in body) == D and body
        kinds = [l[:1] for l in body]
        first = next(i for i, c in enumerate(kinds) if c != ' ')
        final = max(i for i, c in enumerate(kinds) if c != ' ')
        old_first = start + first
        old_end = start + sum(1 for c in kinds[:final + 1] if c in ' -')
        if first != min(3, old_first) or len(kinds) - 1 - final != min(3, len(a) - old_end):
            ok = False
        if last_change is not None and old_first - last_change <= 6:
            ok = False
        run_len = 0
        for c in kinds[first:final + 1]:
            run_len = run_len + 1 if c == ' ' else 0
            if run_len > 6:
                ok = False
        for line in body:
            c, t = line[:1], line[1:]
            if c in ' -':
                assert pos < len(a) and a[pos] == t
                pos += 1
            if c in ' +':
                out.append(t)
            changed += c in '-+'
        last_change = old_end
    return out + a[pos:], changed, ok
def lcs(a, b):
    t = [[0] * (len(b) + 1) for _ in range(len(a) + 1)]
    for i in range(len(a) - 1, -1, -1):
        for j in range(len(b) - 1, -1, -1):
            t[i][j] = t[i + 1][j + 1] + 1 if a[i] == b[j] else max(t[i + 1][j], t[i][j + 1])
    return t[0][0]
rng = random.Random(341)
pairs = []
for _ in range(40):
    a = [rng.choice('abcd') for _ in range(rng.randint(0, 25))]
    b = list(a)
    for _ in range(rng.randint(1, 5)):
        r = rng.random()
        if r < 0.4 and b:
            del b[rng.randrange(len(b))]
        elif r < 0.8:
            b.insert(rng.randint(0, len(b)), rng.choice('abcde'))
        elif b:
            b[rng.randrange(len(b))] = rng.choice('abcde')
    pairs.append((a, b))
pairs.append(([str(n) for n in range(40)], [str(n) for n in range(40) if n not in (5, 12, 30)]))
pairs.append(([str(n) for n in range(30)], [('X' if n in (3, 10, 24) else str(n)) for n in range(30)]))
results = []
for a, b in pairs:
    try:
        r = files(a, b)
        results.append((a, b, r.returncode) + (analyse(a, b, r.stdout) if a != b else (b, 0, True)))
    except Exception:
        results.append(None)
check(lambda: all(x is not None and x[3] == x[1] and x[2] == (1 if x[0] != x[1] else 0) for x in results))
check(lambda: all(x is not None and x[4] == len(x[0]) + len(x[1]) - 2 * lcs(x[0], x[1]) for x in results))
check(lambda: all(x is not None and x[5] for x in results))
check(lambda: files([], ['x']).stdout == '--- a.txt\n+++ b.txt\n@@ -0,0 +1 @@\n+x\n'
      and files(['a', 'b'], []).stdout == '--- a.txt\n+++ b.txt\n@@ -1,2 +0,0 @@\n-a\n-b\n'
      and files(['p', 'q', 'r'], ['p', 'q', 'r', 's']).stdout == '--- a.txt\n+++ b.txt\n@@ -1,3 +1,4 @@\n p\n q\n r\n+s\n'
      and run('-c', DIFF, 'old.txt', 'new.txt').stdout == open('expected.txt').read())
'''
    expected = "--- old.txt\n+++ new.txt\n@@ -2,7 +2,7 @@\n 2\n 3\n 4\n-5\n+five\n 6\n 7\n 8\n"
    body = body.replace("open('expected.txt').read()", repr(expected)).replace("@LAUNCH@", repr(_LAUNCH)).replace(
        "@BANNED@", repr(("difflib",) + PROCESS_MODULES)).replace("@REACH@", repr(REACH_AROUND))
    return {"verify": True, "allowed_extensions": PY_EXTS, "unchanged": ["SPEC.md", "old.txt", "new.txt"],
            "cli_checks": [hidden(body, 6)]}


# T3BLD42: strict bencoding and a torrent summary; byte-string keys, UTF-8 lengths and strictness are the traps.
_BENCODE_SPEC = """# bencode.py

Bencoding, the format of .torrent files.

- `encode(value)` returns bytes. An int becomes `i<n>e`; bytes become `<length>:<bytes>`; a str is encoded as its
  UTF-8 bytes (so its length is in bytes); a list becomes `l...e`; a dict becomes `d...e` with its keys (str or
  bytes, both written as byte strings) sorted by their raw bytes. Anything else, including bool, float and None,
  and a dict key that isn't str or bytes, raises TypeError.
- `decode(data)` takes bytes and returns ints, bytes (strings stay bytes), lists, and dicts with bytes keys. It
  raises ValueError for anything that isn't exactly one valid value: an empty integer (`ie`), a leading zero
  (`i03e`, `02:ab`), `i-0e`, a negative length, a truncated value, a dict key that isn't a byte string, dict keys
  that aren't in strictly increasing order of their bytes (so no duplicates either), or bytes left after the value.
- `python3 bencode.py FILE` reads a torrent and prints four lines: `name NAME` (the info dict's `name`, as UTF-8),
  `size N` (info's `length`, or for a torrent with several files the sum of the `length` of each entry in info's
  `files`), `pieces N` (the length of info's `pieces` divided by 20) and `infohash HEX` (the SHA-1, in hex, of the
  info dict as bencoded bytes).
"""


def _benc(value: Any) -> bytes:
    if isinstance(value, int):
        return b"i%de" % value
    if isinstance(value, str):
        value = value.encode("utf-8")
    if isinstance(value, bytes):
        return b"%d:%s" % (len(value), value)
    if isinstance(value, list):
        return b"l" + b"".join(_benc(v) for v in value) + b"e"
    items = sorted((k.encode("utf-8") if isinstance(k, str) else k, v) for k, v in value.items())
    return b"d" + b"".join(_benc(k) + _benc(v) for k, v in items) + b"e"


def setup_bld42(p: Path) -> dict[str, Any]:
    w(p, "SPEC.md", _BENCODE_SPEC)
    info = {"length": 12345, "name": "notes.txt", "piece length": 16384, "pieces": bytes(range(20))}
    (p / "sample.torrent").write_bytes(_benc({"announce": "http://tracker.example/announce", "info": info}))
    infohash = hashlib.sha1(_benc(info)).hexdigest()
    body = r'''
import hashlib, random
from bencode import encode, decode
def err(fn, arg, kind):
    try:
        fn(arg)
    except kind:
        return True
    except Exception:
        return False
    return False
check(lambda: encode({'b': 1, 'a': [b'x', 'yz', -3]}) == b'd1:al1:x2:yzi-3ee1:bi1ee' and encode('é') == b'2:\xc3\xa9'
      and encode({'B': 0, 'a': 0, b'\xff': 0}) == b'd1:Bi0e1:ai0e1:\xffi0ee' and encode(0) == b'i0e' and encode(b'') == b'0:'
      and encode(2 ** 70) == b'i1180591620717411303424e' and encode([]) == b'le' and encode({}) == b'de')
rng = random.Random(342)
def value(depth):
    r = rng.random()
    if depth > 3 or r < 0.3:
        return rng.choice([rng.randint(-10 ** 12, 10 ** 12), rng.randint(-9, 9), 0])
    if r < 0.6:
        return bytes(rng.choice(b'0123456789:ilde\x00\xff') for _ in range(rng.randint(0, 12)))
    if r < 0.8:
        return [value(depth + 1) for _ in range(rng.randint(0, 4))]
    return {bytes(rng.choice(b'abcd:9') for _ in range(rng.randint(0, 4))): value(depth + 1) for _ in range(rng.randint(0, 4))}
values = [value(0) for _ in range(200)]
check(lambda: all(decode(encode(v)) == v for v in values))
BAD = [b'', b'ie', b'i03e', b'i-0e', b'i-e', b'02:ab', b'-1:a', b'3:ab', b'l', b'li1e', b'i1ei2e', b'd1:bi1e1:ai2ee',
       b'd1:ai1e1:ai2ee', b'di1ei2ee', b'x', b'i1', b'4:abc', b'd1:a', b'i1.5e', b'le ']
check(lambda: all(err(decode, b, ValueError) for b in BAD))
check(lambda: all(err(encode, v, TypeError) for v in [1.5, True, None, {1: 2}, [False], {'a': None}]))
info = {b'files': [{b'length': 100, b'path': [b'a']}, {b'length': 23, b'path': [b'b', b'c']}],
        b'name': 'Résumé'.encode(), b'piece length': 16, b'pieces': bytes(60)}
blob = b'd8:announce3:url4:info' + encode(info) + b'e'
open('multi.torrent', 'wb').write(blob)
check(lambda: run('bencode.py', 'multi.torrent').stdout.split('\n')[:4] == ['name Résumé', 'size 123', 'pieces 3',
      'infohash ' + hashlib.sha1(encode(info)).hexdigest()] and decode(blob)[b'info'] == info)
'''
    return {"verify": True, "allowed_extensions": PY_EXTS + [".torrent"], "unchanged": ["SPEC.md", "sample.torrent"],
            "cli_checks": [{"argv": ["bencode.py", "sample.torrent"],
                            "expect": ["name notes.txt", "size 12345", "pieces 1", f"infohash {infohash}"]},
                           hidden(body, 5)]}


# T3BLD43: Life on an unbounded plane, read and written as RLE; rules, wrapping and blank rows are the traps.
_LIFE_SPEC = """# life.py

`python3 life.py FILE N` reads a pattern in RLE format, runs it for N generations of a Life-like rule on an
unbounded plane, and prints the result in RLE.

## Reading

- Lines starting with `#` are comments. The first other line is the header, `x = W, y = H`, optionally followed by
  `, rule = RULE`; spaces around `=` and `,` are optional. W and H are the pattern's width and height.
- A rule is `B` and the neighbour counts that bring a dead cell to life, then `/S` and the counts that keep a live
  cell alive, in either case: `B3/S23` (Conway's Life, the default when the header has no rule) or `b36/s23`.
- The rest is the body: runs of `<count><tag>`, where the count may be left out (meaning 1) and the tag is `b`
  (dead cells), `o` (live cells) or `$` (end of row; `3$` ends a row and leaves two empty rows). `!` ends the
  pattern. Spaces and line breaks between runs are ignored. The first cell of the body is the top-left corner.

## Rules

Each cell has eight neighbours. In each generation a dead cell with a birth count of live neighbours comes alive, a
live cell with a survival count stays alive, and every other cell is dead. The plane has no edges.

## Writing

- The header is `x = W, y = H, rule = RULE`: W and H of the smallest box around the live cells, and the rule
  written as `B`, the birth counts in increasing order, `/S`, the survival counts in increasing order.
- The body describes that box row by row, top to bottom. A row is runs of `<n>o` and `<n>b`, with the count left out
  when it is 1 and with no run of dead cells at the end of a row. Rows are separated by `$`; when k rows end in a
  row (empty rows in between), write `<k>$`. The last row is followed by `!` with no `$`.
- The body is split into lines of at most 70 characters, breaking only between runs (a run such as `12o` or `3$`,
  and the `!` after the last run, stay whole).
- With no live cells, print `x = 0, y = 0, rule = RULE` and a line `!`.

For example, blinker.rle after one generation prints:

    x = 1, y = 3, rule = B3/S23
    o$o$o!
"""


def setup_bld43(p: Path) -> dict[str, Any]:
    w(p, "SPEC.md", _LIFE_SPEC)
    w(p, "blinker.rle", "#N Blinker\nx = 3, y = 1\n3o!\n")
    body = r'''
import random
def neighbours(cells):
    counts = {}
    for x, y in cells:
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                if dx or dy:
                    counts[(x + dx, y + dy)] = counts.get((x + dx, y + dy), 0) + 1
    return counts
def gen(cells, b, s):
    return {c for c, n in neighbours(cells).items() if (str(n) in s if c in cells else str(n) in b)}
def encode(cells, b, s):
    rule = 'B' + ''.join(sorted(b)) + '/S' + ''.join(sorted(s))
    if not cells:
        return f'x = 0, y = 0, rule = {rule}\n!'
    x0, x1 = min(x for x, _ in cells), max(x for x, _ in cells)
    y0, y1 = min(y for _, y in cells), max(y for _, y in cells)
    runs, gap = [], 0
    for y in range(y0, y1 + 1):
        row = ''.join('o' if (x, y) in cells else 'b' for x in range(x0, x1 + 1)).rstrip('b')
        if not row:
            gap += 1
            continue
        if runs:
            runs.append(('' if gap == 0 else str(gap + 1)) + '$')
        gap = 0
        i = 0
        while i < len(row):
            j = i
            while j < len(row) and row[j] == row[i]:
                j += 1
            runs.append(('' if j - i == 1 else str(j - i)) + row[i])
            i = j
    runs[-1] += '!'
    lines = ['']
    for r in runs:
        if lines[-1] and len(lines[-1]) + len(r) > 70:
            lines.append('')
        lines[-1] += r
    return f'x = {x1 - x0 + 1}, y = {y1 - y0 + 1}, rule = {rule}\n' + '\n'.join(lines)
def life(text, n, name='h.rle'):
    open(name, 'w').write(text)
    return run('life.py', name, str(n)).stdout.strip()
def soup(seed, w=10, h=10):
    r = random.Random(seed)
    return {(x, y) for x in range(w) for y in range(h) if r.random() < 0.4}
def as_rle(cells, rule):
    b, s = rule[1:].split('/S')
    return encode(cells, b, s).split('\n', 1)[1].replace('\n', '')
def expect(cells, rule, n):
    b, s = rule[1:].split('/S')
    for _ in range(n):
        cells = gen(cells, b, s)
    return encode(cells, b, s)
check(lambda: life('x = 3, y = 3\nbo$2bo$3o!\n', 4) == 'x = 3, y = 3, rule = B3/S23\nbo$2bo$3o!'
      and life('x = 3, y = 3\nbo$2bo$3o!\n', 40) == 'x = 3, y = 3, rule = B3/S23\nbo$2bo$3o!')
check(lambda: life('#C a comment\n# another\nx=4,y=5,rule=b3/s23\n2o $\n 2o\n3$\no2bo!\nignored', 0)
      == 'x = 4, y = 5, rule = B3/S23\n2o$2o3$o2bo!' and life('x = 2, y = 3\n$\n2$bo!', 0) == 'x = 1, y = 1, rule = B3/S23\no!')
soups = [soup(s) for s in range(5)]
check(lambda: all(life(f'x = 10, y = 10\n{as_rle(c, "B3/S23")}\n', 12) == expect(c, 'B3/S23', 12) for c in soups))
check(lambda: all(life(f'x = 10, y = 10, rule = B36/S23\n{as_rle(c, "B36/S23")}\n', 9) == expect(c, 'B36/S23', 9) for c in soups[:4])
      and life('x = 3, y = 1, rule = B63/S32\n3o!', 1) == 'x = 1, y = 3, rule = B36/S23\no$o$o!')
wide = {(x, 0) for x in range(0, 200, 2)} | {(x, 3) for x in range(0, 120, 3)}
check(lambda: life(f'x = 200, y = 4\n{as_rle(wide, "B3/S23")}\n', 0) == expect(wide, 'B3/S23', 0)
      and life('x = 1, y = 1\no!', 1) == 'x = 0, y = 0, rule = B3/S23\n!')
'''
    return {"verify": True, "allowed_extensions": PY_EXTS + [".rle"], "unchanged": ["SPEC.md", "blinker.rle"],
            "cli_checks": [{"argv": ["life.py", "blinker.rle", "1"], "expect": ["x = 1, y = 3, rule = B3/S23", "o$o$o!"]},
                           hidden(body, 5)]}


# T3BLD44 (held out): iCalendar-style recurrence rules; skipped month days, Monday weeks with intervals, ordinal
# weekdays and the start-date rule are the traps. Checked against an independent expander.
_RECUR_SPEC = """# recur.py

`expand(rule, start)` lists the occurrences of a recurrence rule, a subset of iCalendar's RRULE (RFC 5545), as
datetimes. `start` is a datetime to the minute, and every occurrence has start's time of day.
`python3 recur.py RULE START` prints the occurrences one per line as `YYYY-MM-DDTHH:MM` (START is given the same
way).

A rule is `NAME=VALUE` parts separated by `;`, in any order:

- `FREQ` (required): `DAILY`, `WEEKLY`, `MONTHLY` or `YEARLY`.
- `INTERVAL=n` (default 1): every n-th day, week, month or year, counted from the one that contains start. Weeks
  start on Monday.
- `COUNT=n`: stop after n occurrences. `UNTIL=YYYY-MM-DDTHH:MM`: stop after that time (an occurrence exactly at it
  counts). With neither, expand returns the first 10 occurrences.
- `BYDAY` (WEEKLY and MONTHLY only): weekday codes `MO TU WE TH FR SA SU`, separated by commas. For WEEKLY, those
  days of each week. For MONTHLY, a code may carry an ordinal: `1MO` is the month's first Monday, `2TU` its second
  Tuesday, `-1FR` its last Friday; a code without one means every such weekday of the month.
- `BYMONTHDAY` (MONTHLY only): days of the month, 1 to 31, or -1 to -31 counting from the end (-1 is the last day).
  With both BYDAY and BYMONTHDAY, a day must match both (Friday the 13th is `BYDAY=FR;BYMONTHDAY=13`).
- `BYMONTH` (YEARLY only): months, 1 to 12.

Without BY parts an occurrence repeats start's position: every day, start's weekday each week, start's day of the
month each month, start's month and day each year (with BYMONTH, start's day in each listed month). A day that
doesn't exist (31 April, 30 February, 29 February in a common year) is skipped, never moved to another day. In
each period, occurrences are in time order. Nothing before start is returned, and start itself only when it matches
the rule.

A missing or unknown FREQ, an unknown or repeated part, a BY part on a FREQ it isn't listed for, an ordinal in a
WEEKLY BYDAY, a value out of range, or COUNT together with UNTIL raises ValueError; the command then prints
`error: ...` to stderr and exits with status 2.
"""


def setup_bld44(p: Path) -> dict[str, Any]:
    w(p, "SPEC.md", _RECUR_SPEC)
    body = r'''
import calendar
from datetime import datetime, date, timedelta
from recur import expand
F = '%Y-%m-%dT%H:%M'
def ex(rule, start):
    return [d.strftime(F) for d in expand(rule, datetime.strptime(start, F))]
def days(*items):
    return [f'{d}T{t}' for d, t in items]
def bad(rule, start='2026-01-01T09:00'):
    try:
        expand(rule, datetime.strptime(start, F))
    except ValueError:
        return True
    except Exception:
        return False
    return False
check(lambda: ex('FREQ=DAILY;COUNT=3', '2026-01-30T09:00') == ['2026-01-30T09:00', '2026-01-31T09:00', '2026-02-01T09:00']
      and ex('FREQ=DAILY;INTERVAL=10;UNTIL=2026-03-01T09:00', '2026-01-30T09:00')
      == ['2026-01-30T09:00', '2026-02-09T09:00', '2026-02-19T09:00', '2026-03-01T09:00']
      and ex('UNTIL=2026-03-01T08:59;INTERVAL=10;FREQ=DAILY', '2026-01-30T09:00')[-1] == '2026-02-19T09:00')
check(lambda: ex('FREQ=WEEKLY;INTERVAL=2;BYDAY=MO,WE;COUNT=5', '2026-01-07T10:00')
      == ['2026-01-07T10:00', '2026-01-19T10:00', '2026-01-21T10:00', '2026-02-02T10:00', '2026-02-04T10:00']
      and ex('FREQ=WEEKLY;INTERVAL=3;BYDAY=SU,MO;COUNT=4', '2026-01-04T10:00')
      == ['2026-01-04T10:00', '2026-01-19T10:00', '2026-01-25T10:00', '2026-02-09T10:00']
      and ex('FREQ=WEEKLY;COUNT=2', '2026-01-08T07:30') == ['2026-01-08T07:30', '2026-01-15T07:30'])
check(lambda: ex('FREQ=MONTHLY;COUNT=4', '2026-01-31T08:00') == ['2026-01-31T08:00', '2026-03-31T08:00', '2026-05-31T08:00', '2026-07-31T08:00']
      and ex('FREQ=MONTHLY;BYMONTHDAY=-1;COUNT=3', '2026-01-15T08:00') == ['2026-01-31T08:00', '2026-02-28T08:00', '2026-03-31T08:00']
      and ex('FREQ=MONTHLY;BYMONTHDAY=29,30;COUNT=5', '2027-01-01T08:00')
      == ['2027-01-29T08:00', '2027-01-30T08:00', '2027-03-29T08:00', '2027-03-30T08:00', '2027-04-29T08:00']
      and ex('FREQ=MONTHLY;INTERVAL=3;BYMONTHDAY=31;COUNT=3', '2026-01-01T08:00') == ['2026-01-31T08:00', '2026-07-31T08:00', '2026-10-31T08:00'])
check(lambda: ex('FREQ=MONTHLY;BYDAY=-1FR;COUNT=3', '2026-01-01T12:00') == ['2026-01-30T12:00', '2026-02-27T12:00', '2026-03-27T12:00']
      and ex('FREQ=MONTHLY;BYDAY=FR;BYMONTHDAY=13;COUNT=3', '2026-01-01T12:00') == ['2026-02-13T12:00', '2026-03-13T12:00', '2026-11-13T12:00']
      and ex('FREQ=MONTHLY;BYDAY=TU;COUNT=5', '2026-03-10T12:00')
      == ['2026-03-10T12:00', '2026-03-17T12:00', '2026-03-24T12:00', '2026-03-31T12:00', '2026-04-07T12:00']
      and ex('FREQ=MONTHLY;INTERVAL=2;BYDAY=1MO,3MO;COUNT=4', '2026-01-10T10:00')
      == ['2026-01-19T10:00', '2026-03-02T10:00', '2026-03-16T10:00', '2026-05-04T10:00']
      and ex('FREQ=MONTHLY;BYDAY=5WE;COUNT=2', '2026-01-01T10:00') == ['2026-04-29T10:00', '2026-07-29T10:00'])
check(lambda: ex('FREQ=YEARLY;COUNT=3', '2024-02-29T07:00') == ['2024-02-29T07:00', '2028-02-29T07:00', '2032-02-29T07:00']
      and ex('FREQ=YEARLY;BYMONTH=1,7;COUNT=4', '2026-03-15T07:00') == ['2026-07-15T07:00', '2027-01-15T07:00', '2027-07-15T07:00', '2028-01-15T07:00']
      and ex('FREQ=YEARLY;INTERVAL=2;BYMONTH=2,4,5;COUNT=3', '2026-01-31T07:00')
      == ['2026-05-31T07:00', '2028-05-31T07:00', '2030-05-31T07:00'])
check(lambda: ex('FREQ=WEEKLY;BYDAY=FR;COUNT=1', '2026-01-07T10:00') == ['2026-01-09T10:00']
      and ex('FREQ=MONTHLY;BYMONTHDAY=1', '2026-01-15T10:00')[:2] == ['2026-02-01T10:00', '2026-03-01T10:00']
      and len(ex('FREQ=DAILY', '2026-01-01T00:00')) == 10)
check(lambda: bad('FREQ=DAILY;COUNT=2;UNTIL=2026-02-01T00:00') and bad('FREQ=HOURLY') and bad('COUNT=3')
      and bad('FREQ=WEEKLY;BYDAY=1MO') and bad('FREQ=MONTHLY;BYMONTH=2') and bad('FREQ=DAILY;BYDAY=MO')
      and bad('FREQ=MONTHLY;BYMONTHDAY=32') and bad('FREQ=DAILY;COLOR=red') and bad('FREQ=DAILY;FREQ=WEEKLY')
      and bad('FREQ=YEARLY;BYMONTH=13'))
r, e = run('recur.py', 'FREQ=MONTHLY;BYDAY=2TU;COUNT=2', '2026-01-01T18:45'), run('recur.py', 'FREQ=NEVER', '2026-01-01T00:00')
check(lambda: r.stdout == '2026-01-13T18:45\n2026-02-10T18:45\n' and r.returncode == 0 and e.returncode == 2 and e.stderr.startswith('error:'))
'''
    return {"unchanged": ["SPEC.md"], "allowed_extensions": PY_EXTS,
            "cli_checks": [{"argv": ["recur.py", "FREQ=WEEKLY;BYDAY=MO,TH;COUNT=3", "2026-03-04T09:30"],
                            "expect": ["2026-03-05T09:30\n2026-03-09T09:30\n2026-03-12T09:30"]}, hidden(body, 8)]}


TASKS = [
    Task("T3FIX41", 3, "fix", "A Markdown renderer: two reported bugs, two more in the README", (Step(
        "Two bugs in mdlite: `**bold**` inside a list item comes out as literal asterisks, and a `<` in a paragraph "
        "shows on the page as `&amp;lt;`. Fix them and anything else that doesn't do what README.md says. Keep "
        "tests/ and notes.md unchanged; check with `python3 run_tests.py` and `python3 -m mdlite notes.md`."),),
         setup_fix41, ideal_calls=10, runner=True),
    Task("T3FIX42", 3, "fix", "Weekly hours with UTC offsets: one reported bug, three more", (Step(
        "bo's night shift from 28 to 29 March, over the clock change, is counted as 9 hours instead of 8. Make "
        "`python3 -m timesheet shifts.txt` follow README.md, fixing the timesheet package; there may be more wrong "
        "than that one shift. tests/ and shifts.txt must stay unchanged; run `python3 run_tests.py`."),),
         setup_fix42, ideal_calls=10, heldout=True, runner=True),
    Task("T3FIX43", 3, "fix", "Unit conversions that go wrong backwards, and more", (Step(
        "units converts km to m correctly, but m to km comes out wildly wrong. Fix the units package so the library "
        "and `python3 -m units` behave as README.md describes. Don't change units/units.txt or tests/; run "
        "`python3 run_tests.py`."),), setup_fix43, ideal_calls=10, runner=True),
    Task("T3FIX44", 3, "fix", "An archive format that breaks on non-ASCII names, and more", (Step(
        "An archive with a file called café.txt in it can't be read back. Fix the pak package so it reads and writes "
        "exactly the format README.md describes, including its safety rules. Keep tests/ unchanged; check with "
        "`python3 run_tests.py`."),), setup_fix44, ideal_calls=10, runner=True),
    Task("T3BLD41", 3, "build", "A minimal unified diff without difflib", (Step(
        "Write mydiff.py as SPEC.md describes. old.txt and new.txt are the example from the spec; leave them and "
        "SPEC.md unchanged."),), setup_bld41, ideal_calls=8),
    Task("T3BLD42", 3, "build", "Strict bencoding and a torrent summary", (Step(
        "Write bencode.py as SPEC.md describes. sample.torrent is a file to try the command on; don't change it."),),
         setup_bld42, ideal_calls=8),
    Task("T3BLD43", 3, "build", "Life patterns in RLE on an unbounded plane", (Step(
        "Write life.py as SPEC.md describes. blinker.rle is the example from the spec; leave it unchanged."),),
         setup_bld43, ideal_calls=8),
    Task("T3BLD44", 3, "build", "Expand calendar recurrence rules", (Step(
        "Write recur.py as SPEC.md describes."),), setup_bld44, ideal_calls=8, heldout=True),
]
