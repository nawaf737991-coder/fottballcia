#!/usr/bin/env python3
"""صور ثابتة 1200x630 لصفحتي مركز المباراة ومباريات اليوم (تُستضاف على GitHub Pages)."""
import os, shutil
from PIL import Image, ImageDraw, ImageFont, ImageFilter

ROOT = os.path.dirname(os.path.abspath(__file__))
FB = os.path.join(ROOT, "assets/fonts/Tajawal-Bold.ttf")
FM = os.path.join(ROOT, "assets/fonts/Tajawal-Medium.ttf")
LOGO = os.path.join(ROOT, "img/pages/logo-f.png")
OUT = os.path.join(ROOT, "img/pages")
W, H = 1200, 630


def ar(t):
    return t  # التشكيل عبر raqm مباشرة


def banner(title, sub, fname):
    # Keep the approved center artwork/logo intact when this generator is rerun.
    # The only edited artwork region is the Footballcia brand capsule.
    if fname == "match-center.jpg":
        source = os.path.join(OUT, "match-center-footballcia-v1.jpg")
        if not os.path.isfile(source):
            raise FileNotFoundError("Approved Footballcia center banner is missing")
        target = os.path.join(OUT, fname)
        shutil.copyfile(source, target)
        print(target)
        return
    im = Image.new("RGB", (W, H), "#071a33")
    px = ImageDraw.Draw(im)
    for y in range(H):  # تدرج عمودي
        k = y / H
        px.line([(0, y), (W, y)], fill=(int(7 + 10 * k), int(26 + 30 * k), int(51 + 60 * k)))
    # خطوط ملعب خفيفة
    lines = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(lines)
    c = (90, 170, 255, 55)
    d.rectangle([40, 40, W - 40, H - 40], outline=c, width=4)
    d.line([(W // 2, 40), (W // 2, H - 40)], fill=c, width=4)
    d.ellipse([W // 2 - 110, H // 2 - 110, W // 2 + 110, H // 2 + 110], outline=c, width=4)
    d.rectangle([40, H // 2 - 150, 200, H // 2 + 150], outline=c, width=4)
    d.rectangle([W - 200, H // 2 - 150, W - 40, H // 2 + 150], outline=c, width=4)
    im = Image.alpha_composite(im.convert("RGBA"), lines)
    # الشعار مع توهج
    logo = Image.open(LOGO).convert("RGBA").resize((300, 300), Image.LANCZOS)
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse([80, 155, 420, 495], fill=(40, 160, 255, 140))
    im = Image.alpha_composite(im, glow.filter(ImageFilter.GaussianBlur(40)))
    im.alpha_composite(logo, (100, 165))
    d = ImageDraw.Draw(im)
    # النصوص (يمين)
    right = W - 90
    f1 = ImageFont.truetype(FB, 66, layout_engine=ImageFont.Layout.RAQM)
    size = 66
    while d.textlength(ar(title), font=f1) > 640 and size > 40:
        size -= 2
        f1 = ImageFont.truetype(FB, size, layout_engine=ImageFont.Layout.RAQM)
    t = ar(title)
    d.text((right - d.textlength(t, font=f1), 200), t, font=f1, fill="#ffffff")
    f2 = ImageFont.truetype(FM, 34, layout_engine=ImageFont.Layout.RAQM)
    s = ar(sub)
    d.text((right - d.textlength(s, font=f2), 300), s, font=f2, fill="#9fd3ff")
    d.rounded_rectangle([right - 330, 390, right, 450], 30, fill="#1b8cff")
    f3 = ImageFont.truetype(FB, 32, layout_engine=ImageFont.Layout.RAQM)
    b = ar("Footballcia")
    d.text((right - 165 - d.textlength(b, font=f3) / 2, 398), b, font=f3, fill="#ffffff")
    f4 = ImageFont.truetype(FM, 26)
    d.text((right - d.textlength("www.fottballcia.com", font=f4), 480), "www.fottballcia.com", font=f4, fill="#cfe6ff")
    os.makedirs(OUT, exist_ok=True)
    p = os.path.join(OUT, fname)
    im.convert("RGB").save(p, quality=88, optimize=True)
    print(p)


if __name__ == "__main__":
    banner("مركز المباراة", "التشكيلة والأهداف والإحصائيات لحظة بلحظة", "match-center.jpg")
    banner("مباريات اليوم ونتائجها مباشرة", "بتوقيت السعودية - الدوري السعودي والأوروبي والأبطال", "matches-today.jpg")
