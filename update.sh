#!/usr/bin/env bash
# Update (or roll back) an installed AI Development Framework to the latest stable release.
#
#   update.sh [--version <tag|commit>] [--target <project-dir>] [--dry-run]
#
# Stops without changes on locally modified managed files, project-owned
# conflicts or unfinished execution packages. For rollback, select the previous
# pin from the current framework checkout and restore its matching project.yaml.
set -euo pipefail
AIDF_INSTALL_MODE=update exec "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/install.sh" "$@"
