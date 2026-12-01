#!/usr/bin/env bash
#
# CHECK ONE PLAYLIST - read-only. Nothing in Traktor is changed.
#
# For every track in one Traktor playlist it measures how far the kick walks
# away from the grid you have set right now, and tells you what (if anything)
# to change by hand:
#     GOOD           leave it alone
#     SET BPM x      type this BPM into Traktor
#     GRID SHIFTED   BPM is right, just nudge the grid onto the kick
#     DRIFTS         tempo really wanders - needs a quantized copy
#     NOT GRIDDED    no grid yet - BPM and first kick are given
#
# Usage (Traktor can stay open):
#   bash 3-check-playlist.sh "Telugu Dance"
#   bash 3-check-playlist.sh "Telugu Dance" "Deepali"   # if several share the name
#
# The full list is saved as beatgrid-playlist-<name>.xlsx in this folder.
#
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY="$SCRIPT_DIR/.venv/bin/python3"
[ -x "$PY" ] || { echo "Run ./setup.sh first." >&2; exit 1; }
command -v ffmpeg >/dev/null 2>&1 || { echo "Run ./setup.sh first (ffmpeg missing)." >&2; exit 1; }
[ "$#" -ge 1 ] || { echo 'Usage: bash 3-check-playlist.sh "<playlist name>" ["<part of folder name>"]' >&2; exit 1; }

if [ -z "${COLLECTION:-}" ]; then
  COLLECTION="$(ls -t "$HOME/Documents/Native Instruments/"Traktor*/collection.nml 2>/dev/null | head -1 || true)"
fi
[ -n "${COLLECTION:-}" ] || { echo "Couldn't find Traktor's collection.nml - set COLLECTION=/path/to/collection.nml" >&2; exit 1; }
echo "Using Traktor collection: $COLLECTION"

"$PY" "$SCRIPT_DIR/organize.py" playlist "$@" --collection "$COLLECTION" --out "$SCRIPT_DIR"
