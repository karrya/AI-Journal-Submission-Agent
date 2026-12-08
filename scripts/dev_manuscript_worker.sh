#!/usr/bin/env bash
set -euo pipefail
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR/backend"
export PYTHONPATH=.
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
exec "$ROOT_DIR/.venv/bin/python" -m app.workers.run_manuscript_worker
