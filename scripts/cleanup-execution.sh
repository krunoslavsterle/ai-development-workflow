#!/usr/bin/env bash
# Remove a closed-out completed package; unfinished packages are preserved.
# Usage: cleanup-execution.sh <execution-id> [--abandon --confirm <execution-id>]
set -euo pipefail
exec python3 "$(dirname "$(readlink -f "$0")")/aidf" cleanup "$@"
