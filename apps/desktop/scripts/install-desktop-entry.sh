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
if [ "${ECHOSPEAK_TESTING:-}" = 1 ] && { [ "$CUSTOM_APPS" = 0 ] || [ "$ICONS" = "$DATA/icons/hicolor" ]; }; then
  echo "refusing to write the real menu entry or icons while ECHOSPEAK_TESTING is set; pass --applications-dir and --icons-dir" >&2
  exit 3
fi
[ -n "$APPIMAGE" ] || { echo "--appimage is required" >&2; exit 2; }
if [ -z "$VERSION" ]; then
  VERSION="$(sed -n 's/^ *"version": *"\([^"]*\)".*/\1/p' "$DESKTOP/src-tauri/tauri.conf.json" | head -n1)"
fi
[ -n "$VERSION" ] || { echo "could not work out the version; pass --version" >&2; exit 2; }
# Keep the path as given (made absolute, not resolved): if EchoSpeak.AppImage later becomes a symlink to a
# versioned file, the entry keeps pointing at the name that install updates.
case "$APPIMAGE" in /*) ;; *) APPIMAGE="$PWD/$APPIMAGE" ;; esac
if [[ "$APPIMAGE$VERSION" =~ [[:cntrl:]] ]]; then
  echo "the AppImage path and the version must not contain control characters (such as a line break)" >&2
  exit 2
fi
shopt -u patsub_replacement 2>/dev/null || true   # bash 5.2: "&" in a replacement must stay literal

# Exec value per the Desktop Entry spec: quote an argument that has reserved characters; inside quotes escape
# " ` $ and \ with a backslash; then, because the file is a string, double every backslash; then % becomes %%.
exec_value() {
  local p="$1"
  if [[ "$p" =~ [[:space:]\"\'\\\<\>\~\|\&\;\$\*\?\#\(\)\`] ]]; then
    p="${p//\\/\\\\}"; p="${p//\"/\\\"}"; p="${p//\`/\\\`}"; p="${p//\$/\\\$}"
    p="\"$p\""
    p="${p//\\/\\\\}"
  fi
  printf '%s' "${p//%/%%}"
}
EXEC="$(exec_value "$APPIMAGE")"

mkdir -p "$APPS"
tmp="$(mktemp "$APPS/.echospeak.desktop.XXXXXX")"
template="$(cat "$DESKTOP/linux/echospeak.desktop.in")"
template="${template//@EXEC@/$EXEC}"
printf '%s\n' "${template//@VERSION@/$VERSION}" > "$tmp"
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
