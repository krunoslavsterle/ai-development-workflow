#!/usr/bin/env bash
# Install the AI Development Framework into a project using the latest stable release.
#
#   install.sh [--version <tag|commit>] [--target <project-dir>] [--dry-run]
#              [--documentation-mcp <server> | --no-bootstrap]
#
# With no stable release tag, install the default branch of origin.
# A checkout without origin uses local tags and HEAD.
set -euo pipefail

MODE="${AIDF_INSTALL_MODE:-install}"
FRAMEWORK_DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
TARGET="$PWD"
REF=""
EXTRA=()

usage() {
  sed -n '2,8{/^#/p;}' "$FRAMEWORK_DIR/$( [ "$MODE" = update ] && echo update.sh || echo install.sh )" | sed 's/^# \{0,1\}//'
}

while [ $# -gt 0 ]; do
  case "$1" in
    --version)
      [ -n "${2:-}" ] || { echo "error: --version requires a tag or commit" >&2; exit 2; }
      REF="$2"; shift 2 ;;
    --target) TARGET="${2:-}"; shift 2 ;;
    --documentation-mcp)
      [ -n "${2:-}" ] || { echo "error: --documentation-mcp requires a server name" >&2; exit 2; }
      EXTRA+=(--documentation-mcp "$2"); shift 2 ;;
    --dry-run) EXTRA+=(--dry-run); shift ;;
    --no-bootstrap) EXTRA+=(--no-bootstrap); shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "error: unknown argument: $1" >&2; usage >&2; exit 2 ;;
  esac
done

command -v git >/dev/null || { echo "error: git is required" >&2; exit 1; }
command -v python3 >/dev/null || { echo "error: python3 (3.11+) is required" >&2; exit 1; }
python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' || { echo "error: Python 3.11+ is required" >&2; exit 1; }
[ -d "$TARGET" ] || { echo "error: target directory does not exist: $TARGET" >&2; exit 1; }
TARGET="$(cd "$TARGET" && pwd -P)"
if [ "$TARGET" = "$(cd "$FRAMEWORK_DIR" && pwd -P)" ]; then
  echo "error: target is the framework repository itself" >&2; exit 1
fi

STAGING="$(mktemp -d "${TMPDIR:-/tmp}/aidf-install.XXXXXX")"
trap 'rm -rf "$STAGING"' EXIT
SOURCE_REPO="$FRAMEWORK_DIR"
if [ -z "$REF" ]; then
  if git -C "$FRAMEWORK_DIR" remote get-url origin >/dev/null 2>&1; then
    tags="$(git -C "$FRAMEWORK_DIR" ls-remote --refs --tags origin)"
    REF="$(awk '{print $2}' <<< "$tags" | sed -nE 's|^refs/tags/(v[0-9]+\.[0-9]+\.[0-9]+)$|\1|p' | LC_ALL=C sort -Vr | sed -n '1p')"
    remote_ref="${REF:+refs/tags/$REF}"
    REF="${REF:-origin/HEAD}"
    # Keep the source checkout and its refs untouched, including for dry runs.
    SOURCE_REPO="$STAGING/repository.git"
    git init --bare --quiet "$SOURCE_REPO"
    origin_url="$(git -C "$FRAMEWORK_DIR" remote get-url origin)"
    (cd "$FRAMEWORK_DIR" && git --git-dir="$SOURCE_REPO" fetch --quiet --depth=1 --no-tags "$origin_url" "${remote_ref:-HEAD}")
    revision_ref=FETCH_HEAD
  else
    REF="$(git -C "$FRAMEWORK_DIR" tag --list | sed -nE '/^v[0-9]+\.[0-9]+\.[0-9]+$/p' | LC_ALL=C sort -Vr | sed -n '1p')"
    REF="${REF:-HEAD}"
    revision_ref="$REF"
  fi
else
  revision_ref="$REF"
fi
REVISION="$(git -C "$SOURCE_REPO" rev-parse --verify --quiet "${revision_ref}^{commit}" || true)"
[ -n "$REVISION" ] || { echo "error: unknown Git revision: $REF" >&2; exit 1; }
mkdir "$STAGING/source"
git -C "$SOURCE_REPO" archive --format=tar "$REVISION" | tar -x -C "$STAGING/source"
if [ ! -f "$STAGING/source/installer/install.py" ]; then
  echo "error: revision $REF does not contain a framework installer" >&2; exit 1
fi
if [[ "$REF" =~ ^v[0-9] ]] && [ "v$(cat "$STAGING/source/VERSION")" != "$REF" ]; then
  echo "warning: tag $REF does not match VERSION $(cat "$STAGING/source/VERSION") in that revision" >&2
fi

INSTALLER="$STAGING/source/installer/install.py"
# Use the current checkout's installer for legacy payloads so rollback can read
# newer managed paths and still applies the current unfinished-package guard.
canonical_agents=("$STAGING/source/agents/"*.yaml)
if [ "$MODE" = update ] && [ ! -e "${canonical_agents[0]}" ] && [ ! -L "${canonical_agents[0]}" ]; then
  INSTALLER="$STAGING/rollback-installer.py"
  git -C "$FRAMEWORK_DIR" show HEAD:installer/install.py > "$INSTALLER"
fi
python3 "$INSTALLER" --source "$STAGING/source" --target "$TARGET" --mode "$MODE" \
  --revision "$REVISION" --ref "$REF" ${EXTRA[@]+"${EXTRA[@]}"}
