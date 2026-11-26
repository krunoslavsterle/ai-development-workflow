#!/usr/bin/env bash
# Install the AI Development Framework into a project from a Git tag or commit.
#
#   install.sh --version <tag|commit> [--target <project-dir>] [--dry-run] [--no-bootstrap]
#
# The installed content always comes from the given Git revision of this
# repository (git archive), never from the uncommitted working tree.
set -euo pipefail

MODE="${AIDF_INSTALL_MODE:-install}"
FRAMEWORK_DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
TARGET="$PWD"
REF=""
EXTRA=()

usage() {
  sed -n '2,8p' "$FRAMEWORK_DIR/$( [ "$MODE" = update ] && echo update.sh || echo install.sh )" | sed 's/^# \{0,1\}//'
}

while [ $# -gt 0 ]; do
  case "$1" in
    --version) REF="${2:-}"; shift 2 ;;
    --target) TARGET="${2:-}"; shift 2 ;;
    --dry-run) EXTRA+=(--dry-run); shift ;;
    --no-bootstrap) EXTRA+=(--no-bootstrap); shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "error: unknown argument: $1" >&2; usage >&2; exit 2 ;;
  esac
done

[ -n "$REF" ] || { echo "error: --version <tag|commit> is required" >&2; exit 2; }
command -v git >/dev/null || { echo "error: git is required" >&2; exit 1; }
command -v python3 >/dev/null || { echo "error: python3 (3.11+) is required" >&2; exit 1; }
python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' || { echo "error: Python 3.11+ is required" >&2; exit 1; }
[ -d "$TARGET" ] || { echo "error: target directory does not exist: $TARGET" >&2; exit 1; }
TARGET="$(cd "$TARGET" && pwd -P)"
if [ "$TARGET" = "$(cd "$FRAMEWORK_DIR" && pwd -P)" ]; then
  echo "error: target is the framework repository itself" >&2; exit 1
fi

REVISION="$(git -C "$FRAMEWORK_DIR" rev-parse --verify --quiet "${REF}^{commit}" || true)"
[ -n "$REVISION" ] || { echo "error: unknown Git revision: $REF (fetch tags or use a commit SHA)" >&2; exit 1; }

STAGING="$(mktemp -d "${TMPDIR:-/tmp}/aidf-install.XXXXXX")"
trap 'rm -rf "$STAGING"' EXIT
git -C "$FRAMEWORK_DIR" archive --format=tar "$REVISION" | tar -x -C "$STAGING"
if [ ! -f "$STAGING/installer/install.py" ]; then
  echo "error: revision $REF does not contain a framework installer" >&2; exit 1
fi
if [[ "$REF" =~ ^v[0-9] ]] && [ "v$(cat "$STAGING/VERSION")" != "$REF" ]; then
  echo "warning: tag $REF does not match VERSION $(cat "$STAGING/VERSION") in that revision" >&2
fi

python3 "$STAGING/installer/install.py" --source "$STAGING" --target "$TARGET" --mode "$MODE" \
  --revision "$REVISION" --ref "$REF" ${EXTRA[@]+"${EXTRA[@]}"}
