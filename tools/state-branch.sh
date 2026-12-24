#!/usr/bin/env bash
# The permanent record lives on a branch of its own. This opens it beside the code, and saves it.
#
#   tools/state-branch.sh open            check the branch out into ./state, or start it
#   tools/state-branch.sh save "message"  commit what changed and push it
#
# Saving never forces. If anything else has written to the branch, the push fails and so does the run.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"

case "${1:-}" in
open)
  found=0
  git ls-remote --exit-code --heads origin state > /dev/null || found=$?
  if [ "$found" -eq 0 ]; then
    # Only the latest version. The past stays on the server, however long it gets.
    git fetch --quiet --depth 1 origin +refs/heads/state:refs/remotes/origin/state
    git worktree add --quiet -B state state origin/state
  elif [ "$found" -eq 2 ]; then # The server answered, and there is no such branch yet.
    git worktree add --quiet --detach --no-checkout state
    git -C state switch --quiet --orphan state
    cat > state/README.md <<'NOTE'
# ASSAY's record

Written by the nightly run, and only ever added to. The code is on the `main` branch.

- `ledger.jsonl` holds every strike and its results. Each line carries the hash of the line before.
- `runs/` has one file for each session, including the attempts that failed.
- `specimens/` has one file for each finalist, with the evidence and why it was turned down.
- `outbox.jsonl` shows which alerts were sent, so that none is ever sent twice.
- `mode.json` says when the trial began and when alerts went live.
NOTE
  else
    echo "could not reach the repository" >&2
    exit "$found"
  fi
  ;;
save)
  cd state
  git add --all
  if git diff --cached --quiet; then
    echo "the record has not changed"
    exit 0
  fi
  git -c user.name="github-actions[bot]" \
    -c user.email="41898282+github-actions[bot]@users.noreply.github.com" \
    commit --quiet --message "${2:?say what changed}"
  git push --quiet origin HEAD:state
  echo "saved $(git rev-parse --short HEAD)"
  ;;
*)
  sed -n '2,7p' "$0"
  exit 2
  ;;
esac
