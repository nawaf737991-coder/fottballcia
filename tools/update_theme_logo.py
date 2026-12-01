#!/usr/bin/env python3
"""Apply a logo-only correction to the canonical Blogger XML; never upload it.

Usage: python3 tools/update_theme_logo.py /path/to/latest-approved-theme.xml
The output themes/Footballcia_Theme.xml is the sole maintained upload source.
"""
import argparse
from pathlib import Path
import re
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "themes" / "Footballcia_Theme.xml"
LOGO_URL = "https://nawaf737991-coder.github.io/fottballcia/img/pages/logo-f.png"
OLD_LOGO_ID = "AVvXsEhMWVOc-sXQwyuE4ShD2F-Kc6q7jSLNelufKUzPhjPahyEqvEu2elTGmAKaXZFReE-TIcudhRsbAXCtegsxnZzvc7cgRjT8T2UmDT9TKix8kbNDnbw4JeMKDGTQlgxGqsqCTydOgj9cleI_X-7WveLywIOZTcdgfsufgKJxJEQiEi4-SvuRF2L91PH2ZDk"


def apply_logo(text):
    """Keep all non-header bytes intact, including CSS, scripts and metadata."""
    match = re.search(r"<b:widget\b[^>]*\bid=['\"]Header1['\"][\s\S]*?</b:widget>", text)
    if not match:
        raise ValueError("Header1 not found; refusing to change another widget")
    header = match.group(0)
    for setting, value in (("displayUrl", LOGO_URL), ("displayHeight", "1024"),
                           ("displayWidth", "1024"), ("useImage", "true")):
        pattern = r"(<b:widget-setting name=['\"]" + setting + r"['\"]>)[\s\S]*?(</b:widget-setting>)"
        header, count = re.subn(pattern, lambda m: m[1] + value + m[2], header, count=1)
        if count != 1:
            raise ValueError("Expected one header setting: " + setting)
    # Blogger can retain old widget settings during imports. Render the approved
    # asset explicitly rather than letting super.image reintroduce stale srcset.
    replacement = (
        "<b:includable id='image'>\n"
        "          <!-- Authoritative site logo: blue F; no legacy widget-image fallback. -->\n"
        "          <a class='header-image-wrapper' expr:href='data:blog.homepageUrl'>\n"
        "            <img alt='عالم المستديرة - FOTTBALLCIA' decoding='async' height='1024' "
        "src='" + LOGO_URL + "' width='1024'/>\n"
        "          </a>\n"
        "          <b:include cond='data:this.imagePlacement == &quot;REPLACE&quot;' name='title'/>\n"
        "        </b:includable>"
    )
    header, count = re.subn(r"<b:includable id=['\"]image['\"]>[\s\S]*?</b:includable>",
                            lambda _: replacement, header, count=1)
    if count != 1:
        raise ValueError("Expected one Header1 image renderer")
    if OLD_LOGO_ID in header:
        raise ValueError("Old globe still present in header")
    output = text[:match.start()] + header + text[match.end():]
    ET.fromstring(output)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Latest approved Blogger XML")
    args = parser.parse_args()
    result = apply_logo(args.source.read_text(encoding="utf-8"))
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    TARGET.write_text(result, encoding="utf-8")
    print(TARGET)


if __name__ == "__main__":
    main()
