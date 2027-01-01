#!/usr/bin/env bash
# Allows the waiting CI runs of a contributor's pull request, only for one commit that was read.
set -euo pipefail

usage() {
  cat >&2 <<'EOF'
Usage: approve-ci.sh <pr> <sha>

  <pr>   number of the open pull request of a contributor
  <sha>  full hash of the commit whose whole diff was read; any other head is refused

Refuses a pull request that changes .github/ or .claude/: the maintainer allows its CI on GitHub.
Status: 0 allowed or nothing waits, 1 refused, or GitHub failed (then some runs can be allowed already), 2 wrong arguments.
EOF
  exit 2
}

refuse() { echo "REFUSED: $*" >&2; exit 1; }

[ $# -eq 2 ] || usage
pr=$1 sha=$2
[[ $pr =~ ^[0-9]+$ && $sha =~ ^[0-9a-f]{40}$ ]] || usage

repository=C0D3D3V/Moodle-DL
pull=repos/$repository/pulls/$pr

answer=$(gh api "$pull" --jq '[.state, .base.ref, .head.sha, .head.repo.full_name, .head.ref] | map(tostring) | join(" ")')
read -r state base head fork branch <<< "$answer"
[ "$state" = open ] || refuse "pull request $pr is $state"
[ "$base" = main ] || refuse "pull request $pr does not go into main"
[[ $fork =~ ^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$ && $fork != "$repository" ]] || refuse "pull request $pr is not from a fork"
[[ $branch =~ ^[A-Za-z0-9._/][A-Za-z0-9._/-]*$ ]] || refuse "the branch of pull request $pr has an odd name"
[ "$head" = "$sha" ] || refuse "the head of pull request $pr is $head, not the commit that was read"

# A renamed file counts with both names.
files=$(gh api --paginate "$pull/files" --jq '.[] | .filename, (.previous_filename // empty)')
[ -n "$files" ] || refuse "the files of pull request $pr are not known"
[ "$(wc -l <<< "$files")" -lt 3000 ] || refuse "GitHub lists at most 3000 files"
if grep -qE '^\.(github|claude)/' <<< "$files"; then
  refuse "pull request $pr changes .github/ or .claude/"
fi

# The list of files is the one of the newest commit.
[ "$(gh api "$pull" --jq .head.sha)" = "$sha" ] || refuse "pull request $pr got a new commit just now"

# Another pull request can have the same commit. The field pull_requests of a run is empty for a fork.
runs=$(gh api "repos/$repository/actions/runs?head_sha=$sha&event=pull_request&status=action_required&per_page=100" \
  --jq ".workflow_runs[] | select(.head_repository.full_name == \"$fork\" and .head_branch == \"$branch\") | .id")
[ -n "$runs" ] || { echo "No run of $sha waits."; exit 0; }
while read -r id; do
  [[ $id =~ ^[0-9]+$ ]] || refuse "GitHub named an odd run"
  gh api --method POST "repos/$repository/actions/runs/$id/approve" --silent
  echo "Allowed: https://github.com/$repository/actions/runs/$id"
done <<< "$runs"
