#!/usr/bin/env bash
set -euo pipefail

# Resolve the repository independently of the caller's working directory.
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

python3 -m pip install -q -r requirements-covers.txt

# Cover rendering is deliberately offline: all visual assets must be local.
for asset in \
  assets/fonts/Tajawal-Bold.ttf \
  assets/fonts/Tajawal-Medium.ttf \
  img/pages/logo-f.png \
  assets/news-cover/template.html; do
  if [[ ! -s "$asset" ]]; then
    printf 'Missing or empty cover asset: %s\n' "$asset" >&2
    exit 1
  fi
done

python3 - <<'PY'
from PIL import Image, ImageFont

for font in ("assets/fonts/Tajawal-Bold.ttf", "assets/fonts/Tajawal-Medium.ttf"):
    ImageFont.truetype(font, 24)
with Image.open("img/pages/logo-f.png") as logo:
    logo.verify()
print("Cover template, Tajawal fonts and logo validated.")
PY

# Ubuntu GitHub runners normally already include Chrome. Avoid downloading a
# second browser (and installing its OS dependencies) when one is available.
browser_path=""
for browser in google-chrome google-chrome-stable chromium; do
  if candidate="$(command -v "$browser")" && "$candidate" --version >/dev/null 2>&1; then
    browser_path="$candidate"
    printf 'Using existing cover browser: %s\n' "$browser_path"
    break
  fi
done

if [[ -z "$browser_path" ]]; then
  python3 -m playwright install --with-deps chromium
fi

# Fail during setup, before unit tests or publishing, if the browser cannot run.
python3 - "$browser_path" <<'PY'
import sys
from playwright.sync_api import sync_playwright

with sync_playwright() as playwright:
    options = {
        "headless": True,
        "args": ["--no-sandbox", "--disable-dev-shm-usage"],
    }
    if sys.argv[1]:
        options["executable_path"] = sys.argv[1]
    browser = playwright.chromium.launch(**options)
    print(f"Cover browser ready: {browser.version}")
    browser.close()
PY
