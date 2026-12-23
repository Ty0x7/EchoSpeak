"""Put a finished temporary file in place of its target, riding out Windows sharing violations.

On Windows, os.replace fails with WinError 5/32 while any other handle has the target open
without delete sharing: a reader in another thread, the search indexer, an antivirus scan of a
file that was just written. Those holds last milliseconds, so a short bounded retry succeeds
where a single attempt loses work. StateStore._write_json does the same for the main state.
"""
from __future__ import annotations

import os
import random
import stat
import time

ATTEMPTS = 8
WINDOWS = os.name == "nt"


def create_beside(temp, target):
    """Open ``temp`` for writing bytes, as the next version of ``target``: with its permissions when it exists.

    An ordinary new file is readable by everyone, so editing a private (600) file opened it up and editing a script
    took its execute permission away. The temporary file starts private: the text is never readable by more people
    than the file it replaces.
    """
    try:
        mode = stat.S_IMODE(os.stat(target).st_mode)
    except FileNotFoundError:
        return open(temp, "xb")
    handle = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    try:
        os.chmod(temp, mode)
    except OSError:
        pass  # a drive without permissions (FAT, some network folders)
    return os.fdopen(handle, "wb")


def replace(source, target) -> None:
    """os.replace(source, target), retried briefly on a Windows sharing violation, then raised."""
    for attempt in range(ATTEMPTS):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if not WINDOWS or attempt == ATTEMPTS - 1:
                raise
            time.sleep(min(0.05 * 2 ** attempt, 0.8) + random.uniform(0.0, 0.05))
