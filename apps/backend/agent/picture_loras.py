"""LoRAs for pictures made on this PC: small add-on files that teach the picture model a style or a subject.

The person downloads one themselves and tells Echo, or adds it in Creations settings. Echo keeps a link to the file
where it is; nothing is copied, changed or fetched, and removing one only forgets the link.

Only ``.safetensors`` files are read, and only their header (names and shapes, no code). A LoRA works with the model it
was made for, so the layer names and sizes decide that, not the file's name. Its name and trigger words pass the same
word check as a request (agent/image_safety.py). That check can't see what a LoRA was trained on.
"""
from __future__ import annotations

import json
import os
import re
import struct
import threading
from pathlib import Path
from typing import Any, Optional

from agent import image_safety
from agent.atomic_replace import replace as atomic_replace

MODEL = "z-image-turbo"      # the only picture model LoRAs were tried with
MOST_ON = 3                  # used together in one picture
_WIDTH = 3840                # Z-Image's layer width
_LARGEST_HEADER = 32_000_000
_LAYER = re.compile(r"layers[._]\d+[._](?:attention|feed_forward)[._].*(?:lora_A|lora_down)(?:\.default)?\.weight$")
_LOCK = threading.RLock()


def _store() -> Path:
    from agent import local_images
    return local_images.ROOT / "loras.json"


def _read() -> list[dict[str, Any]]:
    try:
        rows = json.loads(_store().read_text(encoding="utf-8"))
        return [row for row in rows if isinstance(row, dict) and row.get("id") and row.get("path")]
    except (OSError, ValueError, TypeError):
        return []


def _write(rows: list[dict[str, Any]]) -> None:
    path = _store()
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(".part")
    part.write_text(json.dumps(rows, indent=1, ensure_ascii=False), encoding="utf-8")
    atomic_replace(part, path)


def _path(text: str) -> Path:
    """The file a person means: with or without quotes, ``~`` or ``file://``."""
    text = str(text or "").strip().strip("'\"")
    if text.startswith("file://"):
        from urllib.parse import unquote, urlsplit
        text = unquote(urlsplit(text).path)
    path = Path(text).expanduser()
    if not path.is_absolute():
        path = downloads() / path
    return path


def downloads() -> Path:
    """The person's own downloads folder, also when it has another name in their language."""
    home = Path.home()
    try:
        config = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config") / "user-dirs.dirs"
        found = re.search(r'^XDG_DOWNLOAD_DIR="(.+)"', config.read_text(encoding="utf-8"), re.MULTILINE)
        if found:
            return Path(found[1].replace("$HOME", str(home)))
    except OSError:
        pass
    return home / "Downloads"


def _trigger(meta: dict[str, Any]) -> str:
    """The words the maker says switch it on, when the file names them."""
    for key in ("modelspec.trigger_phrase", "trigger_phrase", "ss_trigger_words"):
        if str(meta.get(key) or "").strip():
            return " ".join(str(meta[key]).split())[:200]
    try:   # the training folder is called "<repeats>_<trigger>"
        folders = list(json.loads(meta.get("ss_tag_frequency") or "{}"))
    except (ValueError, TypeError):
        folders = []
    named = re.fullmatch(r"\d+_(.+)", folders[0]) if len(folders) == 1 else None
    return " ".join(named[1].split())[:200].rstrip(".") if named else ""


def inspect(path: Path) -> dict[str, Any]:
    """What a file is, from its header alone. Raises ValueError with a sentence for the person."""
    if path.suffix.lower() != ".safetensors":
        raise ValueError("A LoRA has to be a .safetensors file. Other kinds can hold programs, so I don't open them.")
    try:
        size = path.stat().st_size
        with path.open("rb") as handle:
            length = struct.unpack("<Q", handle.read(8))[0]
            if not 2 <= length <= min(_LARGEST_HEADER, size - 8):
                raise ValueError
            header = json.loads(handle.read(length))
        meta = header.pop("__metadata__", None) or {}
        shapes = {str(key): value["shape"] for key, value in header.items()}
        end = max((value["data_offsets"][1] for value in header.values()), default=0)
    except FileNotFoundError:
        raise ValueError(f"I can't find {path.name}. Is it still in the same place?") from None
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, struct.error):
        raise ValueError(f"I can't read {path.name}. The download may be broken or not finished.") from None
    if size < 8 + length + end:
        raise ValueError(f"{path.name} isn't complete. Is it still downloading?")
    layers = [shape for key, shape in shapes.items() if _LAYER.search(key)]
    if not any("lora" in key.lower() for key in shapes):
        raise ValueError(f"{path.name} isn't a LoRA.")
    if not layers or not any(shape and shape[-1] == _WIDTH for shape in layers):
        raise ValueError(f"{path.name} was made for another picture model. I need one made for Z-Image or Z-Image-Turbo.")
    return {"size_bytes": size, "trigger": _trigger(meta)}


def _check_words(name: str, trigger: str) -> None:
    """The same refusals as for a request; a LoRA of a real person is asked for as a photo of them."""
    words = " ".join(re.sub(r"[_\-.]+|(?<=[a-z])(?=[A-Z])", " ", name).split())
    for text in (f"a photo of {words}", f"a photo of {words.title()}", f"a photo of {trigger}"):
        image_safety.check_request(text)


def rows() -> list[dict[str, Any]]:
    """The linked LoRAs, for the settings page and the tool."""
    return [{**row, "missing": not Path(row["path"]).is_file()} for row in _read()]


def find() -> list[dict[str, Any]]:
    """LoRAs in the downloads folder that fit and aren't linked yet, newest first."""
    linked = {row["path"] for row in _read()}
    found = []
    try:
        files = sorted(downloads().glob("*.safetensors"), key=lambda p: p.stat().st_mtime, reverse=True)[:40]
    except OSError:
        files = []
    for path in files:
        if str(path) in linked:
            continue
        try:
            found.append({"path": str(path), "name": path.stem, **inspect(path)})
        except ValueError:
            continue
    return found


def add(path: str = "", *, name: str = "", trigger: str = "", strength: float = 1.0) -> dict[str, Any]:
    """Link a LoRA. Without a path: the only new one in the downloads folder."""
    if str(path or "").strip():
        file = _path(path)
    else:
        found = find()
        if not found:
            raise ValueError(f"I found no new LoRA for this model in {downloads()}. Tell me where the file is.")
        if len(found) > 1:
            raise ValueError("I found more than one. Which one? " + ", ".join(Path(f["path"]).name for f in found[:10]))
        file = Path(found[0]["path"])
    facts = inspect(file)
    name = " ".join(str(name or "").split())[:80] or " ".join(re.sub(r"[_\-]+", " ", file.stem).split())[:80]
    trigger = " ".join(str(trigger or "").split())[:200] or facts["trigger"]
    _check_words(f"{name} {file.stem}", trigger)
    file = file.resolve()
    with _LOCK:
        known = _read()
        row = next((r for r in known if r["path"] == str(file)), None)
        if row is None:
            base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "lora"
            taken, number, key = {r["id"] for r in known}, 2, base
            while key in taken:
                key, number = f"{base}-{number}", number + 1
            row = {"id": key, "path": str(file), "model": MODEL, "on": sum(1 for r in known if r["on"]) < MOST_ON}
            known.append(row)
        row.update(name=name, trigger=trigger, strength=_strength(strength), size_bytes=facts["size_bytes"])
        _write(known)
        return dict(row)


def _strength(value: Any) -> float:
    try:
        number = round(float(value), 2)
    except (TypeError, ValueError):
        raise ValueError("Strength is a number from 0.1 to 2. 1 is normal.") from None
    if not 0.1 <= number <= 2:   # also NaN
        raise ValueError("Strength is a number from 0.1 to 2. 1 is normal.")
    return number


def _named(known: list[dict[str, Any]], name: str) -> dict[str, Any]:
    want = " ".join(re.sub(r"[_\-]+", " ", str(name or "")).lower().split())
    simple = [(row, " ".join(re.sub(r"[_\-]+", " ", row["name"]).lower().split())) for row in known]
    hits = [r for r, n in simple if want and (want == n or name == r["id"])] or [r for r, n in simple if want and want in n]
    if len(hits) != 1:
        have = ", ".join(row["name"] for row in known) or "none yet"
        raise ValueError(f"I don't know which LoRA you mean. Linked: {have}.")
    return hits[0]


def change(name: str, *, on: Optional[bool] = None, strength: Any = None, trigger: Optional[str] = None) -> dict[str, Any]:
    with _LOCK:
        known = _read()
        row = _named(known, name)
        if trigger is not None:
            trigger = " ".join(str(trigger).split())[:200]
            _check_words(row["name"], trigger)
            row["trigger"] = trigger
        if strength is not None:
            row["strength"] = _strength(strength)
        if on is not None:
            if on and not row["on"] and sum(1 for r in known if r["on"]) >= MOST_ON:
                raise ValueError(f"At most {MOST_ON} LoRAs work together. Turn another one off first.")
            row["on"] = bool(on)
        _write(known)
        return dict(row)


def remove(name: str) -> dict[str, Any]:
    """Forget the link. The file stays where it is."""
    with _LOCK:
        known = _read()
        row = _named(known, name)
        _write([r for r in known if r is not row])
        return dict(row)


def choose(model: str, names: Optional[list[str]] = None) -> list[str]:
    """The ids for one picture: the named ones, or every one that is on. ``[]`` for a picture without any."""
    known = _read()
    if model != MODEL:
        if names:
            raise ValueError("LoRAs work with Z-Image-Turbo only for now. Choose it in Creations settings first.")
        return []
    if names is None:
        return [row["id"] for row in known if row["on"]]
    picked = list(dict.fromkeys(_named(known, name)["id"] for name in names))
    if len(picked) > MOST_ON:
        raise ValueError(f"At most {MOST_ON} LoRAs work together.")
    return picked


def _rows_for(ids: list[str]) -> list[dict[str, Any]]:
    known = {row["id"]: row for row in _read()}
    if gone := [key for key in ids if key not in known]:
        raise ValueError(f"The LoRA {gone[0]} isn't linked any more.")
    return [known[key] for key in ids]


def with_triggers(prompt: str, ids: list[str]) -> str:
    """The request plus the trigger words it doesn't have yet."""
    words = [row["trigger"] for row in _rows_for(ids) if row["trigger"] and row["trigger"].lower() not in prompt.lower()]
    return ", ".join([prompt, *words])


def prepare_size(ids: list[str]) -> int:
    """Megabytes of memory the LoRAs of one picture may take on top."""
    return sum(int(row["size_bytes"]) for row in _rows_for(ids)) // 1_000_000


def prepare(ids: list[str], folder: Path) -> str:
    """Put links to the files where the engine looks, and return the words that tell it to use them."""
    tags = ""
    if ids:
        folder.mkdir(parents=True)
    for row in _rows_for(ids):
        file = Path(row["path"])
        inspect(file)   # again: it may have been replaced since it was linked
        (folder / f"{row['id']}.safetensors").symlink_to(file)
        tags += f" <lora:{row['id']}:{row['strength']}>"
    return tags


def not_applied(ids: list[str], log: str) -> str:
    """The name of a LoRA the engine didn't use, or "". A picture without it would look as if it worked."""
    for row in _rows_for(ids):
        used = re.findall(rf"\((\d+) / \d+\) LoRA tensors have been applied, lora_file_path = {re.escape(str(Path(row['path']).resolve()))} ", log)   # it names the file, not our link
        if not any(int(count) for count in used):
            return row["name"]
    return ""


def tool(args: dict[str, Any]) -> str:
    """What ``picture_loras`` does for the agent. Returns words for the model."""
    action = str(args.get("action") or "list")
    name = str(args.get("name") or "")
    if action == "add":
        row = add(str(args.get("path") or ""), name=name, trigger=str(args.get("trigger") or ""), strength=args.get("strength") or 1.0)
        return json.dumps({"linked": _short(row), "next": "Tell the person it is linked, and "
            + ("that new pictures use it from now on." if row["on"] else f"that it is off, because {MOST_ON} others are on.")
            + ("" if row["trigger"] else " The file names no trigger words; ask whether its page lists any.")})
    if action == "change":
        return json.dumps({"changed": _short(change(name, on=args.get("on"), strength=args.get("strength"), trigger=args.get("trigger")))})
    if action == "remove":
        return json.dumps({"forgotten": remove(name)["name"], "note": "The file itself is still there."})
    if action != "list":
        raise ValueError("Use list, add, change or remove.")
    return json.dumps({"linked": [_short(row) for row in rows()],
                       "in_downloads_not_linked": [Path(row["path"]).name for row in find()[:10]]})


def _short(row: dict[str, Any]) -> dict[str, Any]:
    return {key: row[key] for key in ("name", "on", "strength", "trigger", "missing") if key in row}
