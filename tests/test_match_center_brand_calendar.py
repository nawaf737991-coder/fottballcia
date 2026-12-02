"""Offline Node regressions for match.js branding and Gregorian Saudi dates."""
from pathlib import Path
import re
import shutil
import subprocess
import unittest


SOURCE = (Path(__file__).resolve().parents[1] / "match.js").read_text(encoding="utf-8")
NODE = shutil.which("node")


def function(name):
    match = re.search(r"^  function " + re.escape(name) + r"\([^\n]*\) \{\n.*?^  }$",
                      SOURCE, re.M | re.S)
    if not match:
        raise AssertionError("Missing match.js function: " + name)
    return match.group()


CALENDAR = r'''
const NativeDateTimeFormat = Intl.DateTimeFormat;
let requested, resolved, parts;
Intl.DateTimeFormat = function (locale, options) {
  requested = {locale, options};
  const formatter = new NativeDateTimeFormat(locale, options);
  resolved = formatter.resolvedOptions();
  return {format(date) {
    parts = Object.fromEntries(formatter.formatToParts(date).map(p => [p.type, p.value]));
    return formatter.format(date);
  }};
};
'''

RENDER = r'''
var embedded = false, names = {}, tweets = [], tab = "sum", DISQUS = "";
var data = {home: {name: "Home Team"}, away: {name: "Away Team"}};
var root = {innerHTML: "", querySelectorAll() { return []; }};
var document = {title: "Existing host title"}, window = {};
function head() { return "header"; }
function summary() { return "summary"; }
function links() { return "links"; }
function discuss() { return ""; }
function syncGoalAlert() {}
function updateMatchClock() {}
'''


@unittest.skipUnless(NODE, "Node.js required for offline match-center regressions")
class MatchCenterBrandCalendarTests(unittest.TestCase):
    def run_js(self, code, render=False):
        script = '"use strict";\nconst assert = require("node:assert/strict");\n'
        script += (RENDER + function("render")) if render else (CALENDAR + function("fmtDate"))
        script += "\n" + code
        result = subprocess.run([NODE], input=script, text=True, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_explicit_gregorian_arabic_latin_digits_and_existing_format(self):
        self.run_js(r'''
        const text = fmtDate("2026-12-02T18:05:00Z");
        assert.equal(requested.options.calendar, "gregory");
        assert.match(requested.locale, /^ar-SA/);
        assert.equal(resolved.calendar, "gregory");
        assert.equal(resolved.numberingSystem, "latn");
        assert.equal(resolved.timeZone, "Asia/Riyadh");
        for (const [key, value] of Object.entries({weekday: "long", day: "numeric",
          month: "long", year: "numeric", hour: "2-digit", minute: "2-digit"})) {
          assert.equal(requested.options[key], value);
        }
        assert.match(parts.weekday, /[\u0600-\u06ff]/);
        assert.equal(parts.minute, "05");
        assert.match(text, /بتوقيت السعودية$/);
        assert(!/[\u0660-\u0669\u06f0-\u06f9]/.test(text));
        ''')

    def test_multiple_dates_have_gregorian_months_and_years_not_1448(self):
        self.run_js(r'''
        for (const [iso, day, month, year] of [
          ["2026-01-15T12:00:00Z", "15", "يناير", "2026"],
          ["2026-12-02T12:00:00Z", "2", "ديسمبر", "2026"],
          ["2027-07-10T12:00:00Z", "10", "يوليو", "2027"],
          ["2028-02-29T12:00:00Z", "29", "فبراير", "2028"]]) {
          const text = fmtDate(iso);
          assert.deepEqual([parts.day, parts.month, parts.year], [day, month, year]);
          assert(text.includes(year));
          assert(!text.includes("1448"));
        }
        ''')

    def test_saudi_midnight_changes_day_month_and_year_at_21_utc(self):
        self.run_js(r'''
        for (const [iso, day, month, year] of [
          ["2026-12-02T20:59:59Z", "2", "ديسمبر", "2026"],
          ["2026-12-02T21:00:00Z", "3", "ديسمبر", "2026"],
          ["2026-12-31T20:59:59Z", "31", "ديسمبر", "2026"],
          ["2026-12-31T21:00:00Z", "1", "يناير", "2027"],
          ["2028-02-29T20:59:59Z", "29", "فبراير", "2028"],
          ["2028-02-29T21:00:00Z", "1", "مارس", "2028"]]) {
          fmtDate(iso);
          assert.deepEqual([parts.day, parts.month, parts.year], [day, month, year]);
          assert.equal(parts.minute, iso.includes("20:59") ? "59" : "00");
          assert.equal(Number(parts.hour) % 12, iso.includes("20:59") ? 11 : 0);
        }
        ''')

    def test_invalid_date_still_returns_empty_string(self):
        self.run_js('assert.equal(fmtDate("not-a-date"), ""); assert.equal(fmtDate(""), "");')

    def test_match_center_source_comment_uses_footballcia(self):
        self.assertIn("مركز المباراة - Footballcia.", SOURCE.splitlines()[0])
        self.assertNotIn("عالم المستديرة", SOURCE)

    def test_standalone_render_title_uses_brand_and_preserves_team_names(self):
        self.run_js(r'''
        render();
        assert.equal(document.title, "Home Team × Away Team | مركز المباراة | Footballcia");
        names["Home Team"] = "الفريق المضيف";
        names["Away Team"] = "الفريق الضيف";
        render();
        assert.equal(document.title, "الفريق المضيف × الفريق الضيف | مركز المباراة | Footballcia");
        ''', render=True)

    def test_embedded_render_never_overwrites_host_title(self):
        self.run_js(r'''
        embedded = true;
        render();
        assert.equal(document.title, "Existing host title");
        assert(root.innerHTML.includes("mc-tabs"));
        ''', render=True)


if __name__ == "__main__":
    unittest.main()
