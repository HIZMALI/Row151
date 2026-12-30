#!/usr/bin/env bash
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
command -v sprite-env >/dev/null || exit 1
export ROW151_SOURCE=box ROW151_SPRITE=1
unset ROW151_PROOFS_FOLDER
if [[ "${1:-}" == "--read-only" ]]; then
    export ROW151_BOX_READ_ONLY=1
    exec .venv/bin/python -m scripts.start_reader
fi
test -n "$ROW151_BOX_FILE"
exec .venv/bin/python -m row151
