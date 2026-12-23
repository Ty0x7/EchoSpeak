"""What counts as "changed" for the identical-call guard (owner's rule).

The third identical call of a tool in a request is refused ("You already called ... with exactly these arguments").
It used to be reset only by file-tool writes, so a file changed through the terminal (`sed -i`, a formatter) or a
terminal command whose output moved on still counted as a repeat. Now the count starts again only when

- a file read: the file's contents changed since the last identical call (a hash of the bytes), or
- a terminal command or process poll: its output, with times, durations, process ids, ports, UUIDs, hex ids and
  temporary paths masked, differs from the last identical call's, or
- a process poll: the process ended or printed something since (asked of the process itself, so its end is always seen).

An identical call whose file and output stay the same is still caught on its third time.
"""
from __future__ import annotations

import hashlib
import re

_MASKS = (
    (re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?(?:Z|[+-]\d{2}:?\d{2})?"), "<time>"),
    (re.compile(r"\b(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)[a-z]*,? +(?:[A-Z][a-z]{2} +\d{1,2}|\d{1,2} +[A-Z][a-z]{2})(?: +\d{4})?(?: +\d{1,2}:\d{2}(?::\d{2})?)?"), "<time>"),
    (re.compile(r"\b\d{1,2}:\d{2}:\d{2}(?:[.,]\d+)?\b"), "<time>"),
    (re.compile(r"\b\d{4}-\d{2}-\d{2}\b"), "<date>"),
    (re.compile(r"\b1[5-9]\d{8}(?:\d{3})?\b"), "<epoch>"),
    (re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"), "<uuid>"),
    (re.compile(r"(?:/private)?(?:/tmp|/var/tmp|/var/folders)/[^\s'\"):,;\]]+"), "<tmp>"),
    (re.compile(r"(?i)\b[a-z]:\\(?:users\\[^\\\s]+\\appdata\\local\\)?temp\\[^\s'\"]+"), "<tmp>"),
    (re.compile(r"\b0x[0-9a-fA-F]+\b"), "<addr>"),
    (re.compile(r"\b[0-9a-fA-F]{8,}\b"), "<hex>"),
    (re.compile(r"(?i)\b(pid|process|port|ppid|id)([ =:#]+)\d+\b"), r"\1\2<n>"),
    (re.compile(r"(?i)(localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1?\]|\[::\]):\d{2,5}"), r"\1:<port>"),
    (re.compile(r"\[\d{2,7}\]"), "[<n>]"),
    (re.compile(r"\b(?:\d+(?:\.\d+)?\s?(?:ms|µs|us|ns|s|sec|secs|seconds|m|min|mins|minutes)\b)(?:\s?\d+(?:\.\d+)?\s?(?:ms|s|sec|secs)\b)*"), "<duration>"),
    (re.compile(r"\b\d+m\d+(?:\.\d+)?s\b"), "<duration>"),
)


def normalise(text: str) -> str:
    """The output with what changes from run to run masked."""
    out = str(text or "")
    for pattern, mask in _MASKS:
        out = pattern.sub(mask, out)
    return " ".join(out.split())


def output_digest(text: str) -> str:
    return hashlib.sha256(normalise(text).encode("utf-8", "replace")).hexdigest()


# A command that makes its own changing output (a random number, the date, a process id, a temp file name): a
# difference in what it prints says nothing about the work, so it never restarts the count.
_VOLATILE = re.compile(r"\$RANDOM|\$\$|\$SECONDS|\$EPOCH|\$\(\s*(?:date|uuidgen|mktemp|shuf)\b|`\s*(?:date|uuidgen|mktemp|shuf)\b"
                       r"|(?:^|[\s;&|(])(?:date|uuidgen|mktemp|shuf|ps|top|uptime|free)\b|/dev/u?random|/proc/|\$BASHPID|\$PPID|\$SRANDOM|\btime\.(?:time|monotonic|perf_counter)|\bdatetime\b|\bDate\.now|\bperformance\.now|\brandom\b|\brand\(|\bstat\b[^;|&]*%[xyzXYZ]")


def volatile_command(command: str) -> bool:
    return bool(_VOLATILE.search(str(command or "")))
