#!/usr/bin/env bash
# Usage: ./deploy.sh <remote-url> <branch>
# Builds strictly, refuses if out/ holds a private string, then commits out/ as a
# new commit on top of <branch>'s current tip (no parent if the branch is new)
# and pushes it as a fast-forward.  Never forces.  Uses no remote name, so
# nothing is added to this repo's config.
set -euo pipefail
[ $# -eq 2 ] || { echo "usage: $0 <remote-url> <branch>" >&2; exit 2; }
url=$1 branch=$2
cd "$(dirname "$0")"   # site/ folder; git finds the enclosing repo
git check-ref-format --branch "$branch" >/dev/null || { echo "bad branch name: $branch" >&2; exit 2; }

# The committer identity this deploy will publish under. A commit on gh-pages is public history, so
# say which name it carries (publish/publish.sh exports the public identity and checks it first).
ident=$(git var GIT_COMMITTER_IDENT) || { echo "no git identity configured; refusing to commit" >&2; exit 1; }
echo "deploying as: ${ident% * *}"

python3 build.py --strict
tools/check_private.sh out || { echo "deploy refused: private string in out/" >&2; exit 1; }

tip=$(git ls-remote --heads "$url" "refs/heads/$branch" | cut -f1)   # fails the script if the remote is unreachable
parent_args=()
if [ -n "$tip" ]; then
  git fetch --quiet "$url" "refs/heads/$branch"
  [ "$(git rev-parse FETCH_HEAD)" = "$tip" ] || { echo "fetched tip differs from advertised tip; try again" >&2; exit 1; }
  parent_args=(-p "$tip")
fi

idx=$(mktemp -u)
trap 'rm -f "$idx"' EXIT
GIT_INDEX_FILE=$idx git --work-tree=out add -A -f .
tree=$(GIT_INDEX_FILE=$idx git write-tree)
# Nothing changed since the last deploy: say so and push nothing, rather than stack an
# identical commit on <branch> every time this is re-run.  publish/publish.sh matches on
# this exact sentence.
if [ -n "$tip" ] && [ "$(git rev-parse "$tip^{tree}")" = "$tree" ]; then
  echo "$branch is already up to date (tip $tip, tree $tree); nothing to push"
  exit 0
fi
commit=$(git commit-tree "$tree" "${parent_args[@]}" -m "Publish site $(date -u +%Y-%m-%dT%H:%M:%SZ) from $(git rev-parse --short HEAD)")
echo "commit $commit (tree $tree, parent ${tip:-none})"
git push "$url" "$commit:refs/heads/$branch"
