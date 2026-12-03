"""Owner-authorized v25 display eligibility; real JS, offline, no Blogger writes.

Provider IDs/names below were verified against the official catalog downloaded
by run 46931189268. Display eligibility never asserts a competition is active.
"""
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import unittest
import xml.etree.ElementTree as ET

from test_home_match_fallback import DOM
from test_theme_brand_name import prior_identity_baseline

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "themes/Footballcia_Theme.xml").read_text(encoding="utf-8")
MATCH = (ROOT / "match.js").read_text(encoding="utf-8")
NODE = shutil.which("node")
COMPETITIONS = [
    (233, "Egypt - Premier League", "الدوري المصري الممتاز"),
    (12, "World - CAF Champions League", "دوري أبطال أفريقيا"),
    (20, "World - CAF Confederation Cup", "كأس الكونفدرالية الأفريقية"),
    (6, "World - Africa Cup of Nations", "كأس أمم أفريقيا"),
    (29, "World - World Cup - Qualification Africa", "تصفيات كأس العالم - أفريقيا"),
    (533, "World - CAF Super Cup", "كأس السوبر الأفريقي"),
    (36, "World - Africa Cup of Nations - Qualification", "تصفيات كأس أمم أفريقيا"),
    (19, "World - African Nations Championship", "بطولة أمم أفريقيا للمحليين"),
    (1163, "World - African Nations Championship - Qualification", "تصفيات بطولة أمم أفريقيا للمحليين"),
    (1043, "World - African Football League", "الدوري الأفريقي لكرة القدم"),
]
# Computed from the untouched owner-approved v24, BEFORE source edits, masking
# ONLY the two mapping declarations. This protects all design/header/widgets,
# URLs, calendar, GOAL behavior, timers and all other executable code byte-for-byte.
V24_OUTSIDE_COMPETITION_MAPS_SHA256 = "57834c0f65e936bee4dc59f9675e801aaacdeeb27ea9a3935f7f3a65c4360b1b"


def declaration(name, source=SOURCE, indent="    "):
    pattern = r"^" + indent + r"var " + re.escape(name) + r" = (?:[^\n]*;$|\{\n[\s\S]*?^" + indent + r"};)"
    match = re.search(pattern, source, re.M)
    if not match:
        raise AssertionError("Missing declaration: " + name)
    return match.group()


def function(name, source=SOURCE, indent="    "):
    pattern = (r"^" + indent + r"function " + re.escape(name)
               + r"\([^\n]*\) \{(?:[^\n]*\}$|\n[\s\S]*?^" + indent + r"\})")
    match = re.search(pattern, source, re.M)
    if not match:
        raise AssertionError("Missing function: " + name)
    return match.group()


VARIABLES = ("LIVE", "FIN", "LABEL", "COUNTRIES", "LEAGUES", "LEAGUE_WORDS", "TEAMS", "PRIO", "MAIN_LEAGUES", "HALF_END")
FUNCTIONS = ("h", "safeUrl", "tn", "logoImg", "leagueAr", "rank", "isYouthOrWomen", "isMainCompetition",
             "isEligibleMatch", "anchorClock", "liveMinute", "statusLabel", "matchRow", "leagues", "fill",
             "empty", "applySearch", "showToday", "ymdOf", "dayOffset", "dayLabel", "dayShort", "hijri",
             "fmtDay", "buildDayBar", "selectDay")
HARNESS = DOM + "\n" + "\n".join(declaration(n) for n in VARIABLES)
HARNESS += "\n" + "\n".join(function(n) for n in FUNCTIONS)
HARNESS += r'''
var DAY_BACK = 3, DAY_AHEAD = 7, selDay = null, dayToken = 0;
element("fb-day", "div", ids["sec-day"]);
element("fb-day-title", "h2", ids["sec-day"]);
const competitions = ''' + json.dumps(COMPETITIONS, ensure_ascii=False) + r''';
function selectedIds() { return ids["fb-day"].querySelectorAll(".match").map(n => n.getAttribute("data-match-id")); }
'''


class DisplayPreservationTests(unittest.TestCase):
    def test_xml_valid_and_every_byte_outside_authorized_maps_unchanged(self):
        tree = ET.fromstring(SOURCE)
        self.assertEqual(tree.tag, "{http://www.w3.org/1999/xhtml}html")
        masked = prior_identity_baseline(SOURCE)
        for name in ("LEAGUES", "MAIN_LEAGUES"):
            masked = masked.replace(declaration(name), "    var " + name + " = /* authorized v25 competition mapping */;", 1)
        self.assertEqual(hashlib.sha256(masked.encode()).hexdigest(), V24_OUTSIDE_COMPETITION_MAPS_SHA256)


@unittest.skipUnless(NODE, "Node.js required for offline display runtime regressions")
class EgyptAfricaDisplayRuntimeTests(unittest.TestCase):
    def run_js(self, code, harness=HARNESS):
        script = harness + "\n(async function () {\n" + code + "\n})().catch(e => { console.error(e); process.exitCode = 1; });\n"
        result = subprocess.run([NODE], input=script, text=True, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_all_exact_senior_competitions_are_main_and_have_full_arabic_labels(self):
        self.run_js(r'''
        for (const [league_id, league, label] of competitions) {
          assert.equal(isMainCompetition(league), true, league);
          assert.equal(isEligibleMatch(fixture(100, {league, league_id})), true, league);
          assert.equal(leagueAr(league), label, league);
          assert.equal(MAIN_LEAGUES[league.toLowerCase()], 1, league);
        }
        assert.equal(isMainCompetition("  World   – CAF Confederation Cup  "), true);
        assert.equal(isMainCompetition("World - Africa Cup of Nations Qualification"), true);
        assert.equal(leagueAr("World - Africa Cup of Nations Qualification"), "تصفيات كأس أمم أفريقيا");
        ''')

    def test_selected_date_renders_al_ahly_asc_kara_group_fixture(self):
        self.run_js(r'''
        const match = fixture(22220, {league:"World - CAF Confederation Cup", league_id:20,
          home:"Al Ahly", away:"ASC Kara", status:"NS", gh:null, ga:null,
          round:"Group Stage - 1", time:"2026-12-02T18:00:00Z"});
        const original = JSON.stringify(match), paths = [];
        global.safe = path => { paths.push(path); return Promise.resolve({date:"2026-12-02", matches:[match]}); };
        selectDay("2026-12-02");
        await new Promise(resolve => setImmediate(resolve));
        assert.deepEqual(paths, ["data/days/2026-12-02.json"]);
        assert.deepEqual(selectedIds(), ["22220"]);
        assert.equal(ids["fb-day"].querySelector(".league-name").textContent,"كأس الكونفدرالية الأفريقية");
        assert(ids["fb-day"].textContent.includes("الأهلي المصري"));
        assert(ids["fb-day"].textContent.includes("ASC Kara"));
        assert.equal(matchStore["22220"].away,"ASC Kara");
        assert.equal(JSON.stringify(match), original);
        assert.equal(ids["sec-day"].hidden,false);
        assert.equal(ids["sec-live"].hidden,true);
        assert.equal(ids["fb-day"].querySelector(".match").getAttribute("role"),"button");
        ''')

    def test_selected_date_includes_all_senior_rounds_without_reporter_importance_gate(self):
        self.run_js(r'''
        const matches = competitions.flatMap(([league_id, league], i) =>
          ["Qualifying Round", "Group Stage - 1", "Regular Season - 3", "Final"].map((round, r) =>
            fixture(1000 + i*10 + r, {league_id,league,round,home:"Club A",away:"Club B",status:"NS",gh:null,ga:null})));
        global.safe = () => Promise.resolve({matches});
        selectDay("2026-12-02");
        await new Promise(resolve => setImmediate(resolve));
        assert.equal(selectedIds().length,competitions.length * 4);
        assert.equal(ids["fb-day"].querySelectorAll(".league-name").length,competitions.length);
        ''')

    def test_women_and_youth_still_excluded_from_every_new_competition(self):
        self.run_js(r'''
        for (const [,league] of competitions) {
          for (const marker of ["Women", "W", "Ladies", "Female", "U17", "U-20", "U 23", "Under 21", "Youth", "سيدات", "تحت ٢٠"]) {
            assert.equal(isEligibleMatch(fixture(1,{league,home:"Club " + marker})),false,league + " / " + marker);
            assert.equal(isEligibleMatch(fixture(1,{league,away:"Club " + marker})),false,league + " / " + marker);
            assert.equal(isEligibleMatch(fixture(1,{league:league + " " + marker})),false,league + " / " + marker);
          }
        }
        assert.equal(isEligibleMatch(fixture(1,{league:"World - CAF Women's Champions League"})),false);
        assert.equal(isEligibleMatch(fixture(1,{league:"World - Africa Cup of Nations U20"})),false);
        ''')

    def test_unrelated_domestic_and_club_competitions_remain_excluded(self):
        self.run_js(r'''
        for (const league of ["Egypt - Second League", "Egypt - Cup", "Egypt - League Cup", "Togo - Championnat National",
          "South-Africa - Premier Soccer League", "Nigeria - NPFL", "World - CAF Youth League",
          "World - CAF Invitational Cup", "World - Friendlies Clubs", "Brazil - Kings Cup",
          "World - CONCACAF Champions League", "World - CAFA Nations Cup", "World - All Africa Games"]) {
          assert.equal(isEligibleMatch(fixture(1,{league})),false,league);
        }
        for (const league of ["Saudi-Arabia - Pro League", "England - Premier League", "World - UEFA Champions League",
          "World - AFC Champions League Elite", "World - UEFA Europa League", "Morocco - Botola Pro"]) {
          assert.equal(isEligibleMatch(fixture(1,{league})),true,league);
        }
        ''')

    def test_selected_date_filters_women_youth_unrelated_but_keeps_confederation_fixture(self):
        self.run_js(r'''
        const league = "World - CAF Confederation Cup";
        global.safe = () => Promise.resolve({matches:[
          fixture(1,{league,home:"Al Ahly",away:"ASC Kara"}), fixture(2,{league,home:"Al Ahly Women"}),
          fixture(3,{league,away:"ASC Kara U20"}), fixture(4,{league:"Togo - Championnat National"})]});
        selectDay("2026-12-02");
        await new Promise(resolve => setImmediate(resolve));
        assert.deepEqual(selectedIds(),["1"]);
        ''')

    def test_selected_date_does_not_invent_a_missing_fixture(self):
        self.run_js(r'''
        global.safe = () => Promise.resolve({matches:[]});
        selectDay("2026-12-02");
        await new Promise(resolve => setImmediate(resolve));
        assert.deepEqual(selectedIds(),[]);
        assert(ids["fb-day"].textContent.includes("لا توجد مباريات"));
        global.safe = () => Promise.resolve(null);
        selectDay("2026-12-03");
        await new Promise(resolve => setImmediate(resolve));
        assert.deepEqual(selectedIds(),[]);
        assert(ids["fb-day"].textContent.includes("غير متاحة"));
        ''')

    def test_match_center_verified_ids_exact_name_fallback_and_unrelated_names(self):
        harness = 'const assert = require("node:assert/strict");\nvar names = {};\n'
        harness += declaration("LG", MATCH, "  ") + "\n" + declaration("LG_NAMES", MATCH, "  ")
        harness += "\n" + function("lgName", MATCH, "  ")
        harness += "\nconst competitions = " + json.dumps(COMPETITIONS, ensure_ascii=False) + ";\n"
        self.run_js(r'''
        for (const [id, full, label] of competitions) {
          const name = full.slice(full.indexOf(" - ") + 3);
          if (id !== null) assert.equal(lgName({league:{id,name}}),label,String(id));
          if (id !== 233) assert.equal(lgName({league:{id:0,name}}),label,name);
        }
        for (const id of [16,22,31,538,922,953,973,1008,1015,1072,1164]) {
          assert.equal(LG[id],undefined,"Must not add unrelated/youth/women ID " + id);
        }
        assert.equal(LG_NAMES["CONCACAF Champions League"],undefined);
        assert.equal(lgName({league:{id:39,name:"Premier League"}}),"الدوري الإنجليزي الممتاز");
        assert.equal(lgName({league:{id:0,name:"Premier League"}}),"Premier League");
        names["Unlisted Competition"] = "ترجمة المصدر";
        assert.equal(lgName({league:{id:0,name:"Unlisted Competition"}}),"ترجمة المصدر");
        assert.equal(lgName({league:{id:0,name:"Untranslated Competition"}}),"Untranslated Competition");
        ''', harness=harness)


if __name__ == "__main__":
    unittest.main()
