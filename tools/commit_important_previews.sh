#!/usr/bin/env bash
# Used by the additive preview workflow only; preserve unrelated bot commits.
set -euo pipefail
stage="${1:-final}"
bash tools/commit_editorial_ledger.sh
snapshot="$(mktemp -d /tmp/important-previews-save.XXXXXX)"
paths=(data/important_previews_state.json img)
if [[ "$stage" == final ]]; then paths+=(data/seo_state.json); fi
mapfile -t changed < <({ git diff --name-only -- "${paths[@]}"; git ls-files --others --exclude-standard -- "${paths[@]}"; } | sort -u)
[[ ${#changed[@]} -gt 0 ]] || exit 0
for path in "${changed[@]}"; do
  [[ -f "$path" ]] || continue
  mkdir -p "$snapshot/$(dirname "$path")"
  cp "$path" "$snapshot/$path"
done
git config user.name "fottballcia-bot"
git config user.email "bot@users.noreply.github.com"
for attempt in 1 2 3 4; do
  git fetch -q origin main
  git reset -q --hard origin/main
  cp -a "$snapshot/." .
  for path in "${changed[@]}"; do [[ ! -f "$path" ]] || git add -- "$path"; done
  git diff --staged --quiet && exit 0
  git commit -q -m "Important previews: $stage state and assets"
  if git push -q origin HEAD:main; then
    # GITHUB_TOKEN pushes may not start Pages automatically. Rebuild only when
    # this worker produced image assets; the existing Pages source is unchanged.
    if printf '%s\n' "${changed[@]}" | grep -q '^img/'; then
      gh api --method POST "repos/${GITHUB_REPOSITORY:-nawaf737991-coder/fottballcia}/pages/builds" > /tmp/important-preview-pages-build.json
    fi
    exit 0
  fi
  sleep 5
done
exit 1
