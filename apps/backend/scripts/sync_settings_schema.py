"""Write the shared settings list (settings_schema.py) where the other looks keep their offline copy.

    python scripts/sync_settings_schema.py          # rewrite the copies
    python scripts/sync_settings_schema.py --check  # exit 1 when a copy is out of date (the tests do the same)

Both looks fetch GET /settings/schema when a backend is there and fall back to these copies, so the words are the
same offline and before the first fetch.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import settings_schema  # noqa: E402

COPIES = (
    ROOT.parent / "terminal" / "echospeak_cli" / "settings_schema.json",
    ROOT.parent / "web" / "src" / "settings" / "settingsSchema.json",
)


def text() -> str:
    return json.dumps(settings_schema.schema_payload(), indent=1, ensure_ascii=False, sort_keys=True) + "\n"


def main(argv: list[str]) -> int:
    stale = [p for p in COPIES if not p.exists() or p.read_text(encoding="utf-8") != text()]
    if "--check" in argv:
        for p in stale:
            print(f"out of date: {p}")
        return 1 if stale else 0
    for p in COPIES:
        p.write_text(text(), encoding="utf-8")
        print(f"wrote {p}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
