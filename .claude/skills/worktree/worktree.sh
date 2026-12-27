#!/usr/bin/env bash
#
# Git worktrees for Moodle-DL agents working in parallel.
#
# A worktree lives next to the main checkout as <project>-<name>, for example
# ../Moodle-DL-t-035, on the ticket branch t-<n>-<slug> from the local main.
# plan/, log/ and reference/ are symlinks into the main checkout, so every
# agent reads and writes the same plan and dev log. uv creates a separate
# .venv per worktree.
#
# All messages go to stderr. In the Claude Code hook, stdout carries only the
# path of the worktree.

set -o nounset
set -o errexit
set -o pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
COMMON_GIT_DIR="$(git -C "${SCRIPT_DIR}" rev-parse --path-format=absolute --git-common-dir)"
MAIN_DIR="$(dirname "${COMMON_GIT_DIR}")"
PROJECT="$(basename "${MAIN_DIR}")"
PARENT_DIR="$(dirname "${MAIN_DIR}")"
BASE_BRANCH="main"
SHARED_DIRS=(plan log reference)
SLUG_WORDS=3

info() { printf '\033[0;32m[worktree]\033[0m %s\n' "$*" >&2; }
warn() { printf '\033[0;33m[worktree]\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[0;31m[worktree]\033[0m %s\n' "$*" >&2; exit 1; }

usage() {
  cat >&2 <<EOF
Usage: worktree.sh <command>

  new <name> [--base <ref>]   Create and set up a worktree. <name> is a ticket (T-035, 35)
                              or any other name. An existing directory is only set up again.
  setup [path]                Set up an existing worktree again (uv sync, symlinks).
  status                      Branch, commits ahead of main and changes of this worktree.
  list                        All worktrees with branch and state.
  rm <name|path> [--force]    Remove a worktree. The branch stays. Refuses with open changes
                              unless --force.
  hook-create                 For the Claude Code hook WorktreeCreate (JSON on stdin).
  hook-remove                 For the Claude Code hook WorktreeRemove (JSON on stdin).
EOF
  exit 2
}

# T-035, t-035, 35 -> T-035. Other names stay as they are.
normalize_name() {
  local name="$1"
  if [[ "${name}" =~ ^[0-9]+$ ]]; then
    name="$(printf 'T-%03d' "$((10#${name}))")"
  elif [[ "${name}" =~ ^[tT]-[0-9]+$ ]]; then
    name="$(printf 'T-%03d' "$((10#${name#?-}))")"
  fi
  [[ "${name}" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]] || die "Invalid name: ${name}"
  printf '%s' "${name}"
}

is_ticket_name() { [[ "$1" =~ ^T-[0-9]+$ ]]; }

lower() { printf '%s' "$1" | tr '[:upper:]' '[:lower:]'; }

worktree_dir_for() { printf '%s/%s-%s' "${PARENT_DIR}" "${PROJECT}" "$(lower "$1")"; }

# An existing branch t-035-* wins, so an unfinished ticket continues on its branch.
# Otherwise the slug comes from the ticket file name in plan/tickets/.
branch_for() {
  local name="$1" prefix existing ticket_file slug
  if ! is_ticket_name "${name}"; then
    printf 'wt/%s' "$(lower "${name}")"
    return
  fi
  prefix="$(lower "${name}")"
  existing="$(git -C "${MAIN_DIR}" for-each-ref --format='%(refname:short)' "refs/heads/${prefix}-*" | head -n 1)"
  if [ -n "${existing}" ]; then
    printf '%s' "${existing}"
    return
  fi
  ticket_file="$(find "${MAIN_DIR}/plan/tickets" -maxdepth 1 -name "${name}-*.md" 2>/dev/null | head -n 1)"
  if [ -n "${ticket_file}" ]; then
    slug="$(basename "${ticket_file}" .md)"
    slug="${slug#"${name}"-}"
    slug="$(printf '%s' "${slug}" | cut -d- -f1-"${SLUG_WORDS}")"
    printf '%s-%s' "${prefix}" "${slug}"
  else
    printf '%s' "${prefix}"
  fi
}

all_worktrees() { git -C "${MAIN_DIR}" worktree list --porcelain | sed -n 's/^worktree //p'; }

current_worktree() {
  local dir
  dir="$(git rev-parse --show-toplevel 2>/dev/null)" || die "Not inside a worktree of the project"
  [ "$(git -C "${dir}" rev-parse --path-format=absolute --git-common-dir)" = "${COMMON_GIT_DIR}" ] \
    || die "${dir} does not belong to ${MAIN_DIR}"
  printf '%s' "${dir}"
}

resolve_worktree() {
  local target="$1"
  if [ -d "${target}" ]; then
    (cd "${target}" && pwd)
  else
    worktree_dir_for "$(normalize_name "${target}")"
  fi
}

link_shared_dirs() {
  local dir="$1" shared
  for shared in "${SHARED_DIRS[@]}"; do
    [ -e "${MAIN_DIR}/${shared}" ] || continue
    if [ -L "${dir}/${shared}" ]; then
      continue
    fi
    [ ! -e "${dir}/${shared}" ] || die "${dir}/${shared} exists and is not a symlink; move it away first"
    ln -s "${MAIN_DIR}/${shared}" "${dir}/${shared}"
  done
}

setup_worktree() {
  local dir="$1"
  [ "${dir}" != "${MAIN_DIR}" ] || die "Run setup in a worktree, not in the main checkout"
  link_shared_dirs "${dir}"
  info "uv sync --all-extras in ${dir}"
  (cd "${dir}" && uv sync --all-extras --quiet) >&2
  info "Ready: ${dir} on $(git -C "${dir}" rev-parse --abbrev-ref HEAD)"
}

create_worktree() {
  local name dir branch base="${BASE_BRANCH}" base_commit
  name="$(normalize_name "$1")"
  shift
  while [ $# -gt 0 ]; do
    case "$1" in
      --base) [ $# -ge 2 ] || die "--base needs a ref"; base="$2"; shift 2 ;;
      *) die "Unknown option: $1" ;;
    esac
  done

  dir="$(worktree_dir_for "${name}")"
  if [ -d "${dir}" ]; then
    info "${dir} exists, setting it up again"
  else
    branch="$(branch_for "${name}")"
    if git -C "${MAIN_DIR}" show-ref --verify --quiet "refs/heads/${branch}"; then
      git -C "${MAIN_DIR}" worktree add "${dir}" "${branch}" >&2
    else
      base_commit="$(git -C "${MAIN_DIR}" rev-parse --verify --quiet "${base}^{commit}")" || die "Unknown ref: ${base}"
      git -C "${MAIN_DIR}" worktree add -b "${branch}" "${dir}" "${base_commit}" >&2
    fi
    info "Worktree ${dir} on ${branch}"
  fi
  setup_worktree "${dir}"
}

print_status() {
  local dir="$1" branch
  branch="$(git -C "${dir}" rev-parse --abbrev-ref HEAD)"
  printf 'worktree  %s\nbranch    %s\n' "${dir}" "${branch}" >&2
  printf 'ahead     %s commits of %s, behind %s\n' \
    "$(git -C "${dir}" rev-list --count "${BASE_BRANCH}..HEAD")" "${BASE_BRANCH}" \
    "$(git -C "${dir}" rev-list --count "HEAD..${BASE_BRANCH}")" >&2
  git -C "${dir}" status --short >&2
}

list_worktrees() {
  local dir branch state
  printf '%-36s %-44s %s\n' WORKTREE BRANCH STATE >&2
  while read -r dir; do
    branch="$(git -C "${dir}" rev-parse --abbrev-ref HEAD 2>/dev/null || printf '?')"
    if [ "${dir}" = "${MAIN_DIR}" ]; then
      state="main checkout"
    elif [ -n "$(git -C "${dir}" status --porcelain 2>/dev/null)" ]; then
      state="open changes"
    elif [ "$(git -C "${dir}" rev-list --count "${BASE_BRANCH}..HEAD")" = "0" ]; then
      state="clean, nothing beyond ${BASE_BRANCH}"
    else
      state="clean, $(git -C "${dir}" rev-list --count "${BASE_BRANCH}..HEAD") commits not in ${BASE_BRANCH}"
    fi
    printf '%-36s %-44s %s\n' "$(basename "${dir}")" "${branch}" "${state}" >&2
  done < <(all_worktrees)
}

remove_worktree() {
  local dir="$1" force="$2" branch shared
  [ "${dir}" != "${MAIN_DIR}" ] || die "The main checkout is never removed"
  grep -qxF "${dir}" < <(all_worktrees) || die "${dir} is not a worktree of ${MAIN_DIR}"
  if [ "${force}" = "0" ] && [ -n "$(git -C "${dir}" status --porcelain)" ]; then
    die "${dir} has open changes. Commit them or remove with --force."
  fi
  branch="$(git -C "${dir}" rev-parse --abbrev-ref HEAD)"
  # Unlink the shared directories first, so removing the worktree can never reach the main checkout's plan or log.
  for shared in "${SHARED_DIRS[@]}"; do
    [ ! -L "${dir}/${shared}" ] || rm "${dir}/${shared}"
  done
  local force_flag=()
  [ "${force}" = "0" ] || force_flag=(--force)
  if ! git -C "${MAIN_DIR}" worktree remove "${force_flag[@]}" "${dir}" >&2; then
    link_shared_dirs "${dir}"
    die "Could not remove ${dir}; its links to plan/, log/ and reference/ are restored"
  fi
  info "Removed ${dir}, branch ${branch} stays"
}

# Only branches the hook created for subagents, and only when merged: -d refuses unmerged work.
delete_merged_scratch_branch() {
  local branch="$1"
  [[ "${branch}" == wt/* ]] || return 0
  if git -C "${MAIN_DIR}" branch -d "${branch}" >/dev/null 2>&1; then
    info "Deleted merged branch ${branch}"
  else
    info "Branch ${branch} has work that is not in ${BASE_BRANCH}; it stays"
  fi
}

command="${1:-}"
[ $# -eq 0 ] || shift
case "${command}" in
  new)
    [ $# -ge 1 ] || usage
    create_worktree "$@"
    ;;
  setup)
    setup_worktree "$(cd "${1:-$(current_worktree)}" && pwd)"
    ;;
  status)
    print_status "$(current_worktree)"
    ;;
  list)
    list_worktrees
    ;;
  rm)
    [ $# -ge 1 ] || usage
    force=0
    [ "${2:-}" != "--force" ] || force=1
    remove_worktree "$(resolve_worktree "$1")" "${force}"
    ;;
  hook-create)
    name="$(jq -r '.name // empty')"
    [ -n "${name}" ] || die "Hook WorktreeCreate without name"
    create_worktree "${name}"
    worktree_dir_for "$(normalize_name "${name}")"
    printf '\n'
    ;;
  hook-remove)
    path="$(jq -r '.worktree_path // empty')"
    [ -n "${path}" ] || die "Hook WorktreeRemove without worktree_path"
    [ -d "${path}" ] || exit 0
    branch="$(git -C "${path}" rev-parse --abbrev-ref HEAD)"
    remove_worktree "$(cd "${path}" && pwd)" 0
    delete_merged_scratch_branch "${branch}"
    ;;
  *)
    usage
    ;;
esac
