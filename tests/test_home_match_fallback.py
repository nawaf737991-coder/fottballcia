"""Offline regressions for the extracted homepage JavaScript; no API or publishing."""
from pathlib import Path
import re
import shutil
import subprocess
import sys
import unittest
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.patch_home_matches import (  # noqa: E402
    CSS_END, CSS_START, HOME_MATCH_JS, JS_END, JS_START, apply_match_fallback,
)

SOURCE = (ROOT / "themes" / "Footballcia_Theme.xml").read_text(encoding="utf-8")
PATCHED = apply_match_fallback(SOURCE)
NODE = shutil.which("node")


def function(name):
    """Extract an actual top-level homepage function, not a reimplementation."""
    match = re.search(r"^    function " + re.escape(name) + r"\([^\n]*\) \{[\s\S]*?^    }", PATCHED, re.M)
    if not match:
        raise AssertionError("Missing homepage function: " + name)
    return match.group(0)


def declaration(name):
    match = re.search(r"^    var " + re.escape(name) + r" = (?:\{[\s\S]*?^    };|[^\n]*;)", PATCHED, re.M)
    if not match:
        raise AssertionError("Missing homepage declaration: " + name)
    return match.group(0)


DOM = r'''
const assert = require("node:assert/strict");
class Element {
  constructor(tag, text = "") { this.tagName = tag; this._text = text; this.children = []; this.attrs = {}; this.style = {}; this.className = ""; this.hidden = false; this.value = ""; }
  appendChild(node) { this.children.push(node); return node; }
  addEventListener() {}
  replaceChildren(...nodes) { this._text = ""; this.children = nodes; }
  setAttribute(key, value) { this.attrs[key] = String(value); }
  getAttribute(key) { return this.attrs[key] === undefined ? null : this.attrs[key]; }
  get textContent() { return this._text + this.children.map(n => n.textContent).join(""); }
  set textContent(value) { this._text = String(value); this.children = []; }
  get innerText() { return this.textContent; }
  get childNodes() { return this.children; }
  get classList() {
    return { toggle: (value, on) => {
      const list = new Set(this.className.split(/\s+/).filter(Boolean));
      if (on) list.add(value); else list.delete(value);
      this.className = [...list].join(" ");
    }, contains: value => this.className.split(/\s+/).includes(value) };
  }
  querySelectorAll(selector) {
    const out = [];
    function matches(n) {
      if (selector[0] === ".") return n.className.split(/\s+/).includes(selector.slice(1));
      if (selector[0] === "[") return n.getAttribute(selector.slice(1, -1)) !== null;
      return n.tagName === selector;
    }
    function walk(n) { n.children.forEach(c => { if (matches(c)) out.push(c); walk(c); }); }
    walk(this); return out;
  }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
}
const ids = {};
function element(id, tag = "div", parent) { const n = ids[id] = new Element(tag); if (parent) parent.appendChild(n); return n; }
const box = element("fb-home");
const section = element("sec-live", "section", box);
section.appendChild(new Element("h2", "مباشر الآن"));
element("fb-live", "div", section);
element("fb-pill", "span", box);
element("fb-search", "input", box);
element("fb-filter-count", "span", box);
["sec-today", "sec-results", "sec-day"].forEach(id => element(id, "section", box));
const document = {
  createElement: tag => new Element(tag), createTextNode: text => new Element("#text", String(text)),
  getElementById: id => ids[id] || null,
  querySelectorAll: selector => box.querySelectorAll(selector.replace(/^#fb-home\s+/, ""))
};
const NOW = Date.parse("2026-12-01T21:00:00+03:00");
Date.now = () => NOW;
var TABLES = null, curLg = 0, stFull = false, rendering = false;
var matchStore = Object.create(null), lastScore = {}, clockAnchors = Object.create(null);
var FB = { timeZone: "Asia/Riyadh" }, TEAMS = {}, COUNTRIES = {};
function leagueAr(raw) { return raw; }
function rank(raw) { return raw.includes("Saudi") ? 0 : 1; }
function leagueTv() { return null; }
function fmtStamp(value) { return value; }
function fmtTime(value) { return value; }
function renderTabs() {}
function refreshOpenModal() {}
function decorateGoalCard(card) { return card; }
function observeGoalScores() {}
function paintGoalAlerts() {}
function renderMatchStrip() { return h("div"); }
function fmtDay(value) { return value; }
function newsGrid() { return h("div"); }
function fixture(id, values = {}) {
  return Object.assign({ id, league: "England - Premier League", home: "Arsenal", away: "Chelsea", gh: 2, ga: 0,
    status: "FT", time: "2026-12-01T16:00:00+03:00" }, values);
}
function matchIds() { return ids["fb-live"].querySelectorAll(".match").map(n => n.getAttribute("data-match-id")); }
'''

FUNCTIONS = [
    "h", "safeUrl", "tn", "logoImg", "isYouthOrWomen", "isMainCompetition", "isEligibleMatch",
    "anchorClock", "liveMinute", "statusLabel", "tickClocks", "matchRow", "leagues", "fill", "empty",
    "applySearch", "showToday", "renderTables", "render",
]
HARNESS = DOM + "\n" + "\n".join(declaration(n) for n in ("LIVE", "FIN", "LABEL", "MAIN_LEAGUES", "HALF_END"))
HARNESS += "\n" + "\n".join(function(n) for n in FUNCTIONS) + "\n" + HOME_MATCH_JS


class PatchTests(unittest.TestCase):
    def test_idempotent_and_xml_valid(self):
        self.assertEqual(PATCHED, apply_match_fallback(PATCHED))
        ET.fromstring(PATCHED)
        for marker in (JS_START, JS_END, CSS_START, CSS_END):
            self.assertEqual(PATCHED.count(marker), 1)

    def test_header_logo_and_other_behaviors_untouched(self):
        header = r"<b:widget\b[^>]*\bid=['\"]Header1['\"][\s\S]*?</b:widget>"
        self.assertEqual(re.search(header, SOURCE).group(), re.search(header, PATCHED).group())
        for name in ("matchRow", "leagues", "tickClocks", "applySearch", "showToday", "goMatch", "selectDay"):
            source_func = re.search(r"^    function " + name + r"\([^\n]*\) \{[\s\S]*?^    }", SOURCE, re.M).group()
            self.assertIn(source_func, PATCHED)
        self.assertNotIn("لا توجد مباريات جارية الآن", PATCHED)
        self.assertNotIn("لا توجد مباريات جارية في البطولات التي تتابعها الآن.", PATCHED)
        for expression in ('getJSON(', 'getLive()', 'getToday()', 'safe("data/tables.json")'):
            self.assertEqual(SOURCE.count(expression), PATCHED.count(expression))
        css = PATCHED.split(CSS_START)[1].split(CSS_END)[0]
        self.assertNotIn(".hero", css)
        self.assertNotIn("Header1", css)
        self.assertNotIn("min-height:250px", css)
        for line in css.splitlines():
            if line and not line.startswith("@media"):
                self.assertTrue(line.startswith("#fb-home #sec-live.is-compact"), line)

    def test_unknown_theme_refuses_ambiguous_patch(self):
        with self.assertRaises(ValueError):
            apply_match_fallback("<html/>")
        with self.assertRaises(ValueError):
            apply_match_fallback(PATCHED.replace(JS_END, ""))

    @unittest.skipUnless(NODE, "Node.js required")
    def test_whole_patched_homepage_javascript_parses(self):
        start = PATCHED.index('(function () {\n    "use strict";\n    var box = document.getElementById("fb-home");')
        script = PATCHED[start:PATCHED.index("//]]>", start)]
        result = subprocess.run([NODE, "--check"], input=script, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)


@unittest.skipUnless(NODE, "Node.js required")
class JavaScriptTests(unittest.TestCase):
    def run_js(self, code):
        script = HARNESS + "\n(async function () {\n" + code + "\n})().catch(e => { console.error(e); process.exitCode = 1; });\n"
        result = subprocess.run([NODE], input=script, text=True, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_only_finished_statuses_and_nonnegative_integer_goals(self):
        self.run_js(r'''
          const good = [fixture(1), fixture(2, {status:"AET"}), fixture(3, {status:"PEN", gh:0, ga:0})];
          const badStatuses = ["NS","TBD","1H","2H","HT","LIVE","PST","CANC","SUSP","ABD","AWD","WO","toString"];
          const bad = badStatuses.map((status, i) => fixture(10 + i, {status}));
          [null, undefined, "2", "", -1, 1.5, true, NaN, Infinity].forEach((gh, i) => bad.push(fixture(40+i, {gh})));
          bad.push(fixture(60, {ga:null}), fixture(61, {ga:-2}), fixture(62, {ga:"0"}));
          assert.deepEqual(latestHomeResults(good.concat(bad), [], NOW).map(m=>m.id).sort(), [1,2,3]);
        ''')

    def test_filters_women_youth_and_noneligible_competitions(self):
        self.run_js(r'''
          const bad = [fixture(1,{home:"Arsenal Women"}), fixture(2,{away:"Chelsea W"}),
            fixture(3,{league:"England - Women's Super League"}), fixture(4,{home:"فريق السيدات"}),
            fixture(5,{home:"Arsenal U21"}), fixture(6,{league:"Brazil - Kings Cup"})];
          assert.deepEqual(latestHomeResults(bad.concat(fixture(7)), [], NOW).map(m=>m.id), [7]);
        ''')

    def test_all_days_plus_today_deduplicated_by_id_and_capped_at_five(self):
        self.run_js(r'''
          const today = [fixture(10), fixture(11,{gh:null}), fixture("10", {gh:4})];
          const days = [{matches:[fixture(11), fixture(12)]}, {matches:[]},
            {matches:[fixture(13),fixture(14),fixture(15),fixture(16)]}, {matches:[fixture(10)]}];
          const before = JSON.stringify({today,days});
          const selected = latestHomeResults(today, days, NOW);
          assert.equal(selected.length, 5);
          assert.equal(new Set(selected.map(m=>String(m.id))).size, 5);
          assert.equal(selected.find(m=>m.id===10).gh, 2); // Valid today data has precedence.
          assert(selected.some(m=>m.id===11)); // Invalid duplicate did not reserve the ID.
          assert(selected.some(m=>m.id===14)); // Beyond the first two results.days.
          assert.equal(JSON.stringify({today,days}), before);
        ''')

    def test_actual_kickoff_sorting_ignores_day_order_and_league_priority(self):
        self.run_js(r'''
          const today = [fixture(1,{league:"Saudi-Arabia - Pro League",time:"2026-12-01T16:00:00+03:00"})];
          const days = [{date:"2099-01-01", matches:[fixture(2,{time:"2026-12-01T17:30:00Z"})]},
            {date:"2000-01-01",matches:[fixture(3,{time:"2026-12-01T19:00:00+03:00"})]}];
          assert.deepEqual(latestHomeResults(today,days,NOW).map(m=>m.id), [2,3,1]);
          renderHomeMatches([],today,days);
          assert.deepEqual(matchIds(), ["2","3","1"]); // Renderer must not regroup by league priority.
        ''')

    def test_future_unknown_kickoff_missing_id_and_unplayed_are_excluded(self):
        self.run_js(r'''
          const bad = [fixture(1,{time:"2026-12-02T01:00:00Z"}), fixture(2,{time:null}),
            fixture(3,{time:"unknown"}), fixture(4,{time:""}), fixture(null), fixture("  "),
            fixture(5,{status:"NS",gh:0,ga:0})];
          assert.deepEqual(latestHomeResults(bad, [{matches:[]}], NOW), []);
          assert.deepEqual(latestHomeResults(null, [null, {}, {matches:null}], NOW), []);
        ''')

    def test_latest_five_not_first_five(self):
        self.run_js(r'''
          const matches = Array.from({length:9}, (_,i)=>fixture(i+1,{time:`2026-12-01T${String(i+6).padStart(2,"0")}:00:00Z`}));
          assert.deepEqual(latestHomeResults(matches, [], NOW).map(m=>m.id), [9,8,7,6,5]);
        ''')

    def test_results_render_compact_with_existing_match_navigation_data(self):
        self.run_js(r'''
          renderHomeMatches([], [fixture(20)], []);
          assert(section.classList.contains("is-compact"));
          assert.equal(section.querySelector("h2").textContent,"آخر النتائج");
          assert.equal(ids["fb-pill"].textContent,"آخر النتائج");
          assert.deepEqual(matchIds(),["20"]);
          assert.equal(matchStore["20"].id,20);
          assert.equal(ids["fb-live"].querySelector(".match").getAttribute("role"),"button");
          assert(ids["fb-live"].textContent.includes("انتهت"));
          assert.equal(ids["fb-live"].querySelectorAll("[data-lm]").length,0);
        ''')

    def test_parent_layout_without_hero_pill_is_supported(self):
        self.run_js(r'''
          delete ids["fb-pill"];
          renderHomeMatches([], [fixture(1)], []);
          assert.equal(section.querySelector("h2").textContent,"آخر النتائج");
          renderHomeMatches([fixture(2,{status:"HT"})], [], []);
          assert.equal(section.querySelector("h2").textContent,"مباشر الآن");
          renderHomeMatches([], [], []);
          assert.equal(section.querySelector("h2").textContent,"جدول مباريات اليوم");
        ''')

    def test_empty_graceful_schedule_link_and_no_fake_rows(self):
        self.run_js(r'''
          renderHomeMatches([], [], []);
          assert.equal(section.querySelector("h2").textContent,"جدول مباريات اليوم");
          assert.equal(ids["fb-live"].querySelector("a").getAttribute("href"),"https://www.fottballcia.com/p/matches-today.html");
          assert.equal(ids["fb-live"].querySelectorAll("tr").length,0);
          assert.equal(ids["fb-live"].querySelectorAll(".empty").length,0);
          assert(!ids["fb-pill"].textContent.includes("لا توجد"));
          TABLES = {leagues:[{name:"الدوري الإنجليزي",table:[{r:1,t:"Arsenal",p:null,pts:20}]}]};
          paintHomeMatches();
          assert.equal(ids["fb-live"].querySelectorAll("tr").length,0);
        ''')

    def test_async_tables_repaint_top_five_and_follow_active_league(self):
        self.run_js(r'''
          renderHomeMatches([], [], []);
          assert.equal(ids["fb-live"].querySelectorAll("tbody").length,0);
          const rows = Array.from({length:8}, (_,i)=>({r:8-i,t:`Team ${8-i}`,p:10,pts:20-i}));
          TABLES = {leagues:[{name:"الدوري الإنجليزي",season:2026,table:rows},
            {name:"الدوري الإسباني",season:2026,table:[{r:1,t:"Barcelona",p:12,pts:30}]}]};
          renderTables(); // Same hook used by the existing async tables callback.
          let body = ids["fb-live"].querySelector("tbody");
          assert.equal(body.children.length,5);
          assert.deepEqual(body.children.map(row=>row.children[0].textContent),["1","2","3","4","5"]);
          assert.equal(section.querySelector("h2").textContent,"ترتيب الدوريات");
          assert(ids["fb-live"].textContent.includes("الدوري الإنجليزي"));
          curLg = 1; renderTables();
          assert(ids["fb-live"].textContent.includes("Barcelona"));
          assert(!ids["fb-live"].textContent.includes("Team 1"));
          renderHomeMatches([], [fixture(33)], []); renderTables();
          assert.deepEqual(matchIds(),["33"]); // Standings must never replace actual results.
        ''')

    def test_live_normal_then_compact_then_live_preserves_clocks(self):
        self.run_js(r'''
          const live = fixture(40,{status:"2H",minute:63,gh:1,ga:1});
          anchorClock(live); renderHomeMatches([live],[],[]);
          assert(!section.classList.contains("is-compact"));
          assert.equal(section.querySelector("h2").textContent,"مباشر الآن");
          assert(ids["fb-pill"].className.includes("live"));
          assert(ids["fb-pill"].textContent.includes("1 مباراة جارية الآن"));
          assert(ids["fb-live"].querySelector(".match").className.includes("is-live"));
          assert.equal(ids["fb-live"].querySelector("[data-lm]").getAttribute("data-lm"),"40");
          live.minute = 64; anchorClock(live); tickClocks();
          assert.equal(ids["fb-live"].querySelector("[data-lm]").textContent,"64'");
          TABLES = {leagues:[{name:"الدوري",season:2026,table:[{r:1,t:"Team",p:1,pts:3}]}]};
          const before = ids["fb-live"].children[0]; renderTables();
          assert.equal(ids["fb-live"].children[0],before); // No live repaint on standings arrival.
          renderHomeMatches([], [fixture(40)], []);
          assert(section.classList.contains("is-compact"));
          renderHomeMatches([live],[],[]);
          assert(!section.classList.contains("is-compact"));
        ''')

    def test_search_and_calendar_visibility_survive_fallback_repaint(self):
        self.run_js(r'''
          renderHomeMatches([], [fixture(1),fixture(2,{home:"Liverpool",away:"Everton"})], []);
          ids["fb-search"].value = "Liverpool"; applySearch();
          let groups = ids["fb-live"].querySelectorAll(".league");
          assert.equal(groups[0].style.display,"none");
          assert.equal(groups[1].style.display,"");
          showToday(false); paintHomeMatches(); applySearch();
          assert.equal(section.hidden,true);
          assert.equal(ids["sec-day"].hidden,false);
          showToday(true);
          assert.equal(section.hidden,false);
          assert.equal(ids["sec-day"].hidden,true);
          renderHomeMatches([],[],[]);
          ids["fb-search"].value = "not present";
          TABLES = {leagues:[{name:"الدوري",season:2026,table:[{r:1,t:"Arsenal",p:10,pts:20}]}]};
          renderTables();
          assert.equal(ids["fb-live"].querySelector(".league").style.display,"none");
        ''')

    def test_render_filters_nonlive_endpoint_items_and_uses_all_results_days(self):
        self.run_js(r'''
          let endpoint = [fixture(1),fixture(2,{status:"NS"}),fixture(3,{status:"2H",minute:60})];
          global.getLive = () => Promise.resolve({matches:endpoint});
          global.getToday = () => Promise.resolve({matches:[fixture(10)]});
          global.safe = () => Promise.resolve({days:[{matches:[]},{matches:[]},{matches:[fixture(11,{time:"2026-12-01T17:00:00Z"})]}]});
          render(); await new Promise(resolve=>setImmediate(resolve));
          assert.deepEqual(matchIds(),["3"]);
          assert.equal(section.querySelector("h2").textContent,"مباشر الآن");
          endpoint = [fixture(1),fixture(2,{status:"NS"})];
          render(); await new Promise(resolve=>setImmediate(resolve));
          assert.deepEqual(matchIds(),["11","10"]);
          assert.equal(section.querySelector("h2").textContent,"آخر النتائج");
        ''')


if __name__ == "__main__":
    unittest.main()
