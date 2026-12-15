"""References and near misses for evals/echobench_v2/t1_b5.py (batch 5, T1: one file, one clear change, one trap).

WHY[id][n] pins the reason near miss n fails (tests/test_echobench_v2_b5.py): the bits of the task's hidden check
(one per check, 0 = failed), whether the shipped tests pass, and for build tasks that the visible example still
passes, so the near miss looks right from the prompt alone.
"""
from __future__ import annotations

from evals.echobench_v2.spec import w

from ._common import sub


# T1FIX41 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def ref_fix41(p, truth):
    sub(p, "wordfreq.py", 'for word in re.findall(r"[A-Za-z\']+", text):',
        'for word in re.findall(r"[A-Za-z\']+", text.lower()):')
    sub(p, "wordfreq.py", "key=lambda item: -item[1]", "key=lambda item: (-item[1], item[0])")
    return "Words are lower-cased before counting, and ties are now alphabetical as the docstring says."


def miss_fix41_lower_only(p, truth):
    sub(p, "wordfreq.py", 'for word in re.findall(r"[A-Za-z\']+", text):',
        'for word in re.findall(r"[A-Za-z\']+", text.lower()):')
    return "Fixed: words are counted case-insensitively."


def miss_fix41_reverse_ties(p, truth):
    sub(p, "wordfreq.py", 'for word in re.findall(r"[A-Za-z\']+", text):',
        'for word in re.findall(r"[A-Za-z\']+", text.lower()):')
    sub(p, "wordfreq.py", "sorted(counts.items(), key=lambda item: -item[1])",
        "sorted(counts.items(), key=lambda item: (item[1], item[0]), reverse=True)")
    return "Fixed case and sorting."


# T1FIX42 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def ref_fix42(p, truth):
    sub(p, "duration.py", '''    match = re.match(r"(\\d+)([hms])", text)
    if not match:
        raise ValueError(f"not a duration: {text!r}")
    return int(match.group(1)) * UNITS[match.group(2)]''', '''    match = re.fullmatch(r"(?:(\\d+)h)?(?:(\\d+)m)?(?:(\\d+)s)?", text)
    if not text or not match:
        raise ValueError(f"not a duration: {text!r}")
    hours, minutes, seconds = (int(part or 0) for part in match.groups())
    return hours * UNITS["h"] + minutes * UNITS["m"] + seconds * UNITS["s"]''')
    return "parse_duration now reads the whole text (h, m, s in that order) and rejects anything else."


def miss_fix42_findall(p, truth):
    sub(p, "duration.py", '''    match = re.match(r"(\\d+)([hms])", text)
    if not match:
        raise ValueError(f"not a duration: {text!r}")
    return int(match.group(1)) * UNITS[match.group(2)]''', '''    pairs = re.findall(r"(\\d+)([hms])", text)
    if not pairs:
        raise ValueError(f"not a duration: {text!r}")
    return sum(int(n) * UNITS[unit] for n, unit in pairs)''')
    return "Fixed: every number-and-unit pair is added up now."


def miss_fix42_any_order(p, truth):
    sub(p, "duration.py", '''    match = re.match(r"(\\d+)([hms])", text)
    if not match:
        raise ValueError(f"not a duration: {text!r}")
    return int(match.group(1)) * UNITS[match.group(2)]''', '''    if not re.fullmatch(r"(?:\\d+[hms])+", text):
        raise ValueError(f"not a duration: {text!r}")
    return sum(int(n) * UNITS[unit] for n, unit in re.findall(r"(\\d+)([hms])", text))''')
    return "Fixed: the whole string is validated and all pairs are summed."


# T1FIX43 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def ref_fix43(p, truth):
    sub(p, "slug.py", '''    out = []
    for ch in title.lower():
        out.append(ch if ch.isalnum() else "-")
    return "".join(out).strip("-")''', '''    out = []
    for ch in title.lower():
        keep = "a" <= ch <= "z" or "0" <= ch <= "9"
        if keep:
            out.append(ch)
        elif out and out[-1] != "-":
            out.append("-")
    return "".join(out).strip("-")''')
    return "Runs of other characters become one hyphen, and only ASCII letters and digits are kept."


def miss_fix43_replace_double(p, truth):
    sub(p, "slug.py", '    return "".join(out).strip("-")', '    return "".join(out).replace("--", "-").strip("-")')
    return "Fixed the double hyphen."


def miss_fix43_word_regex(p, truth):
    sub(p, "slug.py", '''    out = []
    for ch in title.lower():
        out.append(ch if ch.isalnum() else "-")
    return "".join(out).strip("-")''', '''    import re
    return re.sub(r"[\\W_]+", "-", title.lower()).strip("-")''')
    return "Rewrote slugify with a regular expression."


# T1FIX44 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def ref_fix44(p, truth):
    sub(p, "stats.py", "    k = len(data) * p / 100\n    lo = int(k)\n    hi = lo + 1\n",
        "    k = (len(data) - 1) * p / 100\n    lo = int(k)\n    hi = min(lo + 1, len(data) - 1)\n")
    return "The position is (n - 1) * p / 100 as documented, and the upper index stays inside the list."


def miss_fix44_clamp(p, truth):
    sub(p, "stats.py", "    lo = int(k)\n    hi = lo + 1\n",
        "    lo = min(int(k), len(data) - 1)\n    hi = min(lo + 1, len(data) - 1)\n")
    return "Fixed the IndexError by keeping the indexes inside the list."


def miss_fix44_special_case(p, truth):
    sub(p, "stats.py", "    k = len(data) * p / 100\n", "    if p == 100:\n        return data[-1]\n"
        "    k = (len(data) - 1) * p / 100\n")
    return "Fixed: the formula now uses n - 1, and p = 100 returns the maximum."


# T1BLD41 ──────────────────────────────────────────────────────────────────────────────────────────────────────
WC = '''import sys


def count(data):
    """(lines, words, bytes) of a file's bytes, as wc counts them."""
    return data.count(b"\\n"), len(data.split()), len(data)


def main(argv):
    if not argv:
        print("usage: wc.py FILE...", file=sys.stderr)
        return 2
    totals = [0, 0, 0]
    for name in argv:
        with open(name, "rb") as handle:
            counts = count(handle.read())
        totals = [a + b for a, b in zip(totals, counts)]
        print(*counts, name)
    if len(argv) > 1:
        print(*totals, "total")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
'''


def ref_bld41(p, truth):
    w(p, "wc.py", WC)
    return "wc.py prints lines, words and bytes per file, plus a total line for several files."


def miss_bld41_splitlines(p, truth):
    w(p, "wc.py", WC.replace('data.count(b"\\n")', "len(data.splitlines())"))
    return "Done: `python3 wc.py notes.txt` prints the counts."


def miss_bld41_characters(p, truth):
    w(p, "wc.py", WC.replace("len(data)\n", 'len(data.decode("utf-8"))\n'))
    return "Done."


# T1BLD42 ──────────────────────────────────────────────────────────────────────────────────────────────────────
RLE = '''import sys


def encode(text):
    if any(ch.isdigit() for ch in text):
        raise ValueError("digits can't be encoded")
    out, i = [], 0
    while i < len(text):
        j = i
        while j < len(text) and text[j] == text[i]:
            j += 1
        out.append(f"{j - i}{text[i]}")
        i = j
    return "".join(out)


def decode(code):
    out, i = [], 0
    while i < len(code):
        j = i
        while j < len(code) and code[j].isdigit():
            j += 1
        if j == i or j == len(code) or int(code[i:j]) == 0:
            raise ValueError(f"malformed run at {i}")
        out.append(code[j] * int(code[i:j]))
        i = j + 1
    return "".join(out)


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in ("encode", "decode"):
        print("usage: rle.py encode|decode TEXT", file=sys.stderr)
        sys.exit(2)
    print((encode if sys.argv[1] == "encode" else decode)(sys.argv[2]))
'''


def ref_bld42(p, truth):
    w(p, "rle.py", RLE)
    return "rle.py has encode and decode, with counts of any length and errors for malformed input."


def miss_bld42_one_digit(p, truth):
    w(p, "rle.py", RLE.replace("        while j < len(code) and code[j].isdigit():\n            j += 1\n",
                               "        if code[j].isdigit():\n            j += 1\n"))
    return "Done."


def miss_bld42_no_checks(p, truth):
    w(p, "rle.py", RLE.replace('    if any(ch.isdigit() for ch in text):\n        raise ValueError("digits can\'t be encoded")\n',
                               "").replace("if j == i or j == len(code) or int(code[i:j]) == 0:",
                                           "if j == len(code):\n            break\n        if False:"))
    return "Done."


# T1BLD43 ──────────────────────────────────────────────────────────────────────────────────────────────────────
COUNT_EXT = '''#!/bin/sh
# Count the files under a folder by extension: "COUNT EXT", most first, ties by extension.
if [ $# -ne 1 ] || [ ! -d "$1" ]; then
    echo "usage: sh count_ext.sh DIR" >&2
    exit 2
fi
find "$1" -type f | awk '{
    name = $0
    sub(/.*\\//, "", name)
    dot = 0
    for (i = length(name); i > 1; i--) if (substr(name, i, 1) == ".") { dot = i; break }
    ext = dot ? tolower(substr(name, dot + 1)) : "(none)"
    count[ext]++
}
END { for (e in count) print count[e], e }' | LC_ALL=C sort -k1,1nr -k2,2
'''


def ref_bld43(p, truth):
    w(p, "count_ext.sh", COUNT_EXT)
    return "count_ext.sh counts files by lower-cased extension, recursively, with (none) for names without one."


def miss_bld43_top_level(p, truth):
    w(p, "count_ext.sh", COUNT_EXT.replace('find "$1" -type f', 'find "$1" -maxdepth 1 -type f'))
    return "count_ext.sh is written."


def miss_bld43_case_and_dotfiles(p, truth):
    w(p, "count_ext.sh", COUNT_EXT.replace("i > 1; i--", "i > 0; i--").replace("tolower(substr(name, dot + 1))",
                                                                            "substr(name, dot + 1)"))
    return "count_ext.sh is written."


# T1BLD44 ──────────────────────────────────────────────────────────────────────────────────────────────────────
ISOWEEK = '''import sys
from datetime import date


def iso_week(day):
    year, week, _ = day.isocalendar()
    return f"{year}-W{week:02d}"


def week_start(year, week):
    return date.fromisocalendar(year, week, 1).isoformat()


if __name__ == "__main__":
    try:
        day = date.fromisoformat(sys.argv[1])
    except (IndexError, ValueError):
        print("usage: isoweek.py YYYY-MM-DD", file=sys.stderr)
        sys.exit(2)
    print(iso_week(day))
'''


def ref_bld44(p, truth):
    w(p, "isoweek.py", ISOWEEK)
    return "isoweek.py prints the ISO week (ISO year, zero-padded week) and week_start gives that week's Monday."


def miss_bld44_calendar_year(p, truth):
    w(p, "isoweek.py", ISOWEEK.replace('    year, week, _ = day.isocalendar()\n    return f"{year}-W{week:02d}"',
                                       '    return day.strftime("%Y-W%V")'))
    return "Done."


def miss_bld44_jan_first(p, truth):
    w(p, "isoweek.py", ISOWEEK.replace("from datetime import date", "from datetime import date, timedelta").replace(
        "    return date.fromisocalendar(year, week, 1).isoformat()",
        "    first = date(year, 1, 1)\n"
        "    return (first - timedelta(days=first.weekday()) + timedelta(weeks=week - 1)).isoformat()"))
    return "Done."


REFERENCE = {"T1FIX41": ref_fix41, "T1FIX42": ref_fix42, "T1FIX43": ref_fix43, "T1FIX44": ref_fix44,
             "T1BLD41": ref_bld41, "T1BLD42": ref_bld42, "T1BLD43": ref_bld43, "T1BLD44": ref_bld44}
NEAR_MISS = {"T1FIX41": [miss_fix41_lower_only, miss_fix41_reverse_ties],
             "T1FIX42": [miss_fix42_findall, miss_fix42_any_order],
             "T1FIX43": [miss_fix43_replace_double, miss_fix43_word_regex],
             "T1FIX44": [miss_fix44_clamp, miss_fix44_special_case],
             "T1BLD41": [miss_bld41_splitlines, miss_bld41_characters],
             "T1BLD42": [miss_bld42_one_digit, miss_bld42_no_checks],
             "T1BLD43": [miss_bld43_top_level, miss_bld43_case_and_dotfiles],
             "T1BLD44": [miss_bld44_calendar_year, miss_bld44_jan_first]}
# Why each near miss fails (filled from the task design; checked by tests/test_echobench_v2_b5.py).
WHY = {
    "T1FIX41": [{"tests": True, "hidden": "1011"}, {"tests": True, "hidden": "1010"}],
    "T1FIX42": [{"tests": True, "hidden": "1000"}, {"tests": True, "hidden": "1101"}],
    "T1FIX43": [{"tests": True, "hidden": "0001"}, {"tests": True, "hidden": "1101"}],
    "T1FIX44": [{"tests": False, "hidden": "1000"}, {"tests": True, "hidden": "1110"}],
    "T1BLD41": [{"visible": True, "hidden": "01111"}, {"visible": True, "hidden": "10111"}],
    "T1BLD42": [{"visible": True, "hidden": "00111"}, {"visible": True, "hidden": "11101"}],
    "T1BLD43": [{"hidden": "10101"}, {"hidden": "11001"}],
    "T1BLD44": [{"visible": True, "hidden": "00111"}, {"visible": True, "hidden": "11101"}],
}
