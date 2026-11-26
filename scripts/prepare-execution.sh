#!/usr/bin/env bash
# Validate a planned execution package and create (or --refresh) its execution state.
# Usage: prepare-execution.sh <execution-id> [--refresh]
set -euo pipefail
exec python3 "$(dirname "$(readlink -f "$0")")/aidf" prepare "$@"
