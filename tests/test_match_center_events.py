"""Offline match-center regressions using functions extracted from actual match.js.

Only selected function declarations run in Node: no page bootstrap, browser,
network, requests, real timers, or third-party JavaScript dependencies.
"""
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import shutil
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "match.js").read_text(encoding="utf-8")
NODE = shutil.which("node")


def function(name):
    """Extract a real IIFE-level declaration, including inline helper functions."""
    start = re.search(r"^  function " + re.escape(name) + r"\([^\n]*?\) \{", SOURCE, re.M)
    if not start:
        raise AssertionError("Missing match.js function: " + name)
    line_end = SOURCE.find("\n", start.start())
    first_line = SOURCE[start.start():line_end if line_end >= 0 else len(SOURCE)]
    if first_line.rstrip().endswith("}"):
        return first_line
    end = re.search(r"^  }[ \t]*$", SOURCE[start.end():], re.M)
    if not end:
        raise AssertionError("Missing end of match.js function: " + name)
    return SOURCE[start.start():start.end() + end.end()]


class Element:
    def __init__(self, tag="root", attrs=(), parent=None):
        self.tag = tag
        self.attrs = dict(attrs)
        self.parent = parent
        self.children = []

    @property
    def text(self):
        return "".join(child.text if isinstance(child, Element) else child for child in self.children)

    def has_class(self, name):
        return name in self.attrs.get("class", "").split()

    def descendants(self):
        for child in self.children:
            if isinstance(child, Element):
                yield child
                yield from child.descendants()

    def find_class(self, name):
        found = []
        for child in self.children:
            if isinstance(child, Element):
                if child.has_class(name):
                    found.append(child)
                found.extend(child.find_class(name))
        return found


class Markup(HTMLParser):
    """Parse returned HTML strings without launching or emulating a browser."""
    VOID = {"img", "br", "hr", "input", "meta", "link", "source", "wbr"}

    def __init__(self, markup):
        super().__init__(convert_charrefs=True)
        self.root = Element()
        self.current = self.root
        self.feed(markup)

    def handle_starttag(self, tag, attrs):
        node = Element(tag, attrs, self.current)
        self.current.children.append(node)
        if tag not in self.VOID:
            self.current = node

    def handle_startendtag(self, tag, attrs):
        self.current.children.append(Element(tag, attrs, self.current))

    def handle_endtag(self, tag):
        node = self.current
        while node.parent is not None:
            if node.tag == tag:
                self.current = node.parent
                return
            node = node.parent

    def handle_data(self, data):
        self.current.children.append(data)


def event(player="Home Scorer", team=101, kind="Goal", detail="Normal Goal", minute=12, **extra):
    return dict(p=player, team=team, type=kind, detail=detail, m=minute, **extra)


def fixture(events=None, **extra):
    value = {
        "id": 9001, "status": "2H", "elapsed": 68, "extra": None,
        "kickoff": "2026-12-01T18:00:00Z",
        "home": {"id": 101, "name": "Home Team", "logo": "home.png"},
        "away": {"id": 202, "name": "Away Team", "logo": "away.png"},
        "league": {"id": 39, "name": "Test League", "logo": "league.png", "round": "Regular Season - 5"},
        "goals": {"home": 2, "away": 1}, "events": events or [],
    }
    value.update(extra)
    return value


HARNESS = r'''
"use strict";
var names = {"Home Team": "الفريق المضيف", "Away Team": "الفريق الضيف"};
var tweets = [], videos = [], LG = {}, LG_NAMES = {}, REASON = [], TABLES = {};
var SITE = "https://example.invalid", DISQUS = "", embedded = true;
var data = null, tab = "sum", id = "9001";
var root = {innerHTML: "", querySelectorAll: function () { return []; }};
var window = {}, document = {title: ""};
function syncGoalAlert() {} // Live-update integration is tested separately.
function updateMatchClock() {}
globalThis.fetch = function () { throw new Error("Network access is forbidden in these tests"); };
'''

FUNCTIONS = (
    "esc", "ar", "lgName", "fmtDate", "statusOf", "isLive", "min", "isShootoutEvent", "icon",
    "evText", "eventSide", "teamEvents", "head", "summary", "reasonAr",
    "twBlock", "links", "discuss", "render",
)


@unittest.skipUnless(NODE, "Node.js required for offline JavaScript regressions")
class MatchCenterEventTests(unittest.TestCase):
    def js(self, expression, functions=FUNCTIONS, setup=""):
        script = HARNESS + "\n" + "\n".join(function(name) for name in functions)
        script += "\n" + setup + "\nconsole.log(JSON.stringify((" + expression + ")));\n"
        result = subprocess.run([NODE], input=script, text=True, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def call(self, name, d, *args):
        arguments = ", ".join(json.dumps(arg, ensure_ascii=False) for arg in (d, *args))
        return self.js(name + "(" + arguments + ")")

    def test_actual_complete_match_script_parses(self):
        result = subprocess.run([NODE, "--check"], input=SOURCE, text=True, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_event_side_accepts_known_numeric_and_string_ids(self):
        cases = []
        for home_id, away_id in [(101, 202), ("101", "202"), (101, "202")]:
            d = fixture()
            d["home"]["id"], d["away"]["id"] = home_id, away_id
            for team, expected in [(101, "home"), ("101", "home"), (202, "away"), ("202", "away")]:
                cases.append([d, event(team=team), expected])
        actual = self.js("cases.map(([d, e]) => eventSide(d, e))", ("eventSide",),
                         "const cases = " + json.dumps(cases) + ";")
        self.assertEqual(actual, [case[2] for case in cases])

    def test_event_side_unknown_null_and_missing_never_default_to_away(self):
        cases = [[fixture(), event(team=team)] for team in [None, "", 999, "unknown"]]
        missing = event()
        del missing["team"]
        cases.append([fixture(), missing])
        for invalid in [None, ""]:
            d = fixture()
            d["home"]["id"] = d["away"]["id"] = invalid
            cases.append([d, event(team=invalid)])
        d = fixture()
        del d["home"]["id"]
        del d["away"]["id"]
        cases.append([d, missing])
        actual = self.js("cases.map(([d, e]) => eventSide(d, e))", ("eventSide",),
                         "const cases = " + json.dumps(cases) + ";")
        self.assertEqual(actual, [""] * len(cases))

    def test_team_events_include_goals_penalties_and_every_card_detail_on_actor_side(self):
        events = [event("Home Goal", "101"), event("Away Penalty", "202", detail="Penalty", minute=22)]
        for i, detail in enumerate(["Yellow Card", "Red Card", "Second Yellow card", "Other Card"]):
            events.append(event("Home Card " + str(i), 101, "Card", detail, 30 + i))
            events.append(event("Away Card " + str(i), "202", "Card", detail, 40 + i))
        d = fixture(events)
        home, away = [self.call("teamEvents", d, side) for side in ["home", "away"]]
        self.assertIn("⚽", home)
        self.assertIn("⚽", away)
        self.assertIn("ركلة جزاء", Markup(away).root.text)
        for e in events:
            correct, other = (home, away) if str(e["team"]) == "101" else (away, home)
            self.assertIn(e["p"], correct)
            self.assertIn(str(e["m"]), Markup(correct).root.text)
            self.assertNotIn(e["p"], other)
        self.assertIn("🟨", home)
        self.assertIn("🟥", home)

    def test_team_events_exclude_missed_penalties_substitutions_var_and_unknown_teams(self):
        events = [event("Missed Player", detail="Missed Penalty"),
                  event("Subbed Player", kind="subst", detail="Substitution", a="Incoming Player"),
                  event("VAR Player", kind="Var", detail="Goal cancelled"),
                  event("Unknown Goal", team=999), event("Null Card", team=None, kind="Card")]
        d = fixture(events)
        for side in ["home", "away"]:
            text = Markup(self.call("teamEvents", d, side)).root.text
            for forbidden in ["Missed Player", "Subbed Player", "Incoming Player", "VAR Player", "Unknown Goal", "Null Card", "❌", "🔁", "📺"]:
                self.assertNotIn(forbidden, text)

    def test_own_goal_stays_with_actor_and_is_explicitly_labelled(self):
        for actor, side, other in [(101, "home", "away"), ("202", "away", "home")]:
            d = fixture([event("Own Goal Actor", actor, detail="Own Goal", minute=55)])
            html = self.call("teamEvents", d, side)
            self.assertIn("Own Goal Actor", html)
            self.assertIn("هدف عكسي", Markup(html).root.text)
            self.assertNotIn("Own Goal Actor", self.call("teamEvents", d, other))
            summary = Markup(self.call("summary", d)).root
            row = next(row for row in summary.find_class("mc-ev") if "Own Goal Actor" in row.text)
            self.assertIn("هدف عكسي", row.text)
            self.assertIn("Own Goal Actor", row.find_class("h" if side == "home" else "a")[0].text)
            self.assertNotIn("Own Goal Actor", row.find_class("a" if side == "home" else "h")[0].text)

    def test_second_yellow_uses_existing_red_icon(self):
        e = event("Second Yellow Player", kind="Card", detail="Second Yellow card")
        self.assertEqual(self.js("icon(" + json.dumps(e) + ")", ("icon",)), "🟥")
        for fn in ["teamEvents", "summary"]:
            html = self.call(fn, fixture([e]), "home") if fn == "teamEvents" else self.call(fn, fixture([e]))
            self.assertIn("🟥", html)
            self.assertNotIn("🟨", html)
            if fn == "summary":
                self.assertIn("إنذار ثانٍ وطرد", Markup(html).root.text)

    def test_player_and_assist_names_are_html_escaped_in_header_and_summary(self):
        attack = '<img src=x onerror="boom()"> & \'player\''
        assist = '<script>assist()</script>'
        d = fixture([event(attack, a=assist), event(attack, 202, "Card", "Yellow Card", 33)])
        for fn, args in [("teamEvents", ("home",)), ("teamEvents", ("away",)), ("head", ()), ("summary", ())]:
            html = self.call(fn, d, *args)
            self.assertNotIn(attack, html)
            self.assertNotIn("<script>", html)
            self.assertIn("&lt;img", html)
            self.assertIn("&amp;", html)
            self.assertIn(attack, Markup(html).root.text)
        translated = self.js("teamEvents(d, 'home')", setup="names['Raw Player'] = '<b>unsafe translation</b>'; const d = " + json.dumps(fixture([event("Raw Player")])) + ";")
        self.assertIn("&lt;b&gt;unsafe translation&lt;/b&gt;", translated)

    def test_missing_player_and_extra_time_do_not_emit_undefined_or_null(self):
        missing = event(None, x=3, minute=45)
        unnamed = event(kind="Card", detail="Yellow Card")
        del unnamed["p"]
        d = fixture([missing, unnamed])
        for html in [self.call("teamEvents", d, "home"), self.call("head", d), self.call("summary", d)]:
            self.assertNotIn("undefined", html)
            self.assertNotIn("null", html)
            self.assertIn("45+3", Markup(html).root.text)
        self.assertEqual(self.call("teamEvents", fixture(events=[]), "home"), "")
        without_events = fixture()
        del without_events["events"]
        self.assertEqual(self.call("teamEvents", without_events, "away"), "")

    def test_head_contains_correct_events_under_each_team(self):
        d = fixture([event("Home Header Goal"), event("Away Header Card", "202", "Card", "Red Card", 60)])
        teams = Markup(self.call("head", d)).root.find_class("mc-team")
        self.assertEqual(len(teams), 2)
        self.assertIn("الفريق المضيف", teams[0].text)
        self.assertIn("Home Header Goal", teams[0].text)
        self.assertNotIn("Away Header Card", teams[0].text)
        self.assertIn("الفريق الضيف", teams[1].text)
        self.assertIn("Away Header Card", teams[1].text)
        self.assertNotIn("Home Header Goal", teams[1].text)
        source = function("head")
        self.assertRegex(source, r'teamEvents\(d,\s*[\'"]home[\'"]\)')
        self.assertRegex(source, r'teamEvents\(d,\s*[\'"]away[\'"]\)')
        self.assertNotRegex(source, r'\bscorers\(')

    def test_asymmetric_header_scores_are_explicitly_bound_to_home_and_away(self):
        for home_goals, away_goals in [(1, 2), (3, 0), (12, 3), (0, 2)]:
            with self.subTest(home=home_goals, away=away_goals):
                d = fixture(goals={"home": home_goals, "away": away_goals})
                parsed = Markup(self.call("head", d)).root
                scores = parsed.find_class("mc-score")
                self.assertEqual(len(scores), 1)
                sides = [node for node in scores[0].descendants() if "data-score-side" in node.attrs]
                self.assertEqual([node.attrs["data-score-side"] for node in sides], ["home", "away"],
                                 "In the RTL grid, home must be the first/right score and away the last/left score")
                self.assertEqual([node.text.strip() for node in sides], [str(home_goals), str(away_goals)])
                self.assertTrue(all(node.tag == "span" for node in sides))
                teams = parsed.find_class("mc-team")
                self.assertEqual([node.attrs.get("data-team-side") for node in teams], ["home", "away"])

    def test_unstarted_or_incomplete_scores_show_vs_without_fake_team_numbers(self):
        cases = [fixture(goals=goals) for goals in [{}, {"home": None, "away": 2},
                 {"home": 1, "away": None}, {"home": 1}, {"away": 2}]]
        cases.extend(fixture(status=status, goals={"home": 0, "away": 0}) for status in ["NS", "TBD"])
        for d in cases:
            with self.subTest(status=d["status"], goals=d["goals"]):
                score = Markup(self.call("head", d)).root.find_class("mc-score")[0]
                self.assertEqual(score.text.strip(), "VS")
                self.assertFalse(any("data-score-side" in node.attrs for node in score.descendants()))

    def test_penalty_scores_keep_explicit_side_attribution(self):
        for home_penalties, away_penalties in [(4, 5), (5, 3)]:
            d = fixture(status="PEN", goals={"home": 1, "away": 1},
                        score={"penalty": {"home": home_penalties, "away": away_penalties}})
            parsed = Markup(self.call("head", d)).root
            candidates = [node for node in parsed.descendants() if "ركلات الترجيح:" in node.text]
            self.assertTrue(candidates, "Penalty shootout scores must remain visible")
            penalty_row = min(candidates, key=lambda node: len(node.text))
            sides = [node for node in penalty_row.descendants()
                     if "data-score-side" in node.attrs or "data-penalty-side" in node.attrs]
            self.assertEqual([node.attrs.get("data-penalty-side", node.attrs.get("data-score-side")) for node in sides],
                             ["home", "away"], "Penalty scores must be explicitly attributed, not an ambiguous bidi string")
            self.assertEqual([node.text.strip() for node in sides], [str(home_penalties), str(away_penalties)])

    def test_score_css_places_first_home_cell_on_right_without_ltr_mirroring(self):
        rules = re.findall(r'\.mc-score\{([^}]*)\}', SOURCE)
        self.assertTrue(rules, "Missing score layout CSS")
        declarations = ";".join(rules)
        directions = re.findall(r'(?:^|;)\s*direction\s*:\s*([^;]+)', declarations)
        self.assertTrue(directions, "Score layout must explicitly establish RTL ordering")
        self.assertEqual(directions[-1].strip(), "rtl")
        self.assertRegex(declarations, r'(?:^|;)\s*display\s*:\s*grid(?:;|$)')
        self.assertRegex(declarations, r'(?:^|;)\s*grid-template-columns\s*:\s*[^;]+')
        penalty_rules = ";".join(re.findall(r'\.mc-pen-score\{([^}]*)\}', SOURCE))
        self.assertRegex(penalty_rules, r'(?:^|;)\s*direction\s*:\s*rtl(?:;|$)')
        self.assertRegex(penalty_rules, r'(?:^|;)\s*display\s*:\s*inline-grid(?:;|$)')

    def test_summary_uses_explicit_side_labels_and_neutral_unknown_rows(self):
        d = fixture([event("Timeline Home", "101"), event("Timeline Away", "202", minute=20),
                     event("Timeline Unknown", 999, minute=25), event(None, None, "Card", "Yellow Card", 30)])
        parsed = Markup(self.call("summary", d)).root
        rows = parsed.find_class("mc-ev")
        for player, expected, wrong in [("Timeline Home", "h", "a"), ("Timeline Away", "a", "h")]:
            row = next(r for r in rows if player in r.text)
            self.assertIn(player, row.find_class(expected)[0].text)
            self.assertNotIn(player, row.find_class(wrong)[0].text)
        neutral = parsed.find_class("mc-ev-neutral")
        self.assertEqual(len(neutral), 2)
        self.assertTrue(any("Timeline Unknown" in row.text for row in neutral))
        for row in neutral:
            self.assertNotIn("undefined", row.text)
            self.assertNotIn("null", row.text)
            for away_cell in row.find_class("a"):
                self.assertNotIn("Timeline Unknown", away_cell.text)
        labels = [cell for cell in parsed.find_class("h") if "الفريق المضيف" in cell.text]
        self.assertTrue(labels, "Timeline must label the right/home column")
        self.assertTrue(any("الفريق الضيف" in cell.text for cell in labels[0].parent.find_class("a")),
                        "The same timeline header must label the left/away column")
        self.assertIn("eventSide(d, e)", function("summary"))

    def test_summary_and_render_no_longer_show_legend_or_final_footer(self):
        for status in ["2H", "FT", "NS"]:
            d = fixture([event()], status=status)
            summary = self.call("summary", d)
            rendered = self.js("(() => { data = d; render(); return root.innerHTML; })()",
                               setup="const d = " + json.dumps(d) + ";")
            for html in [summary, rendered]:
                self.assertNotIn("مفتاح الرموز", html)
            for footer in ["المباراة مباشرة: تتحدث الصفحة تلقائيًا", "المصدر: API-Football.", "جميع المواعيد بتوقيت السعودية."]:
                self.assertNotIn(footer, rendered)
            self.assertIn("mc-tabs", rendered)
            self.assertIn("مباريات اليوم", rendered)

    def test_live_thirty_second_and_not_started_five_minute_refresh_intervals(self):
        load = function("load")
        self.assertRegex(load, r'fetch\(SERVER\s*\+\s*"/match\.json\?id="\s*\+\s*id,\s*\{cache:\s*"no-store"\}\)')
        self.assertIn("return r.json()", load)
        self.assertIn("data = d", load)
        self.assertIn("lastOk = Date.now()", load)
        self.assertRegex(load, r'if\s*\(k\s*!==\s*lastKey\)\s*\{\s*lastKey\s*=\s*k;\s*render\(\);\s*\}')
        self.assertIn("clearInterval(timer)", load)
        self.assertRegex(load, r'if\s*\(isLive\(d\)\)\s*timer\s*=\s*setInterval\(function\s*\(\)\s*\{\s*if\s*\(!document\.hidden\)\s*load\(\)\.catch\(function\s*\(\)\s*\{\}\);\s*\},\s*30000\)')
        self.assertRegex(load, r'else if\s*\(d\.status\s*===\s*"NS"\)\s*timer\s*=\s*setInterval\(function\s*\(\)\s*\{\s*if\s*\(!document\.hidden\)\s*load\(\)\.catch\(function\s*\(\)\s*\{\}\);\s*\},\s*300000\)')
        states = ["1H", "2H", "HT", "ET", "BT", "P", "LIVE", "INT", "NS", "FT"]
        actual = self.js("states.map(status => isLive({status}))", ("isLive",), "const states = " + json.dumps(states) + ";")
        self.assertEqual(actual, [True] * 8 + [False, False])


if __name__ == "__main__":
    unittest.main()
