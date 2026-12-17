#!/usr/bin/env bash
# Report the glibc version an EchoSpeak AppImage needs, and fail if it is above a floor.
#
#   scripts/check-glibc-floor.sh PATH/TO/EchoSpeak.AppImage [FLOOR]    # FLOOR defaults to 2.35
#   scripts/check-glibc-floor.sh --dir EXTRACTED_SQUASHFS_ROOT [FLOOR]
#
# The AppImage is extracted into a fresh temporary directory (--appimage-extract runs nothing of the app) and
# removed afterwards; the AppImage itself is only read. Every ELF file in it (the Tauri shell, the PyInstaller
# backend and every .so inside it) is scanned with `objdump -T` for versioned GLIBC_x.y symbols. The highest
# one is the version of glibc the AppImage needs on the machine that runs it.
#
# 2.35 is Ubuntu 22.04's glibc, the oldest base the CI build uses. It covers Ubuntu 22.04+, Debian 12+, Fedora 36+
# and RHEL 9.  Exit status: 0 = at or below the floor, 1 = above it, 2 = bad usage or no ELF files found.
set -euo pipefail

usage() { sed -n '2,12p' "$0"; exit 2; }
[[ $# -ge 1 ]] || usage

SCRATCH=""
cleanup() { if [[ -n "$SCRATCH" ]]; then rm -rf -- "$SCRATCH"; fi; }
trap cleanup EXIT

if [[ "$1" == "--dir" ]]; then
  ROOT="${2:?--dir needs a directory}"; FLOOR="${3:-2.35}"
else
  [[ "$1" == -h || "$1" == --help ]] && usage
  APPIMAGE="$(readlink -f -- "$1")"; FLOOR="${2:-2.35}"
  [[ -f "$APPIMAGE" ]] || { echo "check-glibc-floor: no such file: $1" >&2; exit 2; }
  SCRATCH="$(mktemp -d)"
  (cd "$SCRATCH" && "$APPIMAGE" --appimage-extract >/dev/null)
  ROOT="$SCRATCH/squashfs-root"
fi
[[ -d "$ROOT" ]] || { echo "check-glibc-floor: not a directory: $ROOT" >&2; exit 2; }
command -v objdump >/dev/null || { echo "check-glibc-floor: objdump (binutils) is required" >&2; exit 2; }

# One line per ELF file: "<highest GLIBC version>\t<path relative to ROOT>" (version 0 when it needs none).
REPORT="$(mktemp)"
trap 'rm -f -- "$REPORT"; cleanup' EXIT
count=0
while IFS= read -r -d '' f; do
  [[ "$(head -c4 -- "$f" 2>/dev/null | od -An -tx1 | tr -d ' \n')" == "7f454c46" ]] || continue
  count=$((count + 1))
  top="$(objdump -T -- "$f" 2>/dev/null | grep -o 'GLIBC_[0-9][0-9.]*' | sed 's/^GLIBC_//' | sort -uV | tail -n1 || true)"
  printf '%s\t%s\n' "${top:-0}" "${f#"$ROOT"/}" >> "$REPORT"
done < <(find "$ROOT" -type f -print0)
[[ $count -gt 0 ]] || { echo "check-glibc-floor: no ELF files found under $ROOT" >&2; exit 2; }

HIGHEST="$(cut -f1 "$REPORT" | sort -uV | tail -n1)"
echo "ELF files scanned: $count"
echo "Highest GLIBC version needed: $HIGHEST (floor: $FLOOR)"
echo "Files needing $HIGHEST:"
awk -F'\t' -v v="$HIGHEST" '$1 == v { print "  " $2 }' "$REPORT" | sort | head -n 40
while IFS=$'\t' read -r v path; do
  if [[ "$(printf '%s\n%s\n' "$FLOOR" "$v" | sort -V | tail -n1)" != "$FLOOR" ]]; then
    echo "  above floor: GLIBC_$v  $path"
  fi
done < <(sort -V "$REPORT") | tail -n 40
if [[ "$(printf '%s\n%s\n' "$FLOOR" "$HIGHEST" | sort -V | tail -n1)" != "$FLOOR" ]]; then
  echo "FAIL: the AppImage needs GLIBC_$HIGHEST, above the GLIBC_$FLOOR floor." >&2
  exit 1
fi
echo "OK: the AppImage needs at most GLIBC_$HIGHEST."
