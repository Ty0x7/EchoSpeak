"""Reject accidental capture filenames in staged backend package contents."""
from pathlib import Path
import sys


def main(stage: Path) -> int:
    for name in ("asyncio", "re"):
        for path in stage.rglob(name):
            if path.is_file() or path.is_symlink():
                print(f"Unexpected backend packaging input: {path}", file=sys.stderr)
                return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(*(Path(arg) for arg in sys.argv[1:])))
