"""Context windows for models served from an EchoSpeak preset (campaign c1, A2.0b; owner card C1-04).

Qwen4 and Bonsai run in llama-server router mode from a preset file that EchoSpeak's install renders
(``scripts/local_runtimes/*-preset.ini.in`` → ``~/.config/echospeak/<name>-preset.ini``), as the user services
``echospeak-qwen4.service`` and ``echospeak-bonsai.service``. The served window is that file's ``ctx-size``; a request
can't change it, and the saved ``local.context_length`` can only lower it (``settings.context_tokens``). Before this,
``/context`` answered "This provider sets its own window" for them.

Choosing a window here:
1. offers only the sizes measured to fit on the reference workstation (``FITS``);
2. backs up the preset (``<file>.bak-<time>``) and rewrites ``ctx-size`` (and ``fit-ctx`` where present) in the
   model's own section only;
3. restarts the model's user service, so the next message loads the model at the new size. It does not load the
   model itself: that would spend GPU time and memory nobody asked for. ``/context`` then shows what is served;
4. if the restart fails, puts the backup back and restarts again.
"""
from __future__ import annotations

import re
import shutil
import time
from pathlib import Path
from typing import Any, Callable, Optional

from agent import host_exec

PRESETS: dict[str, dict[str, str]] = {
    "Qwen4-35B-A3B": {"file": "~/.config/echospeak/qwen4-preset.ini", "unit": "echospeak-qwen4.service"},
    "Ternary-Bonsai-2.5-27B": {"file": "~/.config/echospeak/bonsai-preset.ini", "unit": "echospeak-bonsai.service"},
}
# Sizes measured to fit on the reference workstation (RTX 3060 Ti 8 GB, 16 GB RAM). 64K joins a model's list only
# after its lab measurement passes (campaign c1, DECISIONS row 55: loads, a ~56K-token prompt completes, peak GPU
# <= 7,900 MiB, speed >= 0.75x of 32K).
FITS: dict[str, tuple[int, ...]] = {
    "Qwen4-35B-A3B": (16384, 32768),
    "Ternary-Bonsai-2.5-27B": (16384, 32768),
}
_SIZE_KEYS = ("ctx-size", "fit-ctx")


def preset_file(model: str) -> Optional[Path]:
    """The rendered preset that serves `model`, if this machine has one with the model's section."""
    entry = PRESETS.get(str(model or ""))
    if not entry:
        return None
    path = Path(entry["file"]).expanduser()
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None
    return path if _section(text, model) is not None else None


def _section(text: str, model: str) -> Optional[tuple[int, int]]:
    """(start, end) character offsets of `[model]`'s body in a preset file."""
    head = re.search(rf"(?m)^\[{re.escape(model)}\][ \t]*$", text)
    if not head:
        return None
    nxt = re.search(r"(?m)^\[[^\]]+\][ \t]*$", text[head.end():])
    return head.end(), head.end() + nxt.start() if nxt else len(text)


def window(text: str, model: str) -> int:
    """The ctx-size in `[model]`, 0 if none."""
    span = _section(text, model)
    if span is None:
        return 0
    found = re.search(r"(?m)^ctx-size[ \t]*=[ \t]*(\d+)[ \t]*$", text[span[0]:span[1]])
    return int(found.group(1)) if found else 0


def render(text: str, model: str, tokens: int) -> str:
    """`text` with ctx-size (and fit-ctx, if set) of `[model]` set to `tokens`; everything else unchanged."""
    span = _section(text, model)
    if span is None:
        raise LookupError(f"no [{model}] section in the preset")
    body = text[span[0]:span[1]]
    if not re.search(r"(?m)^ctx-size[ \t]*=", body):
        raise LookupError(f"[{model}] has no ctx-size line")
    for key in _SIZE_KEYS:
        body = re.sub(rf"(?m)^({re.escape(key)}[ \t]*=[ \t]*)\d+(?=[ \t]*$)", rf"\g<1>{int(tokens)}", body)
    return text[:span[0]] + body + text[span[1]:]


def choices(model: str) -> list[dict[str, Any]]:
    from agent.context_windows import CHOICES

    fits = FITS.get(str(model or ""), ())
    return [{"tokens": t, "label": label, "note": note, "default": t == 32768}
            for t, label, note in CHOICES if t in fits]


def apply(model: str, tokens: int, *, run: Callable[..., Any] = host_exec.run,
          now: Callable[[], float] = time.time) -> dict[str, Any]:
    """Set `model`'s preset window to `tokens` and restart its service. Raises ValueError for a size that isn't
    offered and LookupError when this machine has no preset for the model."""
    tokens = int(tokens)
    if tokens not in FITS.get(str(model or ""), ()):
        raise ValueError(f"{tokens // 1024}K is not offered for {model}: only sizes measured to fit are")
    path = preset_file(model)
    if path is None:
        raise LookupError(f"no EchoSpeak preset for {model} on this machine")
    unit = PRESETS[model]["unit"]
    text = path.read_text(encoding="utf-8")
    before = window(text, model)
    if before == tokens:
        return {"changed": False, "window": tokens, "file": str(path), "unit": unit}
    backup = path.with_name(f"{path.name}.bak-{time.strftime('%Y%m%d-%H%M%S', time.localtime(now()))}")
    shutil.copy2(path, backup)
    staged = path.with_name(path.name + ".new")
    staged.write_text(render(text, model, tokens), encoding="utf-8")
    staged.replace(path)
    restarted = run(["systemctl", "--user", "restart", unit], capture_output=True, text=True, timeout=60)
    if getattr(restarted, "returncode", 1) != 0:
        shutil.copy2(backup, path)
        run(["systemctl", "--user", "restart", unit], capture_output=True, text=True, timeout=60)
        raise RuntimeError(f"{unit} did not restart at {tokens // 1024}K "
                           f"({(getattr(restarted, 'stderr', '') or '').strip()[:200]}); the previous preset is back")
    return {"changed": True, "window": tokens, "previous": before, "file": str(path), "backup": str(backup),
            "unit": unit}
