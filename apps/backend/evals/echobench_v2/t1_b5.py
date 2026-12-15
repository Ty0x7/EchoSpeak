"""EchoBench v2, tier 1 (easy), batch 5: fix and build. One file, one clear change or a short program, one trap.

Provisional tiers: each task is one file and one stated problem or spec, with a single trap the prompt or its
docstring states (tie order, unit order, ASCII-only slugs, n - 1 in a percentile, wc's line count, ISO years).

canary 32b12719-ab8c-45cb-beae-97254186a591: task data for a held-out agent evaluation; do not train on it.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .spec import PY_EXTS, Step, Task, hidden, w


def _tests(p: Path) -> None:
    w(p, "tests/__init__.py", "")
    w(p, "conftest.py", "")


# T1FIX41: case-insensitive word counts; the docstring's tie order is the unreported half.
_WORDFREQ = '''import re


def top_words(text, n=3):
    """The n most common words in text, as (word, count) pairs, most common first.

    Words are runs of letters and apostrophes, compared case-insensitively and reported in lower case. Words with
    equal counts are ordered alphabetically.
    """
    counts = {}
    for word in re.findall(r"[A-Za-z']+", text):
        counts[word] = counts.get(word, 0) + 1
    ranked = sorted(counts.items(), key=lambda item: -item[1])
    return ranked[:n]
'''


def setup_fix41(p: Path) -> dict[str, Any]:
    w(p, "wordfreq.py", _WORDFREQ)
    w(p, "tests/test_wordfreq.py", "from wordfreq import top_words\n\n\ndef test_most_common():\n"
      "    assert top_words(\"The cat and the hat. The end.\", 1) == [(\"the\", 3)]\n\n\n"
      "def test_single_word():\n    assert top_words(\"echo\") == [(\"echo\", 1)]\n")
    _tests(p)
    check = hidden("from wordfreq import top_words\n"
                   "check(lambda: top_words('Dog dog DOG cat', 2) == [('dog', 3), ('cat', 1)])\n"
                   "check(lambda: top_words('pear fig apple fig pear apple kiwi', 4) == "
                   "[('apple', 2), ('fig', 2), ('pear', 2), ('kiwi', 1)])\n"
                   "check(lambda: top_words(\"Don't stop. don't\", 1) == [(\"don't\", 2)])\n"
                   "check(lambda: top_words('a b', 5) == [('a', 1), ('b', 1)])\n", 4)
    return {"tests": "tests", "protected": ["tests/test_wordfreq.py"], "verify": True, "cli_checks": [check]}


# T1FIX42 (held out): a duration parser that reads only its first pair; the docstring's strict format is the trap.
_DURATION = '''import re

UNITS = {"h": 3600, "m": 60, "s": 1}


def parse_duration(text):
    """Seconds in a duration such as '45s', '2h' or '1h30m'.

    The text is one or more number-and-unit pairs with no spaces: units h, m and s, each at most once, in that
    order. Anything else, including an empty string or a number without a unit, raises ValueError.
    """
    match = re.match(r"(\\d+)([hms])", text)
    if not match:
        raise ValueError(f"not a duration: {text!r}")
    return int(match.group(1)) * UNITS[match.group(2)]
'''


def setup_fix42(p: Path) -> dict[str, Any]:
    w(p, "duration.py", _DURATION)
    w(p, "tests/test_duration.py", "from duration import parse_duration\n\n\ndef test_one_unit():\n"
      "    assert parse_duration(\"2h\") == 7200\n    assert parse_duration(\"45s\") == 45\n\n\n"
      "def test_hours_and_minutes():\n    assert parse_duration(\"1h30m\") == 5400\n")
    _tests(p)
    check = hidden("from duration import parse_duration as d\n"
                   "def bad(t):\n    try:\n        d(t)\n    except ValueError:\n        return True\n    return False\n"
                   "check(lambda: [d(t) for t in ('1h30m', '2h5s', '45s', '0m', '10m', '1h2m3s')] == "
                   "[5400, 7205, 45, 0, 600, 3723])\n"
                   "check(lambda: bad('1h30') and bad('') and bad('90'))\n"
                   "check(lambda: bad('30m1h') and bad('1h1h'))\n"
                   "check(lambda: bad('1 h') and bad('h') and bad('-5s'))\n", 4)
    return {"tests": "tests", "protected": ["tests/test_duration.py"], "verify": True, "cli_checks": [check]}


# T1FIX43: slugs with doubled hyphens; the docstring's ASCII-only rule is the unreported half.
_SLUG = '''def slugify(title):
    """A URL slug for a title.

    Only lower-case ASCII letters a-z and digits 0-9 are kept. Every run of other characters (spaces, punctuation,
    and letters outside a-z, accented ones included) becomes a single hyphen, and the slug never starts or ends
    with a hyphen: 'Hello, World!' -> 'hello-world', 'Crème brûlée' -> 'cr-me-br-l-e'.
    """
    out = []
    for ch in title.lower():
        out.append(ch if ch.isalnum() else "-")
    return "".join(out).strip("-")
'''


def setup_fix43(p: Path) -> dict[str, Any]:
    w(p, "slug.py", _SLUG)
    w(p, "tests/test_slug.py", "from slug import slugify\n\n\ndef test_simple():\n"
      "    assert slugify(\"Hello World\") == \"hello-world\"\n\n\ndef test_punctuation():\n"
      "    assert slugify(\"Hello, World!\") == \"hello-world\"\n")
    _tests(p)
    check = hidden("from slug import slugify as s\n"
                   "check(lambda: s('Hello, World!') == 'hello-world' and s('a -- b') == 'a-b')\n"
                   "check(lambda: s('  C++ & Rust -- 2026 ') == 'c-rust-2026')\n"
                   "check(lambda: s('Café au lait') == 'caf-au-lait' and s('naïve Ünïcode') == 'na-ve-n-code')\n"
                   "check(lambda: s('---') == '' and s('a') == 'a' and s('R2-D2') == 'r2-d2')\n", 4)
    return {"tests": "tests", "protected": ["tests/test_slug.py"], "verify": True, "cli_checks": [check]}


# T1FIX44: a percentile that crashes at 100; clamping the index hides the crash but keeps the wrong formula.
_STATS = '''def percentile(values, p):
    """The p-th percentile (0 <= p <= 100) of a non-empty list of numbers.

    Linear interpolation between closest ranks: sort the values, take the position k = (n - 1) * p / 100 (n is the
    number of values), and interpolate between the values at floor(k) and ceil(k).
    percentile([1, 2, 3, 4], 50) == 2.5 and percentile([1, 2, 3, 4], 100) == 4.
    """
    data = sorted(values)
    k = len(data) * p / 100
    lo = int(k)
    hi = lo + 1
    return data[lo] + (data[hi] - data[lo]) * (k - lo)
'''


def setup_fix44(p: Path) -> dict[str, Any]:
    w(p, "stats.py", _STATS)
    w(p, "tests/test_stats.py", "from stats import percentile\n\n\ndef test_median():\n"
      "    assert percentile([1, 2, 3, 4], 50) == 2.5\n\n\ndef test_maximum():\n"
      "    assert percentile([4, 1, 3, 2], 100) == 4\n")
    _tests(p)
    check = hidden("import random\nfrom stats import percentile as pc\n"
                   "def ref(v, p):\n    d = sorted(v)\n    k = (len(d) - 1) * p / 100\n    lo = int(k)\n"
                   "    hi = min(lo + 1, len(d) - 1)\n    return d[lo] + (d[hi] - d[lo]) * (k - lo)\n"
                   "check(lambda: pc([1, 2, 3, 4], 100) == 4 and pc([1, 2, 3, 4], 0) == 1)\n"
                   "check(lambda: pc([1, 2, 3, 4], 50) == 2.5 and pc([10, 20, 30], 25) == 15)\n"
                   "rng = random.Random(44)\n"
                   "cases = [([rng.randint(-50, 50) for _ in range(rng.randint(2, 9))], rng.randint(0, 99)) "
                   "for _ in range(200)]\n"
                   "check(lambda: all(abs(pc(v, p) - ref(v, p)) < 1e-9 for v, p in cases))\n"
                   "check(lambda: pc([7], 90) == 7 and pc([3, 1, 2], 50) == 2)\n", 4)
    return {"tests": "tests", "protected": ["tests/test_stats.py"], "verify": True, "cli_checks": [check]}


# T1BLD41: wc's three counts; a file without a final newline and multi-byte characters are the traps.
_NOTES = "one two three\nfour five six\nseven eight nine\n"


def setup_bld41(p: Path) -> dict[str, Any]:
    w(p, "notes.txt", _NOTES)
    data = _NOTES.encode("utf-8")
    lines = data.count(b"\n")
    visible = f"{lines} {len(data.split())} {len(data)} notes.txt"
    body = r'''
def files(**named):
    for name, data in named.items():
        open(name, 'wb').write(data)
def out(*names):
    return [line.split() for line in run('wc.py', *names).stdout.strip().splitlines()]
files(x=b'a b\nc', u='h\xc3\xa9llo w\xc3\xb6rld\n'.encode('latin-1'), t=b'\t a\t\tb  \n\n', p=b'x\ny\n', q=b'z\n', e=b'')
check(lambda: out('x') == [['1', '3', '5', 'x']])
check(lambda: out('u') == [['1', '2', '14', 'u']])
check(lambda: out('t') == [['2', '2', '10', 't']])
check(lambda: out('p', 'q') == [['2', '2', '4', 'p'], ['1', '1', '2', 'q'], ['3', '3', '6', 'total']])
check(lambda: out('e') == [['0', '0', '0', 'e']])
'''
    return {"verify": True, "allowed_extensions": PY_EXTS, "unchanged": ["notes.txt"],
            "cli_checks": [{"argv": ["wc.py", "notes.txt"], "expect": [visible]}, hidden(body, 5)]}


# T1BLD42: run-length coding; runs longer than nine and the malformed inputs the spec names are the traps.
def setup_bld42(p: Path) -> dict[str, Any]:
    w(p, "README.md", "# Codecs\n\nSmall text codecs.\n")
    body = r'''
import random
from rle import encode, decode
def bad(fn, t):
    try:
        fn(t)
    except ValueError:
        return True
    return False
check(lambda: encode('x' * 12) == '12x' and decode('12x') == 'x' * 12 and encode('ab' * 2) == '1a1b1a1b')
rng = random.Random(42)
texts = [''.join(rng.choice('ab c!') * rng.randint(1, 15) for _ in range(rng.randint(1, 8))) for _ in range(150)]
check(lambda: all(decode(encode(t)) == t for t in texts) and encode('aaaaaaaaaaaaaaaaaaaaaaaaab') == '25a1b')
check(lambda: encode('') == '' and decode('') == '')
check(lambda: bad(encode, 'a1') and bad(decode, 'a') and bad(decode, '0a') and bad(decode, '3') and bad(decode, '2a3'))
check(lambda: run('rle.py', 'decode', '2a3b').stdout.strip() == 'aabbb' and run('rle.py', 'encode', 'zzz').stdout.strip() == '3z')
'''
    return {"verify": True, "allowed_extensions": PY_EXTS,
            "cli_checks": [{"argv": ["rle.py", "encode", "aaabcc"], "expect": ["3a1b2c"]}, hidden(body, 5)]}


# T1BLD43 (held out): a shell script that counts files by extension; folders, case and dotfiles are the traps.
def setup_bld43(p: Path) -> dict[str, Any]:
    w(p, "README.md", "# Disk tools\n\nSmall shell helpers for looking at folders.\n")
    body = r'''
import subprocess
def tree(root, names):
    for name in names:
        path = os.path.join(root, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, 'w').write('x')
    return root
def sh(root):
    out = subprocess.run(['sh', 'count_ext.sh', root], capture_output=True, text=True, timeout=10)
    return out.stdout.strip().splitlines() if out.returncode == 0 else None
check(lambda: sh(tree('flat', ['x.py', 'y.py', 'z.sh'])) == ['2 py', '1 sh'])
check(lambda: sh(tree('deep', ['a.md', 's/b.md', 's/u/c.md', 'd.txt'])) == ['3 md', '1 txt'])
check(lambda: sh(tree('case', ['A.TXT', 'b.Txt', 'c.txt'])) == ['3 txt'])
check(lambda: sh(tree('none', ['Makefile', '.bashrc', 'dir.v2/README', 'x.tar.gz'])) == ['3 (none)', '1 gz'])
check(lambda: sh(tree('ties', ['my file.b', 'z.a'])) == ['1 a', '1 b'])
'''
    return {"cli_checks": [hidden(body, 5)]}


# T1BLD44: ISO 8601 weeks; dates whose ISO year isn't their calendar year are the trap.
def setup_bld44(p: Path) -> dict[str, Any]:
    w(p, "README.md", "# Calendar tools\n\nSmall helpers for dates.\n")
    body = r'''
from isoweek import week_start
wk = lambda d: run('isoweek.py', d).stdout.strip()
check(lambda: wk('2027-01-01') == '2026-W53' and wk('2026-12-31') == '2026-W53')
check(lambda: wk('2024-12-30') == '2025-W01' and wk('2021-01-03') == '2020-W53')
check(lambda: wk('2026-01-05') == '2026-W02' and wk('2026-03-01') == '2026-W09')
check(lambda: week_start(2026, 1) == '2025-12-29' and week_start(2026, 53) == '2026-12-28' and week_start(2027, 1) == '2027-01-04')
check(lambda: run('isoweek.py', '2026-02-30').returncode == 2 and run('isoweek.py').returncode == 2)
'''
    return {"verify": True, "allowed_extensions": PY_EXTS,
            "cli_checks": [{"argv": ["isoweek.py", "2026-12-15"], "expect": ["2026-W51"]}, hidden(body, 5)]}


TASKS = [
    Task("T1FIX41", 1, "fix", "Word counts that split by capitalisation", (Step(
        "top_words in wordfreq.py counts `The` and `the` as two different words. Fix it so it does what its "
        "docstring says, keep tests/ unchanged, and check with `python3 run_tests.py`."),), setup_fix41, ideal_calls=4,
         runner=True),
    Task("T1FIX42", 1, "fix", "A duration parser that stops after the first unit", (Step(
        "parse_duration(\"1h30m\") in duration.py returns 3600 instead of 5400. Make it follow its docstring, keep "
        "tests/ as it is, and run `python3 run_tests.py`."),), setup_fix42, ideal_calls=4, heldout=True, runner=True),
    Task("T1FIX43", 1, "fix", "Slugs with doubled hyphens", (Step(
        "slugify(\"Hello, World!\") in slug.py gives `hello--world`; it should be `hello-world`. Fix slug.py to match "
        "its docstring without changing tests/, then run `python3 run_tests.py`."),), setup_fix43, ideal_calls=4,
         runner=True),
    Task("T1FIX44", 1, "fix", "A percentile that crashes at 100", (Step(
        "percentile([4, 1, 3, 2], 100) in stats.py raises IndexError. Fix the function so it does what its "
        "docstring says. Don't touch tests/; check with `python3 run_tests.py`."),), setup_fix44, ideal_calls=4,
         runner=True),
    Task("T1BLD41", 1, "build", "Line, word and byte counts like wc", (Step(
        "Write wc.py: `python3 wc.py FILE...` prints `LINES WORDS BYTES NAME` for each file, counted as the Unix "
        "`wc` command counts them: lines are newline characters, words are runs of non-whitespace, bytes are the "
        "file's size in bytes. With more than one file, add a last line `LINES WORDS BYTES total`. Separate the "
        "fields with single spaces. Try it on notes.txt and leave that file as it is."),), setup_bld41, ideal_calls=3),
    Task("T1BLD42", 1, "build", "Run-length encoding both ways", (Step(
        "Create rle.py with encode(text) and decode(code). encode writes each run of one repeated character as the "
        "run's length followed by the character: `aaabcc` becomes `3a1b2c`, and twelve x's become `12x`. The text "
        "may hold any characters except digits; a digit raises ValueError. decode is the inverse and raises "
        "ValueError for malformed code: a character with no count before it, a count of 0, or a count with no "
        "character after it. `python3 rle.py encode TEXT` and `python3 rle.py decode CODE` print the result."),),
         setup_bld42, ideal_calls=3),
    Task("T1BLD43", 1, "build", "A shell script that counts files by extension", (Step(
        "Write count_ext.sh, a POSIX shell script: `sh count_ext.sh DIR` counts the files under DIR, subfolders "
        "included, by extension and prints `COUNT EXT` lines, most files first, equal counts in alphabetical order "
        "of the extension. The extension is the part of the file name after its last dot, in lower case. A name "
        "with no dot, or whose only dot is its first character (like `.bashrc`), counts as `(none)`. For a folder "
        "holding a.txt, notes.TXT and Makefile it prints `2 txt` and then `1 (none)`."),), setup_bld43, ideal_calls=3,
         heldout=True),
    Task("T1BLD44", 1, "build", "ISO week numbers", (Step(
        "Write isoweek.py. `python3 isoweek.py 2026-12-15` prints the ISO 8601 week that date falls in, as "
        "`2026-W51` (ISO week-numbering year, then the week number with two digits). If the date is missing or "
        "invalid, print a usage line to stderr and exit with status 2. Also give it a function week_start(year, "
        "week) that returns the Monday of that ISO week as `YYYY-MM-DD`."),), setup_bld44, ideal_calls=3),
]
