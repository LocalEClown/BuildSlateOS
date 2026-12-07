#!/usr/bin/env bash
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [[ -f "$HERE/couch-launcher/launcher.py" ]]; then
  exec python3 "$HERE/couch-launcher/launcher.py" --install "$@"
elif [[ -f "$HERE/launcher.py" ]]; then
  exec python3 "$HERE/launcher.py" --install "$@"
else
  echo "Error: Could not find couch-launcher/launcher.py next to install.sh" >&2
  exit 1
fi
