#!/usr/bin/env python3
"""Patch only the homepage live/results panel; never deploy or overwrite a theme.

Import apply_match_fallback(text) from a parent layout patch, or write a candidate:
  python3 tools/patch_home_matches.py themes/Footballcia_Theme.xml --output /tmp/home_matches_candidate.xml
"""
import argparse
from pathlib import Path
import re
import xml.etree.ElementTree as ET

JS_START = "    // HOME_MATCH_FALLBACK_V1_START"
JS_END = "    // HOME_MATCH_FALLBACK_V1_END"
CSS_START = "/* HOME_MATCH_FALLBACK_CSS_V1_START */"
CSS_END = "/* HOME_MATCH_FALLBACK_CSS_V1_END */"

HOME_MATCH_JS = r'''    // HOME_MATCH_FALLBACK_V1_START
    var homeMatchState = null;
    function homeInteger(value) {
      return typeof value === "number" && isFinite(value) && Math.floor(value) === value;
    }
    function latestHomeResults(today, days, now) {
      var candidates = Array.isArray(today) ? today.slice() : [];
      (Array.isArray(days) ? days : []).forEach(function (day) {
        if (day && Array.isArray(day.matches)) candidates = candidates.concat(day.matches);
      });
      var seen = Object.create(null), recent = [];
      now = typeof now === "number" ? now : Date.now();
      candidates.forEach(function (m) {
        if (!m || !isEligibleMatch(m) || !Object.prototype.hasOwnProperty.call(FIN, m.status)) return;
        if (m.id == null || String(m.id).trim() === "") return;
        if (!homeInteger(m.gh) || !homeInteger(m.ga) || m.gh < 0 || m.ga < 0) return;
        var kickoff = typeof m.time === "string" ? Date.parse(m.time) : NaN;
        if (!isFinite(kickoff) || kickoff > now) return;
        var key = String(m.id);
        if (seen[key]) return;
        seen[key] = true;
        recent.push({ match: m, kickoff: kickoff, key: key });
      });
      recent.sort(function (a, b) { return b.kickoff - a.kickoff || a.key.localeCompare(b.key); });
      return recent.slice(0, 5).map(function (item) { return item.match; });
    }
    function homeStandings() {
      var lg = TABLES && Array.isArray(TABLES.leagues) && TABLES.leagues[curLg || 0];
      if (!lg || !Array.isArray(lg.table)) return null;
      var rows = lg.table.filter(function (r) {
        return r && typeof r.t === "string" && r.t.trim() && homeInteger(r.r) && r.r > 0 &&
          homeInteger(r.p) && r.p >= 0 && homeInteger(r.pts);
      }).slice().sort(function (a, b) { return a.r - b.r; }).slice(0, 5);
      return rows.length ? { league: lg, rows: rows } : null;
    }
    function homeResultsList(matches) {
      return h("div", { class: "card home-result-list" }, matches.map(function (m) {
        var row = matchRow(m);
        row.appendChild(h("small", { class: "home-result-meta", text: leagueAr(m.league || "") + " • " + fmtStamp(m.time) }));
        // Keep one searchable league per result without regrouping the kickoff order.
        return h("div", { class: "league" }, [row]);
      }));
    }
    function homeStandingsTable(data) {
      var head = h("tr", null, ["#", "الفريق", "لعب", "نقاط"].map(function (text, i) {
        return h("th", { class: i === 1 ? "tm" : null, scope: "col", text: text });
      }));
      return h("div", { class: "league card home-mini-table" }, [
        h("table", { class: "st-table" }, [
          h("caption", { text: data.league.name || "ترتيب الدوري" }),
          h("thead", null, [head]),
          h("tbody", null, data.rows.map(function (r) {
            return h("tr", null, [
              h("td", { text: String(r.r) }),
              h("td", { class: "tm" }, [h("span", null, [logoImg(r.l), h("span", { text: tn(r.t) })])]),
              h("td", { text: String(r.p) }), h("td", { class: "pts", text: String(r.pts) })
            ]);
          }))
        ]),
        h("a", { class: "home-panel-link", href: "#sec-standings", text: "عرض ترتيب الدوريات كاملًا ←" })
      ]);
    }
    function paintHomeMatches() {
      if (!homeMatchState) return;
      var live = homeMatchState.live, recent = homeMatchState.recent;
      var standings = !live.length && !recent.length ? homeStandings() : null;
      var title = live.length ? "مباشر الآن" : (recent.length ? "آخر النتائج" : (standings ? "ترتيب الدوريات" : "جدول مباريات اليوم"));
      var section = document.getElementById("sec-live");
      if (section) {
        section.classList.toggle("is-compact", !live.length);
        var heading = section.querySelector("h2");
        if (heading) heading.textContent = title;
      }
      var pill = document.getElementById("fb-pill");
      if (pill) {
        pill.replaceChildren();
        pill.className = "pill" + (live.length ? " live" : "");
        if (live.length) pill.appendChild(h("i", { class: "dot" }));
        pill.appendChild(document.createTextNode(live.length ? live.length + " مباراة جارية الآن" : title));
      }
      fill("fb-live", live.length ? leagues(live) : (recent.length ? homeResultsList(recent) :
        (standings ? homeStandingsTable(standings) : h("a", {
          class: "home-panel-link home-schedule-link", href: "https://www.fottballcia.com/p/matches-today.html",
          text: "تابع مواعيد المباريات ونتائجها في جدول اليوم ←"
        }))));
    }
    function renderHomeMatches(live, today, days) {
      homeMatchState = { live: live, recent: latestHomeResults(today, days) };
      paintHomeMatches();
    }
    // HOME_MATCH_FALLBACK_V1_END
'''

HOME_MATCH_CSS = '''/* HOME_MATCH_FALLBACK_CSS_V1_START */
#fb-home #sec-live.is-compact{margin-top:14px;min-height:0}
#fb-home #sec-live.is-compact .sec-head{margin-bottom:7px}
#fb-home #sec-live.is-compact .sec-head h2{font-size:17px}
#fb-home #sec-live.is-compact .league{margin-top:0}
#fb-home #sec-live.is-compact .home-result-list>.league+.league{border-top:1px solid var(--line)}
#fb-home #sec-live.is-compact .match{padding:5px 9px;gap:2px 6px;grid-template-columns:minmax(0,1fr) 68px minmax(0,1fr)}
#fb-home #sec-live.is-compact .tname{font-size:13px}
#fb-home #sec-live.is-compact .logo,#fb-home #sec-live.is-compact .logo-ph{width:22px;height:22px}
#fb-home #sec-live.is-compact .score{font-size:18px}
#fb-home #sec-live.is-compact .mid small{font-size:10px;margin-top:1px}
#fb-home #sec-live.is-compact .tv,#fb-home #sec-live.is-compact .evs{display:none}
#fb-home #sec-live.is-compact .home-result-meta{grid-column:1/-1;text-align:center;color:var(--muted);font-size:10px;line-height:1.3}
#fb-home #sec-live.is-compact .home-mini-table{padding:5px 10px}
#fb-home #sec-live.is-compact .st-table caption{text-align:right;font-weight:800;font-size:12px;color:var(--muted);padding:2px 0 5px}
#fb-home #sec-live.is-compact .st-table td{padding:4px}
#fb-home #sec-live.is-compact .home-panel-link{display:block;padding:7px 3px;font-size:12px;font-weight:700;color:var(--text)}
#fb-home #sec-live.is-compact .home-schedule-link{padding:9px 12px;border:1px solid var(--line);border-radius:10px;background:var(--surface)}
#fb-home #sec-live.is-compact .home-panel-link:hover{text-decoration:underline}
@media(max-width:380px){#fb-home #sec-live.is-compact .tname{font-size:11.5px}#fb-home #sec-live.is-compact .match{padding:5px 6px;grid-template-columns:minmax(0,1fr) 54px minmax(0,1fr)}}
/* HOME_MATCH_FALLBACK_CSS_V1_END */
'''

OLD_PANEL = '''        var pill = document.getElementById("fb-pill");
        if (pill) {
          pill.replaceChildren();
          pill.className = "pill" + (live.length ? " live" : "");
          if (live.length) pill.appendChild(h("i", { class: "dot" }));
          pill.appendChild(document.createTextNode(live.length ? live.length + " مباراة جارية الآن" : "لا توجد مباريات جارية الآن"));
        }
        fill("fb-live", live.length ? leagues(live) : empty("لا توجد مباريات جارية في البطولات التي تتابعها الآن."));'''
NEW_PANEL = '''        renderHomeMatches(live, today, days);'''
OLD_LIVE = '''        var live = ((r[0] && r[0].matches) || []).filter(isEligibleMatch);'''
NEW_LIVE = '''        var live = ((r[0] && r[0].matches) || []).filter(function (m) { return m && isEligibleMatch(m) && Object.prototype.hasOwnProperty.call(LIVE, m.status); });'''
OLD_TABLE = '''    function renderTables() {
      if (!TABLES || !TABLES.leagues.length) return;
      renderTabs();'''
NEW_TABLE = '''    function renderTables() {
      if (!TABLES || !TABLES.leagues.length) return;
      // Repaint from cached fixtures when standings arrive or the active league changes.
      if (homeMatchState && !homeMatchState.live.length) { paintHomeMatches(); applySearch(); }
      renderTabs();'''


def _replace_once(text: str, old: str, new: str, label: str) -> str:
    if text.count(new) == 1:
        return text
    # Blogger exports may add blank lines between otherwise identical statements.
    pattern = r"\n(?:[ \t]*\n)*".join(re.escape(line) for line in old.split("\n"))
    if len(list(re.finditer(pattern, text))) != 1:
        raise ValueError(f"Expected one {label}; refusing an ambiguous theme patch")
    return re.sub(pattern, lambda _: new, text, count=1)


def _marked_block(text: str, start: str, end: str, content: str) -> tuple[str, bool]:
    if start not in text and end not in text:
        return text, False
    if text.count(start) != 1 or text.count(end) != 1:
        raise ValueError(f"Incomplete or repeated patch marker: {start}")
    pattern = re.escape(start) + r"[\s\S]*?" + re.escape(end) + r"\n?"
    return re.sub(pattern, lambda _: content, text, count=1), True


def apply_match_fallback(text: str) -> str:
    """Return idempotently patched XML, preserving header, logo and all other panels.

    No I/O, API calls or deployment. Fail closed when the expected renderer has
    changed rather than silently patching an unrelated script or stylesheet.
    """
    text = _replace_once(text, OLD_PANEL, NEW_PANEL, "homepage live panel")
    text = _replace_once(text, OLD_LIVE, NEW_LIVE, "live status filter")
    text = _replace_once(text, OLD_TABLE, NEW_TABLE, "standings renderer")
    text, found = _marked_block(text, JS_START, JS_END, HOME_MATCH_JS)
    if not found:
        anchor = "    var TABLES = null, curLg = 0, stFull = false;"
        if text.count(anchor) != 1:
            raise ValueError("Expected one homepage TABLES declaration")
        text = text.replace(anchor, HOME_MATCH_JS + anchor, 1)
    text, found = _marked_block(text, CSS_START, CSS_END, HOME_MATCH_CSS)
    if not found:
        css_at = text.find("#fb-home{")
        if css_at < 0:
            raise ValueError("Homepage stylesheet not found")
        style_end = text.find("</style>", css_at)
        cdata_end = text.rfind("/*]]>*/", css_at, style_end)
        if style_end < 0 or cdata_end < 0:
            raise ValueError("Homepage stylesheet CDATA close not found")
        text = text[:cdata_end] + HOME_MATCH_CSS + text[cdata_end:]
    ET.fromstring(text)
    return text


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--output", required=True, type=Path, help="Separate candidate XML, never the canonical theme")
    args = parser.parse_args()
    canonical = Path(__file__).resolve().parents[1] / "themes" / "Footballcia_Theme.xml"
    if args.output.resolve() in {args.source.resolve(), canonical.resolve()}:
        parser.error("Use a separate candidate output; this tool does not overwrite source/canonical themes")
    result = apply_match_fallback(args.source.read_text(encoding="utf-8"))
    args.output.write_text(result, encoding="utf-8")
    print(args.output)


if __name__ == "__main__":
    main()
