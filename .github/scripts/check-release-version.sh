#!/usr/bin/env bash
#
# Fail unless the release tag matches the version in pyproject.toml.
#
#   .github/scripts/check-release-version.sh v2.4.0
#
# The image is tagged from the git tag, but the package version comes from
# pyproject.toml, which is bumped by hand in the `chore(release): X.Y.Z`
# commit. Nothing else connects the two, so tagging v2.4.0 on a commit still
# saying 2.3.2 would publish a mislabelled image. This runs before anything
# is built or pushed, so the bad tag fails while it is still a no-op.

set -euo pipefail

tag="${1:-}"
manifest="${2:-pyproject.toml}"

if [ -z "$tag" ]; then
  echo "usage: $(basename "$0") <tag> [pyproject-path]" >&2
  exit 2
fi

if [ ! -f "$manifest" ]; then
  echo "error: $manifest not found" >&2
  exit 2
fi

# Parse TOML properly ([project].version only) rather than grep '^version',
# which would also match a version key in any other table.
manifest_version=$(python3 -c '
import sys, tomllib
with open(sys.argv[1], "rb") as f:
    print(tomllib.load(f).get("project", {}).get("version", ""))
' "$manifest")

if [ -z "$manifest_version" ]; then
  echo "error: no [project] version found in $manifest" >&2
  exit 2
fi

# The tag is the version with a leading 'v'; pre-release suffixes must match too.
tag_version="${tag#v}"

if [ "$tag_version" != "$manifest_version" ]; then
  echo "error: tag '$tag' does not match the version in $manifest" >&2
  echo "  tag $tag says:   $tag_version" >&2
  echo "  $manifest says:  $manifest_version" >&2
  echo "hint: bump the version in $manifest (and uv.lock) and commit it before" >&2
  echo "      tagging, or delete the tag and re-tag the corrected commit." >&2
  exit 1
fi

echo "release version: $manifest_version (tag $tag)"
