#!/usr/bin/env bash
# Inside a dedicated, private Sprites 2 machine, after copying the runtime files.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
command -v sprite-env >/dev/null || { echo "Run inside a Sprite." >&2; exit 1; }
if (( $# > 1 )) || { (( $# == 1 )) && [[ "$1" != "--read-only" ]]; }; then exit 2; fi
python3 -c 'import sys, sqlite3; sys.exit(0 if sys.version_info >= (3,11) else "Python 3.11+ required")'
if [[ ! -x .venv/bin/python ]]; then python3 -m venv .venv; fi
.venv/bin/python -m pip install --disable-pip-version-check -r requirements.txt
.venv/bin/python -m pip check
.venv/bin/python -m scripts.verify_sprite "$@"
echo "Runtime verified. No service or access policy changed."
