#!/bin/bash
# Evidence copy B: sync, then prove both copies match (sweep item S-INF-18).
#   tools/lab/evidence-sync.sh [campaign folder]   (default: $CAMPAIGN, else campaign c1)
# Environment: EVIDENCE_B (copy B folder; default /mnt/storage/echo-evidence/<name of A>),
#   EVIDENCE_B_MOUNT (mount that must hold B; default /mnt/storage), EVIDENCE_SKIP_MOUNT_CHECK=1 (tests only),
#   EVIDENCE_VERIFY_ONLY=1 (compare only: no rsync, so a difference in B is reported rather than repaired).
# - Copies A -> B with rsync --checksum and NEVER --delete: nothing in either copy is removed or replaced by this
#   script except files in B whose content differs from A (B is a copy of A; A is the working copy).
# - Then compares the two trees file by file (path list + sha256) and writes EVIDENCE-CHECK.txt in A:
#   the time, file counts, and every file missing from B, extra in B, or different. Exit 0 only if they match.
# - Light job: about 1.6 GB of reads; no network, no model, no GPU.
set -u
export LC_ALL=C   # one byte order for find, sort, comm and grep
A=${1:-${CAMPAIGN:-/home/dev/Work/echo-labs/evidence/campaign-2026-12-c1}}
A=${A%/}
MNT=${EVIDENCE_B_MOUNT:-/mnt/storage}
B=${EVIDENCE_B:-$MNT/echo-evidence/$(basename "$A")}
B=${B%/}
[ -d "$A" ] || { echo "no evidence folder $A"; exit 2; }
MOUNT_NOTE="mount check: $MNT is mounted"
if [ "${EVIDENCE_SKIP_MOUNT_CHECK:-0}" != 1 ]; then
  mountpoint -q "$MNT" || { echo "$MNT is not mounted: copy B unavailable"; exit 2; }
else
  MOUNT_NOTE="mount check SKIPPED (EVIDENCE_SKIP_MOUNT_CHECK=1): B may not be on a second disk"
fi
mkdir -p "$B"
# A second copy that is the first one (same folder, a link to it, or inside it) proves nothing: refuse.
RA=$(realpath "$A"); RB=$(realpath "$B")
case "$RB/" in "$RA/"*) echo "copy B is the same folder as A, or inside it ($RB): refusing"; exit 2;; esac
OUT="$A/EVIDENCE-CHECK.txt"
TMP=$(mktemp -d)
trap 'rm -f "$TMP/a" "$TMP/b" "$TMP/a.paths" "$TMP/b.paths"; rmdir "$TMP"' EXIT
if [ "${EVIDENCE_VERIFY_ONLY:-0}" != 1 ]; then
  rsync -a --checksum "$A/" "$B/" || { echo "rsync failed"; exit 3; }
fi
# Hash both sides, excluding the check file itself (written after the compare).
( cd "$A" && find . -type f ! -path ./EVIDENCE-CHECK.txt -print0 | sort -z | xargs -0 sha256sum ) > "$TMP/a"
( cd "$B" && find . -type f ! -path ./EVIDENCE-CHECK.txt -print0 | sort -z | xargs -0 sha256sum ) > "$TMP/b"
cut -c67- "$TMP/a" > "$TMP/a.paths"; cut -c67- "$TMP/b" > "$TMP/b.paths"
missing=$(comm -23 "$TMP/a.paths" "$TMP/b.paths")
extra=$(comm -13 "$TMP/a.paths" "$TMP/b.paths")
# A line of A that is not identical in B, whose path does exist in B, is a file whose content differs.
differ=$(grep -Fvx -f "$TMP/b" "$TMP/a" | cut -c67- | grep -Fx -f "$TMP/b.paths")
na=$(wc -l < "$TMP/a.paths"); nb=$(wc -l < "$TMP/b.paths")
nm=$(printf '%s' "$missing" | grep -c . ); ne=$(printf '%s' "$extra" | grep -c . ); nd=$(printf '%s' "$differ" | grep -c . )
{
  echo "EVIDENCE CHECK $(date '+%Y-%m-%d %H:%M:%S')"
  echo "A (working copy): $A  files: $na"
  echo "B (second disk):  $B  files: $nb"
  echo "missing from B: $nm   extra in B (kept, never deleted): $ne   content differs: $nd"
  if [ "$nm" -eq 0 ] && [ "$nd" -eq 0 ]; then echo "RESULT: every file in A exists in B with the same sha256."; else echo "RESULT: MISMATCH (listed below)"; fi
  echo "$MOUNT_NOTE"
  [ "$nm" -gt 0 ] && { echo; echo "Missing from B:"; printf '%s\n' "$missing"; }
  [ "$nd" -gt 0 ] && { echo; echo "Different content:"; printf '%s\n' "$differ"; }
  [ "$ne" -gt 0 ] && { echo; echo "Only in B (older copies or files removed from A with a receipt):"; printf '%s\n' "$extra" | head -200; }
} > "$OUT"
cp "$OUT" "$B/EVIDENCE-CHECK.txt"
head -6 "$OUT"
[ "$nm" -eq 0 ] && [ "$nd" -eq 0 ]
