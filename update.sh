#!/usr/bin/env bash
# Update (or roll back) an installed AI Development Framework to the latest stable release.
#
#   update.sh [--version <tag|commit>] [--target <project-dir>] [--dry-run]
#
# Stops without changes on locally modified managed files, project-owned
# conflicts or unfinished execution packages. Rollback: update to the previous
# version, or restore the project's framework files from Git.
set -euo pipefail
AIDF_INSTALL_MODE=update exec "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/install.sh" "$@"
