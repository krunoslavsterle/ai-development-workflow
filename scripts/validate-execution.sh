#!/usr/bin/env bash
# Validate package structure, manifest references and execution state.
# Usage: validate-execution.sh <execution-id>
set -euo pipefail
exec python3 "$(dirname "$(readlink -f "$0")")/aidf" validate "$@"
