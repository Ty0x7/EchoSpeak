#!/usr/bin/env bash
# Write (or refresh) the menu entry and icons for an EchoSpeak AppImage, for the current user.
# Run it on every install: it overwrites the entry, so the version in its Comment, the Exec path and the
# StartupWMClass are always the current ones. Writes only under the XDG data folder (or the folders given).
#
#   install-desktop-entry.sh --appimage ~/Applications/EchoSpeak.AppImage [--version 11.18.15]
#                            [--applications-dir DIR] [--icons-dir DIR]
set -euo pipefail

HERE="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
DESKTOP="$HERE/.."
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
APPIMAGE="" VERSION="" APPS="$DATA/applications" ICONS="$DATA/icons/hicolor"
CUSTOM_APPS=0
while [ $# -gt 0 ]; do
  case "$1" in
    --appimage) APPIMAGE="${2:?}"; shift 2 ;;
    --version) VERSION="${2:?}"; shift 2 ;;
    --applications-dir) APPS="${2:?}"; CUSTOM_APPS=1; shift 2 ;;
    --icons-dir) ICONS="${2:?}"; shift 2 ;;
    -h|--help) sed -n '2,9p' "$0"; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done
[ -n "$APPIMAGE" ] || { echo "--appimage is required" >&2; exit 2; }
if [ -z "$VERSION" ]; then
  VERSION="$(sed -n 's/^ *"version": *"\([^"]*\)".*/\1/p' "$DESKTOP/src-tauri/tauri.conf.json" | head -n1)"
fi
[ -n "$VERSION" ] || { echo "could not work out the version; pass --version" >&2; exit 2; }
APPIMAGE="$(readlink -f "$APPIMAGE")"
EXEC="$APPIMAGE"
case "$EXEC" in *[[:space:]]*) EXEC="\"$EXEC\"" ;; esac

mkdir -p "$APPS"
tmp="$(mktemp "$APPS/.echospeak.desktop.XXXXXX")"
sed -e "s|@EXEC@|$EXEC|" -e "s|@VERSION@|$VERSION|" "$DESKTOP/linux/echospeak.desktop.in" > "$tmp"
chmod 644 "$tmp"
mv -f "$tmp" "$APPS/echospeak.desktop"

for size in 32 64 128 256 512; do
  for src in "$DESKTOP/src-tauri/icons/linux/${size}x${size}.png" "$DESKTOP/src-tauri/icons/${size}x${size}.png"; do
    if [ -f "$src" ]; then
      mkdir -p "$ICONS/${size}x${size}/apps"
      install -m 644 "$src" "$ICONS/${size}x${size}/apps/echospeak.png"
      break
    fi
  done
done

if [ "$CUSTOM_APPS" = 0 ] && command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "$APPS" 2>/dev/null || true
fi
echo "menu entry refreshed: $APPS/echospeak.desktop (EchoSpeak $VERSION, StartupWMClass=echospeak-desktop)"
