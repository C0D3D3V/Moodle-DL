#!/usr/bin/env bash
# Merges a reviewed pull request into main and runs all gates on the result, the GUI tests in parallel.
set -u

usage() {
  cat >&2 <<'EOF'
Usage: merge.sh <pr> <sha> <branch> <subject> [<log folder>]

  <pr>          number of the pull request
  <sha>         full hash of the checked commit; any other head is not merged
  <branch>      ticket branch of the pull request
  <subject>     first line of the merge commit
  <log folder>  for the output of the gates; default: $MERGE_LOG_DIR, else a new temporary folder

The main checkout has to be clean and on main. The script never pushes and never forces anything.
Status: 0 merged and all gates green, 1 not merged, 2 wrong arguments,
        3 merged, but the update of main or a gate failed.
EOF
  exit 2
}

not_merged() { echo "NOT MERGED: $*" >&2; exit 1; }
failed_after_merge() { echo "MERGED, BUT: $*" >&2; exit 3; }

[ $# -eq 4 ] || [ $# -eq 5 ] || usage
pr=$1 sha=$2 branch=$3 subject=$4
[[ $pr =~ ^[0-9]+$ && $sha =~ ^[0-9a-f]{40}$ && -n $branch && $branch != -* && -n $subject ]] || usage

for tool in git gh uv timeout; do
  command -v "$tool" > /dev/null || not_merged "$tool is not installed"
done

main_checkout=$(git -C "$(dirname "${BASH_SOURCE[0]}")" worktree list --porcelain | sed -n '1s/^worktree //p')
log_dir=${5:-${MERGE_LOG_DIR:-}}
if [ -n "$log_dir" ]; then
  mkdir -p "$log_dir" || not_merged "no log folder"
  log_dir=$(cd "$log_dir" && pwd) || not_merged "no log folder"
else
  log_dir=$(mktemp -d) || not_merged "no log folder"
fi

cd "$main_checkout" || not_merged "no main checkout"
current=$(git branch --show-current) || not_merged "$main_checkout is no checkout"
[ "$current" = main ] || not_merged "$main_checkout is on '$current', not on main"
changes=$(git status --short) || not_merged "git status failed"
[ -z "$changes" ] || not_merged "$main_checkout is not clean"

pr_field() { timeout 40 gh pr view "$pr" --json "$1" -q ".$1"; }

[ "$(pr_field headRefName)" = "$branch" ] || not_merged "pull request $pr is not of $branch"
[ "$(pr_field baseRefName)" = main ] || not_merged "pull request $pr does not go into main"

for _ in 1 2 3; do
  is_draft=$(pr_field isDraft)
  [ "$is_draft" = false ] && break
  timeout 40 gh pr ready "$pr"
  sleep 6
done
[ "$is_draft" = false ] || [ "$(pr_field isDraft)" = false ] || not_merged "pull request $pr is still a draft"

# The state decides, not the exit status: a merge can arrive although the answer got lost.
timeout 60 gh pr merge "$pr" --merge --match-head-commit "$sha" --subject "$subject" --body ""
for _ in 1 2 3; do
  sleep 3
  state=$(pr_field state)
  [ "$state" = MERGED ] && break
done
[ "$state" = MERGED ] || not_merged "the state of pull request $pr is '$state'"

timeout 60 git pull --ff-only || failed_after_merge "git pull failed"
git merge-base --is-ancestor "$sha" main || failed_after_merge "main does not contain $sha"
git merge-base --is-ancestor "$branch" main || failed_after_merge "main does not contain all of $branch"
git log --oneline -1
timeout 300 uv sync --all-extras > "$log_dir/sync.log" 2>&1 || failed_after_merge "uv sync failed, see $log_dir/sync.log"

names=() pids=()
start_gate() {
  local name=$1 seconds=$2
  shift 2
  timeout "$seconds" "$@" > "$log_dir/$name.log" 2>&1 &
  names+=("$name") pids+=("$!")
}
trap 'kill "${pids[@]}" 2> /dev/null; failed_after_merge "interrupted"' INT TERM

export QT_QPA_PLATFORM=offscreen
start_gate fast 900 uv run python scripts/ci.py --fast
start_gate translations 300 uv run python scripts/check_translations.py
start_gate gui-rest 500 uv run pytest -m gui -q tests --ignore=tests/gui
gui_tests=(tests/gui/test_*.py)
shards=5
for ((shard = 0; shard < shards; shard++)); do
  part=()
  for ((i = shard; i < ${#gui_tests[@]}; i += shards)); do part+=("${gui_tests[i]}"); done
  # Without a file, pytest would run all tests.
  [ ${#part[@]} -eq 0 ] || start_gate "gui-$shard" 500 uv run pytest -m gui -q "${part[@]}"
done

failed=()
for i in "${!pids[@]}"; do
  wait "${pids[i]}"
  status=$?
  echo "${names[i]}: status $status"
  [ "$status" -eq 0 ] || failed+=("${names[i]}")
done
grep -E ' passed| failed|^FAILED|All gates' "$log_dir"/*.log
git status --short
timeout 40 gh run list --branch main --workflow Tests --limit 1 --json databaseId,headSha,status \
  -q '.[] | [.databaseId, .headSha, .status] | join(" ")'

[ ${#failed[@]} -eq 0 ] || failed_after_merge "red gates: ${failed[*]}, see $log_dir"
echo "Merged, all gates are green."
