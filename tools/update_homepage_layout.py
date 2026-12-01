"""Small, idempotent Blogger home-only layout patch. Never reserializes XML."""
from pathlib import Path
import re

TARGET = Path(__file__).resolve().parents[1] / "themes/Footballcia_Theme.xml"
DESCRIPTION = "أخبار كرة القدم ونتائج البطولات الكبرى."
MARKER = "/* Footballcia homepage layout v20 */"
CSS = """
/* Footballcia homepage layout v20 */
/* Only this homepage style adjusts the identity card; logo/name/buttons stay untouched. */
#header{margin-bottom:10px;padding-top:7px;padding-bottom:7px}
#header .header-widget p{flex:1 1 240px;font-size:12px;line-height:1.45}
#fb-home .fc-sr-only{position:absolute;width:1px;height:1px;padding:0;margin:-1px;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap;border:0}
#fb-home #sec-articles{margin:0 0 10px;padding:0;border:0;background:transparent;box-shadow:none}
#fb-home .lead-story{display:grid;grid-template-columns:1.25fr 1fr;overflow:hidden;border:1px solid var(--line);border-radius:var(--radius);background:var(--surface);color:inherit;text-decoration:none;box-shadow:0 7px 22px rgba(17,38,64,.09)}
#fb-home .lead-photo{display:block;width:100%;height:100%;min-height:265px;max-height:360px;object-fit:cover;background:#112640}
#fb-home .lead-body{display:flex;flex-direction:column;justify-content:center;align-items:flex-start;padding:24px;min-width:0;gap:12px}
#fb-home .lead-kicker{font-size:12px;font-weight:800;color:#246399}
#fb-home .lead-story h2{margin:0;font-size:clamp(22px,2.3vw,31px);font-weight:900;line-height:1.5;color:inherit;overflow-wrap:anywhere}
#fb-home .lead-story .read{font-size:13px;font-weight:800;color:#246399}
#fb-home .lead-story:hover h2{color:#246399}
#fb-home .news-ticker{margin:0 0 14px}
@media(max-width:700px){
 #header .header-widget p{flex-basis:100%;font-size:11px;line-height:1.45}
 #fb-home .lead-story{display:flex;flex-direction:column}
 #fb-home .lead-photo{height:auto;min-height:0;max-height:none;aspect-ratio:16/9}
 #fb-home .lead-body{padding:13px 15px 15px;gap:7px}
 #fb-home .lead-story h2{font-size:21px;line-height:1.5}
}
/* End Footballcia homepage layout v20 */
"""
FEATURED = '''    function renderFeatured(p) {
      var image = p.img ? h("img", { class: "lead-photo", src: p.img, alt: p.title, width: "1200", height: "675", loading: "eager", fetchpriority: "high", decoding: "async" }) : null;
      var body = h("div", { class: "lead-body" }, [
        h("span", { class: "lead-kicker", text: "الخبر الرئيسي" }),
        h("h2", { text: p.title }),
        h("span", { class: "read", text: "اقرأ الخبر كاملًا ←" })
      ]);
      return h("a", { class: "lead-story", href: p.url }, image ? [image, body] : [body]);
    }
'''


def apply_layout(text: str) -> str:
    if MARKER in text:
        return text
    old = """<b:includable id='description'>
    <p>
      <data:this.description/>
    </p>
  </b:includable>"""
    new = """<b:includable id='description'>
    <b:if cond='data:view.isHomepage'>
      <p>""" + DESCRIPTION + """</p>
    <b:else/>
      <p><data:this.description/></p>
    </b:if>
  </b:includable>"""
    assert text.count(old) == 1, "Header description changed upstream"
    text = text.replace(old, new, 1)
    start = text.index("<div id='fb-home'>")
    end = text.index("  <section class='match-strip-section", start)
    old_home = text[start:end]
    ticker = re.search(r"  <div class='news-ticker'[\s\S]*?\n  </div>", old_home).group(0)
    top = """<div id='fb-home'>
  <h1 class='fc-sr-only'>أخبار كرة القدم - عالم المستديرة</h1>
  <section class='sec' id='sec-articles' aria-label='الخبر الرئيسي'>
    <div id='fb-featured'><div class='empty'>جارٍ تحميل الخبر الرئيسي...</div></div>
  </section>
""" + ticker + "\n"
    text = text[:start] + top + text[end:]
    style_end = text.rindex("/*]]>*/</style>", 0, text.index("<div id='fb-home'>"))
    text = text[:style_end] + CSS + text[style_end:]
    text, n = re.subn(r'    function renderFeatured\(p\) \{[\s\S]*?(?=    function renderArticles)', FEATURED, text, count=1)
    assert n == 1
    old_box = '''          var box = h("div", { class: "imp-box" }, [renderFeatured(top[0])]);
          if (top.length > 1) box.appendChild(h("ul", { class: "imp-list" }, top.slice(1, 5).map(function (p) {
            return h("li", null, [h("a", { href: p.url, text: p.title })]);
          })));
          fill("fb-featured", box);'''
    new_box = '''          // Prefer a real photo for the lead; never invent or generate a news image.
          var lead = top.filter(function (p) { return !!p.img; })[0] || posts.filter(function (p) { return !!p.img; })[0] || top[0];
          fill("fb-featured", renderFeatured(lead));'''
    assert old_box in text
    text = text.replace(old_box, new_box, 1)
    # Larger native Blogger photo for the lead; ordinary cards keep the same source.
    text = text.replace('"/w640-h360-c/"', '"/w1200-h675-c/"').replace('"=w640-h360-c"', '"=w1200-h675-c"')
    return text.rstrip("\n") + "\n"


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("path", nargs="?", type=Path, default=TARGET)
    args = p.parse_args()
    args.path.write_text(apply_layout(args.path.read_text(encoding="utf-8")), encoding="utf-8")
