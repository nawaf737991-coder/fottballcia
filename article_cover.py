#!/usr/bin/env python3
"""Approved, reproducible navy article covers. No publishing and no remote assets.

The HTML source is the owner's approved design, not a replacement for the blog
header/theme or the separate legacy TikTok drawing helpers in cover.py.
"""
from __future__ import annotations

import argparse
import base64
from datetime import date, datetime
from functools import lru_cache
from html import escape
import io
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
from zoneinfo import ZoneInfo

from PIL import Image

ROOT = Path(__file__).resolve().parent
TEMPLATE_VERSION = "navy-v1"
TEMPLATE = ROOT / "assets" / "news-cover" / "template.html"
WIDTH, HEIGHT = 1200, 675
RIYADH = ZoneInfo("Asia/Riyadh")
MONTHS = ("يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو",
          "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر")


class CoverError(RuntimeError):
    """The approved cover could not be safely produced; do not publish without it."""


def _text(value: object) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def format_date(value: str = "") -> str:
    text = _text(value)
    if not text:
        day = datetime.now(RIYADH).date()
    elif re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:T.*)?", text):
        try:
            day = date.fromisoformat(text[:10])
        except ValueError as exc:
            raise CoverError("تاريخ صورة الخبر غير صالح") from exc
    elif re.fullmatch(r"\d{1,2} (?:" + "|".join(MONTHS) + r") \d{4}", text):
        return text
    else:
        raise CoverError("تاريخ صورة الخبر غير صالح")
    return f"{day.day} {MONTHS[day.month - 1]} {day.year}"


@lru_cache(maxsize=1)
def _assets() -> dict[str, str]:
    paths = {
        "font_bold": (ROOT / "assets/fonts/Tajawal-Bold.ttf", "font/ttf"),
        "font_medium": (ROOT / "assets/fonts/Tajawal-Medium.ttf", "font/ttf"),
        "logo": (ROOT / "img/pages/logo-f.png", "image/png"),
    }
    result = {}
    for name, (path, mime) in paths.items():
        if not path.is_file():
            raise CoverError(f"أصل التصميم المعتمد مفقود: {path.name}")
        encoded = base64.b64encode(path.read_bytes()).decode("ascii")
        result[name] = f"data:{mime};base64,{encoded}"
    return result


def build_html(title: str, competition: str = "كرة القدم", category: str = "خبر",
               date_text: str = "") -> str:
    if not _text(title):
        raise CoverError("عنوان صورة الخبر فارغ")
    values = dict(_assets())
    # Preserve explicit, approved two-line copy when supplied; ordinary headlines
    # wrap in normal browser flow and are shortened on word boundaries below.
    lines = [line.strip() for line in str(title).splitlines() if line.strip()]
    values.update(
        title="".join("<span>" + escape(line) + "</span>" for line in lines),
        competition=escape(_text(competition) or "كرة القدم"),
        category=escape(_text(category) or "خبر"),
        date=escape(format_date(date_text)),
    )
    try:
        template = TEMPLATE.read_text(encoding="utf-8")
        return re.sub(r"\{\{(\w+)\}\}", lambda m: values[m.group(1)], template)
    except (OSError, KeyError) as exc:
        raise CoverError("مصدر قالب الصور المعتمد مفقود أو غير مكتمل") from exc


def _launch_browser(playwright):
    configured = os.environ.get("ARTICLE_COVER_BROWSER", "").strip()
    paths = [configured] if configured else []
    paths += [shutil.which(name) for name in
              ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser")]
    attempts = []
    for path in dict.fromkeys(p for p in paths if p):
        attempts.append({"executable_path": path})
    attempts.append({})  # Optional Playwright-managed Chromium fallback.
    errors = []
    for options in attempts:
        try:
            return playwright.chromium.launch(
                **options, headless=True, timeout=30000,
                args=["--no-sandbox", "--disable-dev-shm-usage"],
            )
        except Exception as exc:
            errors.append(type(exc).__name__)
    raise CoverError("تعذر تشغيل متصفح صور المقالات؛ شغّل tools/install_cover_runtime.sh: "
                     + ", ".join(errors))


_LAYOUT_CHECK = r"""(fullTitle) => {
  const heading = document.querySelector('h1');
  const lineHeight = parseFloat(getComputedStyle(heading).lineHeight);
  const lineCount = () => Math.round(heading.getBoundingClientRect().height / lineHeight);
  let words = fullTitle.trim().split(/\s+/u);
  let shortened = false;
  if (lineCount() > 2 || heading.scrollWidth > heading.clientWidth + 1) {
    heading.textContent = fullTitle;
  }
  while (lineCount() > 2 || heading.scrollWidth > heading.clientWidth + 1) {
    shortened = true;
    if (words.length > 1) {
      words.pop();
    } else {
      words[0] = words[0].slice(0, -1);
      if (!words[0]) throw new Error('Headline cannot fit');
    }
    heading.textContent = words.join(' ').replace(/[\s،,؛:|\-]+$/u, '') + '…';
  }
  const selectors = ['.logo','.brand-label','.date','.category','h1','.yellow-rule',
                     '.competition','.tagline','.domain'];
  const boxes = {};
  for (const selector of selectors) {
    const element = document.querySelector(selector);
    const rect = element.getBoundingClientRect();
    boxes[selector] = {x:rect.x,y:rect.y,right:rect.right,bottom:rect.bottom,
                      width:rect.width,height:rect.height};
    if (rect.x < 63.8 || rect.y < 63.8 || rect.right > 1136.2 || rect.bottom > 611.2 ||
        element.scrollWidth > element.clientWidth + 1)
      throw new Error('Unsafe cover layout: ' + selector);
  }
  if (boxes['.category'].bottom > boxes['h1'].y ||
      boxes['h1'].bottom > boxes['.yellow-rule'].y ||
      boxes['.yellow-rule'].bottom > boxes['.competition'].y)
    throw new Error('Cover text overlaps');
  const card = document.querySelector('.card').getBoundingClientRect();
  const logo = document.querySelector('.logo');
  if (card.width !== 1200 || card.height !== 675 || !logo.complete || !logo.naturalWidth ||
      !document.fonts.check('700 72px Tajawal') || !document.fonts.check('500 23px Tajawal'))
    throw new Error('Missing approved font/logo or invalid dimensions');
  return {template:'navy-v1', headline:heading.innerText, shortened,
          lines:lineCount(), width:card.width, height:card.height};
}"""


def render_cover(path: str | Path, title: str, competition: str = "كرة القدم",
                 category: str = "خبر", date_text: str = "") -> str:
    """Create one complete 1200×675 JPEG atomically, or raise CoverError.

    No legacy green/photo fallback is allowed. A failed render never replaces a
    previous image and never returns a URL that a publisher could mistake as ready.
    """
    destination = Path(path)
    if destination.suffix.lower() not in (".jpg", ".jpeg"):
        raise CoverError("أغلفة المقالات المعتمدة تستخدم امتداد JPG فقط")
    markup = build_html(title, competition, category, date_text)
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise CoverError("مكتبة تصدير الصور مفقودة؛ شغّل tools/install_cover_runtime.sh") from exc
    temporary = None
    try:
        with sync_playwright() as playwright:
            browser = _launch_browser(playwright)
            try:
                context = browser.new_context(
                    viewport={"width": WIDTH, "height": HEIGHT},
                    device_scale_factor=2, offline=True,
                )
                page = context.new_page()
                page.set_default_timeout(20000)
                page.set_content(markup, wait_until="load")
                page.evaluate("document.fonts.ready")
                checks = page.evaluate(_LAYOUT_CHECK, _text(title))
                png = page.locator(".card").screenshot(type="png", animations="disabled")
                context.close()
            finally:
                browser.close()
        metadata = dict(checks, category=_text(category) or "خبر",
                        competition=_text(competition) or "كرة القدم",
                        date=format_date(date_text), original_headline=_text(title))
        destination.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(prefix=".navy-cover-", suffix=".jpg",
                                         dir=destination.parent, delete=False) as handle:
            temporary = Path(handle.name)
        with Image.open(io.BytesIO(png)) as image:
            if image.size != (WIDTH * 2, HEIGHT * 2):
                raise CoverError("مقاس التصدير الأولي غير صحيح")
            image = image.convert("RGB").resize((WIDTH, HEIGHT), Image.Resampling.LANCZOS)
            image.save(temporary, "JPEG", quality=89, optimize=True, progressive=True,
                       comment=json.dumps(metadata, ensure_ascii=False).encode("utf-8"))
        with Image.open(temporary) as image:
            image.verify()
        with Image.open(temporary) as image:
            if image.format != "JPEG" or image.size != (WIDTH, HEIGHT):
                raise CoverError("الصورة النهائية لا تطابق المقاس والصيغة المعتمدة")
            if json.loads(image.info.get("comment", b"{}")) .get("template") != TEMPLATE_VERSION:
                raise CoverError("وسم القالب المعتمد مفقود")
        os.replace(temporary, destination)
        temporary = None
        return str(destination)
    except CoverError:
        raise
    except Exception as exc:
        raise CoverError("تعذر إنتاج غلاف المقال بالقالب المعتمد: " + str(exc)) from exc
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=Path,
                        default=ROOT / "assets/news-cover/approval-samples.json")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    for sample in json.loads(args.samples.read_text(encoding="utf-8")):
        name = Path(sample["file"]).name
        output = render_cover(args.output / name, sample["title"],
                              sample["competition"], sample["category"], sample["date"])
        print(output, flush=True)


if __name__ == "__main__":
    main()
