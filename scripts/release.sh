#!/usr/bin/env bash
# Publish a test version or a release. The steps around it are in docs/releasing.md.
#   scripts/release.sh rc X.Y.Z N
#   scripts/release.sh final X.Y.Z NOTES_FILE
set -euo pipefail

REPO=empul-dev/empulse
POLL=${POLL:-15}

die() { echo "error: $*" >&2; exit 1; }
usage() { sed -n '3,4s/^# *//p' "$0" >&2; exit 2; }

[ $# -eq 3 ] || usage
mode=$1 version=$2
[[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || usage
case $mode in
    rc) [[ $3 =~ ^[1-9][0-9]*$ ]] || usage ;;
    final) notes=$(cd "$(dirname "$3")" && pwd)/$(basename "$3"); [ -s "$notes" ] || die "no release notes in $3" ;;
    *) usage ;;
esac

cd "$(dirname "$0")/.."
GH_TOKEN=$(gh auth token -u empul-dev); export GH_TOKEN
branch=release/$version
[ "$(git branch --show-current)" = "$branch" ] || die "not on $branch"
[ -z "$(git status --porcelain)" ] || die "there are uncommitted changes"
pr_field() { gh pr view "$branch" -R $REPO --json "$1" -q ".$1"; }
state=$(pr_field state) || die "no pull request for $branch"

# Wait for one workflow to appear for a commit or tag, then for all runs there to succeed.
wait_for_runs() { # <--commit SHA | --branch TAG> <workflow file>
    local tries=0 id ids
    until [ -n "$(gh run list -R $REPO "$1" "$2" --workflow "$3" --json databaseId -q '.[].databaseId')" ]; do
        tries=$((tries + 1))
        [ $tries -lt 20 ] || die "$3 did not start for $2"
        sleep "$POLL"
    done
    ids=$(gh run list -R $REPO "$1" "$2" --json databaseId -q '.[].databaseId')
    for id in $ids; do
        gh run watch "$id" -R $REPO --exit-status --interval "$POLL" >/dev/null ||
            die "failed: https://github.com/$REPO/actions/runs/$id"
    done
}

set_version() { # <version in pyproject.toml> <commit message>
    python3 - "$1" "$mode" <<'PY'
import re
import sys
from pathlib import Path

version, mode = sys.argv[1:]
project = Path("pyproject.toml")
text, count = re.subn(r'(?m)^version = ".*"$', f'version = "{version}"', project.read_text(), count=1)
assert count == 1, "no version in pyproject.toml"
project.write_text(text)
if mode == "final":
    changelog = Path("CHANGELOG.md")
    text = changelog.read_text()
    if f"\n## {version}\n" not in text:
        assert text.count("\n## Unreleased\n") == 1, "CHANGELOG.md needs one heading '## Unreleased'"
        changelog.write_text(text.replace("\n## Unreleased\n", f"\n## {version}\n"))
PY
    uv lock --quiet
    git diff --quiet || git commit -qam "$2"
    git push -q origin "$branch"
}

tag_and_build() { # <tag> <commit>
    if ! git ls-remote --exit-code --tags origin "refs/tags/$1" >/dev/null; then
        git tag -f "$1" "$2" >/dev/null
        git push -q origin "refs/tags/$1"
    fi
    wait_for_runs --branch "$1" docker.yml
}

if [ "$mode" = rc ]; then
    [ "$state" = OPEN ] || die "the pull request is $state"
    tag=v$version-rc.$3
    ! git ls-remote --exit-code --tags origin "refs/tags/$tag" >/dev/null || die "$tag exists already"
    set_version "${version}rc$3" "Prepare test version $version-rc.$3"
    commit=$(git rev-parse HEAD)
    wait_for_runs --commit "$commit" tests.yml
    tag_and_build "$tag" "$commit"
    echo "ghcr.io/$REPO:$version-rc.$3 is ready"
    exit
fi

if [ "$state" = OPEN ]; then
    set_version "$version" "Release $version"
    commit=$(git rev-parse HEAD)
    wait_for_runs --commit "$commit" tests.yml
    gh pr merge "$branch" -R $REPO --merge --match-head-commit "$commit"
fi
[ "$(pr_field state)" = MERGED ] || die "the pull request is not merged"
commit=$(gh pr view "$branch" -R $REPO --json mergeCommit -q .mergeCommit.oid)
git fetch -q origin
wait_for_runs --commit "$commit" tests.yml
tag_and_build "v$version" "$commit"
gh release view "v$version" -R $REPO >/dev/null 2>&1 ||
    gh release create "v$version" -R $REPO --verify-tag --latest --title "$version" --notes-file "$notes"
echo "https://github.com/$REPO/releases/tag/v$version"
