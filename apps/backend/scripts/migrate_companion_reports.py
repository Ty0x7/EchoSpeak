"""Tag the Companion's saved agent reports as kind "agent_report" in one EchoSpeak memory store. Dry run by default.

    python scripts/migrate_companion_reports.py                       # shows the counts, changes nothing
    python scripts/migrate_companion_reports.py --apply               # backs up, verifies the backup, then tags

Before 16 Dec 2026, knowledge.remember saved every Claude Code / Codex report as a plain "project" memory, and the
automatic recall could carry them into unrelated requests. New reports carry kind "agent_report"
(agent/companion/report_shape.py). This script tags the old ones the same way. It never deletes, never changes a
record's text, type, scope or status, and only touches records that have all three marks of a Companion report:
metadata source "echo-companion", a "companion:" semantic key, and the report text prefix #403 recognises.

The store is the canonical ``records.json`` (agent/memory.py), at
``<data dir>/memory/conversation_index/records.json`` (config.MEMORY_DIR / "conversation_index"). The default data
dir is the desktop app's, ``$XDG_DATA_HOME/ai.echospeak.desktop/runtime`` (agent/endpoint_file.default_data_dir,
apps/desktop/src-tauri/src/lib.rs), which the shared backend uses too. The FAISS index is not touched: recall checks
each hit against records.json, so the kind there is what counts.

Safety:
- refuses while a backend for that data dir is running (its endpoint file, or any process whose ECHOSPEAK_DATA_DIR
  is that folder), unless --force;
- with --apply, first writes ``records.json.backup-<UTC timestamp>`` beside the store (mode 0600) and verifies it:
  same SHA-256 as the source, parses as JSON, same record count. records.json is a JSON file, not SQLite, so the
  verified copy takes the place of sqlite3's online backup and integrity_check;
- writes the result to a temporary file, fsyncs it and swaps it in atomically.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import time
import uuid
from collections import Counter
from pathlib import Path
from typing import Any, Optional

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.companion.report_shape import AGENT_REPORT, is_tagged, saved_by_companion  # noqa: E402  (no config import)

RECORDS = Path("memory") / "conversation_index" / "records.json"


def default_data_dir() -> Path:
    base = os.environ.get("XDG_DATA_HOME", "").strip() or str(Path.home() / ".local" / "share")
    return Path(base) / "ai.echospeak.desktop" / "runtime"


def _same(a: Any, b: Any) -> bool:
    try:
        return os.path.realpath(os.path.expanduser(str(a))) == os.path.realpath(os.path.expanduser(str(b)))
    except (TypeError, ValueError):
        return False


def running_backends(data_dir: Path) -> list[str]:
    """Why we think a backend is using this data dir: its live endpoint file, or a process with it in its env."""
    found: list[str] = []
    try:
        from agent.endpoint_file import read_endpoint  # loguru only; never imports config with an explicit dir

        live = read_endpoint(data_dir)
        if live:
            found.append(f"endpoint file names live pid {live.get('pid')} on port {live.get('port')}")
    except Exception:
        pass
    me = os.getpid()
    for entry in Path("/proc").glob("[0-9]*"):
        if int(entry.name) == me:
            continue
        try:
            env = (entry / "environ").read_bytes().split(b"\0")
        except OSError:
            continue
        for item in env:
            if item.startswith(b"ECHOSPEAK_DATA_DIR=") and _same(item.split(b"=", 1)[1].decode(errors="replace"), data_dir):
                try:
                    cmd = (entry / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")[:120]
                except OSError:
                    cmd = "?"
                found.append(f"pid {entry.name} has ECHOSPEAK_DATA_DIR set to it ({cmd.strip()})")
                break
    return found


def load(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or not isinstance(payload.get("records"), dict):
        raise SystemExit(f"{path} has no object-valued 'records' field; not an EchoSpeak memory store")
    return payload


def counts(records: dict[str, dict[str, Any]]) -> dict[str, Any]:
    reports = [r for r in records.values() if isinstance(r, dict) and saved_by_companion(r)]
    return {
        "records": len(records),
        "by_type": dict(Counter(str(r.get("memory_type") or "?") for r in records.values() if isinstance(r, dict))),
        "companion_reports": len(reports),
        "companion_reports_active": sum(1 for r in reports if r.get("active", True)),
        "tagged_agent_report": sum(1 for r in records.values() if isinstance(r, dict) and is_tagged(r)),
        "to_tag": sum(1 for r in reports if not is_tagged(r)),
    }


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def backup(path: Path, expected_records: int) -> Path:
    """A verified copy beside the store. Raises SystemExit unless it matches byte for byte and parses."""
    target = path.with_name(f"{path.name}.backup-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}")
    if target.exists():
        raise SystemExit(f"backup {target} already exists; not overwriting it")
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with path.open("rb") as source, os.fdopen(fd, "wb") as out:
        shutil.copyfileobj(source, out)
        out.flush()
        os.fsync(out.fileno())
    problems = []
    if sha256(target) != sha256(path):
        problems.append("checksum differs from the source")
    try:
        if len(load(target)["records"]) != expected_records:
            problems.append("record count differs from the source")
    except (ValueError, SystemExit) as exc:
        problems.append(f"does not parse: {exc}")
    if problems:
        raise SystemExit(f"backup {target} failed verification ({'; '.join(problems)}); store left unchanged")
    return target


def tag(records: dict[str, dict[str, Any]], now: str) -> int:
    changed = 0
    for record in records.values():
        if not isinstance(record, dict) or not saved_by_companion(record) or is_tagged(record):
            continue
        record["kind"] = AGENT_REPORT
        meta = record.get("metadata")
        if isinstance(meta, dict):
            meta["kind"] = AGENT_REPORT
            meta["kind_migrated_at"] = now
        changed += 1
    return changed


def write(path: Path, payload: dict[str, Any]) -> None:
    temp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temp.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp, path.stat().st_mode & 0o777)
        os.replace(temp, path)
    finally:
        if temp.exists():
            temp.unlink()


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--data-dir", type=Path, default=None,
                        help="EchoSpeak data dir (default: $XDG_DATA_HOME/ai.echospeak.desktop/runtime)")
    parser.add_argument("--apply", action="store_true", help="make the change (default is a dry run)")
    parser.add_argument("--dry-run", action="store_true", help="show the counts only (the default)")
    parser.add_argument("--force", action="store_true", help="run even if a backend seems to use this data dir")
    args = parser.parse_args(argv)
    if args.apply and args.dry_run:
        parser.error("--apply and --dry-run are exclusive")
    data_dir = (args.data_dir or default_data_dir()).expanduser()
    path = data_dir / RECORDS
    if not path.is_file():
        print(f"No memory store at {path}", file=sys.stderr)
        return 2
    busy = running_backends(data_dir)
    if busy and not args.force:
        print("Refusing: an EchoSpeak backend seems to be using this data dir. Stop it first, or pass --force.",
              file=sys.stderr)
        for reason in busy:
            print(f"  - {reason}", file=sys.stderr)
        return 3
    payload = load(path)
    before = counts(payload["records"])
    print(f"Store: {path}")
    print("Before:", json.dumps(before, sort_keys=True))
    if not args.apply:
        print(f"Dry run: {before['to_tag']} report(s) would be tagged kind={AGENT_REPORT}. Nothing changed. "
              "Run again with --apply to back up and tag.")
        return 0
    if before["to_tag"] == 0:
        print("Nothing to tag; no backup made, store unchanged.")
        return 0
    saved = backup(path, before["records"])
    print(f"Backup: {saved} (verified: same SHA-256, parses, {before['records']} records)")
    changed = tag(payload["records"], time.strftime("%Y-%m-%dT%H:%M:%S"))
    write(path, payload)
    after = counts(load(path)["records"])
    print("After: ", json.dumps(after, sort_keys=True))
    if after["records"] != before["records"] or after["to_tag"] != 0:
        print(f"Unexpected result; restore with: cp {saved} {path}", file=sys.stderr)
        return 4
    print(f"Tagged {changed} report(s). Nothing deleted. To undo: stop the backend, then cp {saved} {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
