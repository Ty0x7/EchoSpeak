"""Reject accidental capture filenames in staged backend package contents."""
from pathlib import Path
import os
import sys


def report_error(error: OSError) -> None:
    raise error


def main(stage: Path) -> int:
    if stage.is_symlink() or not stage.is_dir():
        print(f"Expected a staged backend directory: {stage}", file=sys.stderr)
        return 1
    try:
        for folder, dirs, files in os.walk(stage, onerror=report_error):
            for name in files + dirs:
                path = Path(folder, name)
                if name.casefold() in {"asyncio", "re"} and (name in files or path.is_symlink()):
                    print(f"Unexpected backend packaging input: {path}", file=sys.stderr)
                    return 1
    except OSError as error:
        print(f"Could not inspect the staged backend: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1])))
