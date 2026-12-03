#!/usr/bin/env bash
# Save ONLY the exact editorial ledger, even when a writer failed after a POST.
# Work in a detached temporary worktree so state/image helpers cannot lose the
# receipt, and never reset the running writer or stage its lock/unrelated files.
set -euo pipefail
ledger=data/editorial_draft_ledger.json
if [[ ! -f "$ledger" ]]; then
  echo 'No editorial ledger exists yet; nothing to preserve.'
  exit 0
fi
[[ ! -L "$ledger" ]] || { echo 'Refusing a symlink ledger.' >&2; exit 1; }
if git diff --quiet HEAD -- "$ledger" && git ls-files --error-unmatch "$ledger" >/dev/null 2>&1; then
  echo 'Editorial ledger already matches the checked-out commit.'
  exit 0
fi
root="$(git rev-parse --show-toplevel)"
snapshot="$(mktemp -d /tmp/editorial-ledger-save.XXXXXX)"
cp -- "$ledger" "$snapshot/ledger.json"
cleanup() {
  git -C "$root" worktree remove --force "$snapshot/worktree" >/dev/null 2>&1 || true
  rm -rf -- "$snapshot"
}
trap cleanup EXIT
git worktree add --quiet --detach "$snapshot/worktree" HEAD
cd "$snapshot/worktree"
mkdir -p data
cp -- "$snapshot/ledger.json" "$ledger"
git add -- data/editorial_draft_ledger.json
git diff --cached --quiet && exit 0
git -c user.name='fottballcia-bot' -c user.email='bot@users.noreply.github.com' \
  commit -q -m 'Preserve shared editorial draft ledger'
for attempt in 1 2 3 4; do
  git fetch -q origin main
  if ! git -c user.name='fottballcia-bot' -c user.email='bot@users.noreply.github.com' rebase origin/main; then
    git rebase --abort || true
    echo 'Ledger rebase conflict: retain the workflow artifact for manual review; no overwrite.' >&2
    exit 1
  fi
  if git push -q origin HEAD:main; then exit 0; fi
  echo "Ledger push attempt ${attempt}/4 failed; retrying a normal rebase." >&2
  sleep "${EDITORIAL_LEDGER_RETRY_SECONDS:-3}"
done
echo 'Could not persist ledger. Keep creation paused and recover the run artifact.' >&2
exit 1
