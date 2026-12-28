#!/bin/bash
# Publish the built files as a GitHub Release and confirm that GitHub locked it.
#
# The repository setting for immutable releases needs administration access,
# which the Actions token cannot get. The published release carries the same
# answer and is readable, so it is checked there. A release that is not
# confirmed immutable is turned back into a draft and the job fails.
set -euo pipefail

if [ "$#" -ne 2 ]; then
  echo "Usage: publish-release.sh <tag> <dist-dir>" >&2
  exit 2
fi
tag="$1"
dist="$2"
: "${GITHUB_REPOSITORY:?GITHUB_REPOSITORY is required}"

set -- "$dist"/* --draft --verify-tag --generate-notes \
  --title "Mundsen Agent ${tag#v}"
case "$tag" in *-*) set -- "$@" --prerelease ;; esac
gh release create "$tag" "$@"
gh release edit "$tag" --draft=false

immutable=""
for _ in 1 2 3 4 5; do
  immutable="$(
    gh api "repos/${GITHUB_REPOSITORY}/releases/tags/${tag}" --jq '.immutable'
  )" || immutable=""
  if [ "$immutable" = "true" ]; then
    echo "Published ${tag}; GitHub confirms it is immutable."
    exit 0
  fi
  sleep "${RELEASE_CHECK_DELAY:-3}"
done

echo "${tag} is not confirmed immutable. Enable release immutability in the repository settings." >&2
if gh release edit "$tag" --draft=true; then
  echo "The release was turned back into a draft." >&2
else
  echo "The release could not be turned back into a draft. Check it by hand." >&2
fi
exit 1
