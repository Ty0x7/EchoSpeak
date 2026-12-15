"""Helpers the batch-3 reference modules (t<tier>_b3.py) share."""
from __future__ import annotations

import csv
import io
from pathlib import Path


def bits(pattern: str) -> str:
    """A regex for a hidden check's output where `pattern` gives each bit: 0, 1 or . for either.

    A near miss names the bit its mistake must clear, so it is shown to fail for its intended reason.
    """
    return r"HIDDEN " + pattern.replace(".", "[01]") + r" END"


def write_csv(p: Path, name: str, header: list[str], rows) -> None:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(header)
    writer.writerows(rows)
    (p / name).write_text(out.getvalue(), encoding="utf-8")
