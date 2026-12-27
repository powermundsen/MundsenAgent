#!/usr/bin/env bash
# Update an installation from this source folder. The new version performs the
# upgrade itself, so a mistake in the old upgrade code cannot block it.

set -euo pipefail

source_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
root="${1:-}"
if [ "$#" -lt 1 ] || [ ! -f "$root/.mundsen-agent-root" ] || [ ! -L "$root/current" ]; then
    printf '%s\n' "Usage: installer/update.sh INSTALLATION-DIRECTORY [--yes]" >&2
    exit 1
fi
shift
root="$(cd "$root" && pwd -P)"

temporary_dir="$(mktemp -d "$root/cache/update.XXXXXX")"
cleanup() {
    rm -rf "$temporary_dir"
}
trap cleanup EXIT INT TERM

bash "$source_root/installer/build-release.sh" "" "$temporary_dir" >/dev/null
version="$(sed -n 's/^  "version": "\(.*\)",$/\1/p' "$temporary_dir/release-manifest.json")"
if [ "$(readlink "$root/current")" = "$root/releases/$version" ]; then
    printf 'Version %s is already active. Nothing to update.\n' "$version"
    exit 0
fi
MUNDSEN_HOME="$root" PYTHONPATH="$source_root/src" PYTHONDONTWRITEBYTECODE=1 \
    "$root/tools/bin/python3" -m mundsen_agent \
    upgrade "$temporary_dir/release-manifest.json" "$@"
