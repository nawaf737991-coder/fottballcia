"""Offline regression tests for the pure homepage goal-alert tracker."""
from pathlib import Path
import json
import shutil
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]
SOURCE_PATH = ROOT / "tools" / "goal_alert_tracker.js"
NODE = shutil.which("node")
HARNESS = r'''
"use strict";
var assert = require("assert");
var createGoalTracker = require(TRACKER_PATH);
var NOW = 1000000;
function fixture(id, gh, ga, status) {
    return {id: id, gh: gh, ga: ga, status: status || "1H"};
}
'''.replace("TRACKER_PATH", json.dumps(str(SOURCE_PATH)))


@unittest.skipUnless(NODE, "Node.js required for offline JavaScript tests")
class GoalAlertTrackerTests(unittest.TestCase):
    def run_js(self, code):
        result = subprocess.run(
            [NODE], input=HARNESS + "\n" + code, text=True,
            capture_output=True, timeout=10, cwd=ROOT,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_source_parses_and_named_commonjs_export_matches(self):
        result = subprocess.run(
            [NODE, "--check", str(SOURCE_PATH)], text=True,
            capture_output=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.run_js('assert.strictEqual(createGoalTracker.createGoalTracker, createGoalTracker);')

    def test_function_can_be_inlined_without_commonjs_or_browser(self):
        self.run_js(r'''
          var vm = require("vm");
          var source = require("fs").readFileSync(TRACKER_SOURCE, "utf8");
          var context = {};
          vm.runInNewContext(source, context);
          assert.strictEqual(typeof context.createGoalTracker, "function");
          var t = context.createGoalTracker();
          t.observe([fixture(1, 0, 0)], NOW);
          t.observe([fixture(1, 1, 0)], NOW + 1);
          assert.strictEqual(t.active(1, NOW + 1), true);
        '''.replace("TRACKER_SOURCE", json.dumps(str(SOURCE_PATH))))

    def test_first_existing_goal_or_final_is_only_a_baseline(self):
        self.run_js(r'''
          ["1H", "2H", "HT", "ET", "BT", "LIVE", "INT", "FT", "AET", "PEN"].forEach(function (status) {
            var t = createGoalTracker();
            t.observe([fixture(1, 4, 3, status)], NOW);
            assert.strictEqual(t.active(1, NOW), false, status);
            assert.strictEqual(t.expires(1), 0, status);
          });
        ''')

    def test_live_home_and_away_increases(self):
        self.run_js(r'''
          var t = createGoalTracker();
          t.observe([fixture(1, 0, 0), fixture(2, 2, 1, "2H")], NOW);
          t.observe([fixture(1, 1, 0), fixture(2, 2, 2, "2H")], NOW + 1000);
          [1, 2].forEach(function (id) {
            assert.strictEqual(t.active(id, NOW + 1000), true);
            assert.strictEqual(t.expires(id), NOW + 21000);
          });
        ''')

    def test_all_played_live_states_can_follow_each_other(self):
        self.run_js(r'''
          var states = ["1H", "2H", "HT", "ET", "BT", "LIVE", "INT"];
          states.forEach(function (before) {
            states.forEach(function (after) {
              var t = createGoalTracker();
              t.observe([fixture(1, 0, 0, before)], NOW);
              t.observe([fixture(1, 0, 1, after)], NOW + 1);
              assert.strictEqual(t.active(1, NOW + 1), true, before + " -> " + after);
            });
          });
        ''')

    def test_live_to_final_score_increase_can_alert_once(self):
        self.run_js(r'''
          ["FT", "AET"].forEach(function (status) {
            var t = createGoalTracker();
            t.observe([fixture(1, 0, 0, "2H")], NOW);
            t.observe([fixture(1, 1, 0, status)], NOW + 1);
            assert.strictEqual(t.active(1, NOW + 1), true, status);
            t.observe([fixture(1, 2, 0, status)], NOW + 2);
            assert.strictEqual(t.expires(1), NOW + 20001, "final changes must not extend an old alert");
            assert.strictEqual(t.active(1, NOW + 20001), false);
          });
        ''')

    def test_repeated_payload_and_unchanged_status_change_do_not_extend(self):
        self.run_js(r'''
          var t = createGoalTracker();
          t.observe([fixture(1, 0, 0)], NOW);
          var goal = [fixture(1, 1, 0)];
          t.observe(goal, NOW + 1000);
          t.observe(goal, NOW + 2000);
          t.observe([fixture(1, 1, 0, "HT")], NOW + 10000);
          assert.strictEqual(t.expires(1), NOW + 21000);
          t.observe([fixture(1, 1, 0, "2H")], NOW + 22000);
          assert.strictEqual(t.active(1, NOW + 22000), false);
          assert.strictEqual(t.expires(1), NOW + 21000);
        ''')

    def test_expiry_boundary_and_readers_do_not_consume_or_mutate(self):
        self.run_js(r'''
          var t = createGoalTracker();
          assert.strictEqual(t.active("missing", NOW), false);
          assert.strictEqual(t.expires("missing"), 0);
          t.observe([fixture(1, 0, 0)], NOW);
          t.observe([fixture(1, 1, 0)], NOW + 1);
          for (var i = 0; i < 5; i += 1) {
            assert.strictEqual(t.active(1, NOW + 20000), true);
            assert.strictEqual(t.expires(1), NOW + 20001);
          }
          assert.strictEqual(t.active(1, NOW + 20001), false);
          assert.strictEqual(t.active(1, NOW + 999999), false);
          assert.strictEqual(t.expires(1), NOW + 20001);
          assert.strictEqual(t.active(1, NOW + 2), true, "read at a later time must not erase state");
          t.observe([fixture(1, 1, 1)], NOW + 3);
          assert.strictEqual(t.expires(1), NOW + 20003, "reads cannot alter lastSeen or baseline");
        ''')

    def test_another_genuine_goal_restarts_the_duration(self):
        self.run_js(r'''
          var t = createGoalTracker();
          t.observe([fixture(1, 0, 0)], NOW);
          t.observe([fixture(1, 1, 0)], NOW + 1000);
          t.observe([fixture(1, 1, 1)], NOW + 19000);
          assert.strictEqual(t.expires(1), NOW + 39000);
          assert.strictEqual(t.active(1, NOW + 38999), true);
          assert.strictEqual(t.active(1, NOW + 39000), false);
        ''')

    def test_monotonic_multi_goal_change_is_not_a_correction(self):
        self.run_js(r'''
          var t = createGoalTracker();
          t.observe([fixture(1, 0, 0)], NOW);
          t.observe([fixture(1, 2, 1)], NOW + 1);
          assert.strictEqual(t.active(1, NOW + 1), true);
        ''')

    def test_score_decrease_cancels_alert_and_updates_baseline(self):
        self.run_js(r'''
          var t = createGoalTracker();
          t.observe([fixture(1, 1, 0)], NOW);
          t.observe([fixture(1, 2, 0)], NOW + 1);
          assert.strictEqual(t.active(1, NOW + 1), true);
          t.observe([fixture(1, 1, 0)], NOW + 2);
          assert.strictEqual(t.active(1, NOW + 2), false);
          assert.strictEqual(t.expires(1), 0);
          t.observe([fixture(1, 1, 0)], NOW + 3);
          assert.strictEqual(t.active(1, NOW + 3), false);
          t.observe([fixture(1, 1, 1)], NOW + 4);
          assert.strictEqual(t.active(1, NOW + 4), true);
        ''')

    def test_redistributions_never_alert_even_when_total_increases(self):
        self.run_js(r'''
          [[0, 1], [0, 3]].forEach(function (score) {
            var t = createGoalTracker();
            t.observe([fixture(1, 0, 0)], NOW);
            t.observe([fixture(1, 1, 0)], NOW + 1);
            t.observe([fixture(1, score[0], score[1])], NOW + 2);
            assert.strictEqual(t.active(1, NOW + 2), false);
            assert.strictEqual(t.expires(1), 0);
            t.observe([fixture(1, score[0], score[1] + 1)], NOW + 3);
            assert.strictEqual(t.active(1, NOW + 3), true);
          });
        ''')

    def test_invalid_or_missing_scores_reset_baseline_and_cancel_alert(self):
        self.run_js(r'''
          [undefined, null, "1", "", -1, 1.5, true, false, NaN, Infinity, -Infinity, {}, []].forEach(function (bad) {
            ["gh", "ga"].forEach(function (side) {
              var t = createGoalTracker();
              t.observe([fixture(1, 0, 0)], NOW);
              t.observe([fixture(1, 1, 0)], NOW + 1);
              var unknown = fixture(1, 1, 0);
              unknown[side] = bad;
              t.observe([unknown], NOW + 2);
              assert.strictEqual(t.active(1, NOW + 2), false);
              assert.strictEqual(t.expires(1), 0);
              t.observe([fixture(1, 3, 1)], NOW + 3);
              assert.strictEqual(t.active(1, NOW + 3), false, "no catch-up after unknown scores");
              t.observe([fixture(1, 3, 2)], NOW + 4);
              assert.strictEqual(t.active(1, NOW + 4), true);
            });
          });
        ''')

    def test_invalid_first_observation_cannot_create_a_later_catchup(self):
        self.run_js(r'''
          var t = createGoalTracker();
          t.observe([{id: 1, status: "1H"}], NOW);
          t.observe([fixture(1, 2, 0)], NOW + 1);
          assert.strictEqual(t.active(1, NOW + 1), false);
          t.observe([fixture(1, 2, 1)], NOW + 2);
          assert.strictEqual(t.active(1, NOW + 2), true);
        ''')

    def test_nonlive_and_final_to_final_guards(self):
        self.run_js(r'''
          var badStates = ["NS", "TBD", "FT", "AET", "P", "PEN", "PST", "SUSP", "CANC", "AWD", "WO", "ABD", "", undefined, "toString", "__proto__"];
          badStates.forEach(function (status) {
            var t = createGoalTracker();
            var first = fixture(1, 0, 0); first.status = status;
            var second = fixture(1, 1, 0); second.status = status;
            t.observe([first], NOW);
            t.observe([second], NOW + 1);
            assert.strictEqual(t.active(1, NOW + 1), false, String(status));
          });
          ["NS", "TBD", "FT", "AET", "P", "PEN"].forEach(function (status) {
            var t = createGoalTracker();
            t.observe([fixture(1, 0, 0, status)], NOW);
            t.observe([fixture(1, 1, 0, "1H")], NOW + 1);
            assert.strictEqual(t.active(1, NOW + 1), false, status + " -> live");
          });
        ''')

    def test_live_to_nonlive_and_shootout_increases_do_not_trigger(self):
        self.run_js(r'''
          ["NS", "TBD", "P", "PEN", "SUSP", "AWD"].forEach(function (status) {
            var t = createGoalTracker();
            t.observe([fixture(1, 1, 1, "ET")], NOW);
            t.observe([fixture(1, 2, 1, status)], NOW + 1);
            assert.strictEqual(t.active(1, NOW + 1), false, status);
            t.observe([fixture(1, 3, 2, "PEN")], NOW + 2);
            assert.strictEqual(t.active(1, NOW + 2), false, "shootout-only goals");
          });
        ''')

    def test_duplicate_ids_first_wins_for_baseline_and_later_observations(self):
        self.run_js(r'''
          var t = createGoalTracker();
          t.observe([fixture(1, 0, 0), fixture("1", 2, 0)], NOW);
          assert.strictEqual(t.active(1, NOW), false);
          t.observe([fixture(1, 0, 0), fixture(1, 3, 0)], NOW + 1);
          assert.strictEqual(t.active(1, NOW + 1), false);
          t.observe([fixture(1, 1, 0), fixture(1, 0, 0)], NOW + 2);
          assert.strictEqual(t.active("1", NOW + 2), true);
          assert.strictEqual(t.expires(1), NOW + 20002);
          t.observe([fixture(1, 1, 0), fixture(1, 2, 0)], NOW + 3);
          assert.strictEqual(t.expires(1), NOW + 20002);
        ''')

    def test_invalid_first_duplicate_wins_and_prevents_catchup(self):
        self.run_js(r'''
          var t = createGoalTracker();
          t.observe([fixture(1, 0, 0)], NOW);
          t.observe([fixture(1, null, 0), fixture(1, 2, 0)], NOW + 1);
          assert.strictEqual(t.active(1, NOW + 1), false);
          t.observe([fixture(1, 2, 0)], NOW + 2);
          assert.strictEqual(t.active(1, NOW + 2), false);
          t.observe([fixture(1, 3, 0)], NOW + 3);
          assert.strictEqual(t.active(1, NOW + 3), true);
        ''')

    def test_multiple_fixtures_and_tracker_instances_are_independent(self):
        self.run_js(r'''
          var t = createGoalTracker(), other = createGoalTracker();
          t.observe([fixture(1, 0, 0), fixture(2, 0, 0)], NOW);
          t.observe([fixture(1, 1, 0), fixture(2, 0, 0)], NOW + 1);
          assert.strictEqual(t.active(1, NOW + 1), true);
          assert.strictEqual(t.active(2, NOW + 1), false);
          t.observe([fixture(1, 0, 0), fixture(2, 0, 1)], NOW + 2);
          assert.strictEqual(t.active(1, NOW + 2), false);
          assert.strictEqual(t.active(2, NOW + 2), true);
          assert.strictEqual(other.active(2, NOW + 2), false);
        ''')

    def test_default_timeout_rebaselines_after_background_gap(self):
        self.run_js(r'''
          var t = createGoalTracker();
          t.observe([fixture(1, 0, 0)], NOW);
          t.observe([fixture(1, 3, 1)], NOW + 120001);
          assert.strictEqual(t.active(1, NOW + 120001), false);
          t.observe([fixture(1, 3, 2)], NOW + 120002);
          assert.strictEqual(t.active(1, NOW + 120002), true);
          var boundary = createGoalTracker();
          boundary.observe([fixture(1, 0, 0)], NOW);
          boundary.observe([fixture(1, 1, 0)], NOW + 120000);
          assert.strictEqual(boundary.active(1, NOW + 120000), true, "only gaps strictly above maxGap rebaseline");
        ''')

    def test_last_seen_gap_is_per_fixture_and_readers_do_not_refresh_it(self):
        self.run_js(r'''
          var t = createGoalTracker();
          t.observe([fixture(1, 0, 0), fixture(2, 0, 0)], NOW);
          t.observe([fixture(1, 0, 0)], NOW + 100000);
          t.active(2, NOW + 110000);
          t.expires(2);
          t.observe([fixture(1, 1, 0), fixture(2, 1, 0)], NOW + 130000);
          assert.strictEqual(t.active(1, NOW + 130000), true);
          assert.strictEqual(t.active(2, NOW + 130000), false);
        ''')

    def test_empty_payload_is_not_a_zero_score_or_a_fixture_sighting(self):
        self.run_js(r'''
          var t = createGoalTracker();
          t.observe([fixture(1, 1, 0)], NOW);
          t.observe([], NOW + 100000);
          t.observe([fixture(1, 2, 0)], NOW + 130000);
          assert.strictEqual(t.active(1, NOW + 130000), false);
        ''')

    def test_custom_duration_and_gap_and_invalid_option_defaults(self):
        self.run_js(r'''
          var t = createGoalTracker({durationMs: 50, maxGapMs: 100});
          t.observe([fixture(1, 0, 0)], NOW);
          t.observe([fixture(1, 1, 0)], NOW + 100);
          assert.strictEqual(t.expires(1), NOW + 150);
          assert.strictEqual(t.active(1, NOW + 149), true);
          assert.strictEqual(t.active(1, NOW + 150), false);
          t.observe([fixture(1, 2, 0)], NOW + 201);
          assert.strictEqual(t.expires(1), 0);
          [null, {}, {durationMs: -1, maxGapMs: -1}, {durationMs: "50", maxGapMs: Infinity}].forEach(function (options) {
            var d = createGoalTracker(options);
            d.observe([fixture(1, 0, 0)], NOW);
            d.observe([fixture(1, 1, 0)], NOW + 120000);
            assert.strictEqual(d.expires(1), NOW + 140000);
          });
          var disabled = createGoalTracker({durationMs: 0});
          disabled.observe([fixture(1, 0, 0)], NOW);
          disabled.observe([fixture(1, 1, 0)], NOW + 1);
          assert.strictEqual(disabled.active(1, NOW + 1), false);
        ''')

    def test_long_gap_cancels_even_custom_long_running_alert(self):
        self.run_js(r'''
          var t = createGoalTracker({durationMs: 999999});
          t.observe([fixture(1, 0, 0)], NOW);
          t.observe([fixture(1, 1, 0)], NOW + 1);
          assert.strictEqual(t.active(1, NOW + 120002), true);
          t.observe([fixture(1, 1, 0)], NOW + 120002);
          assert.strictEqual(t.active(1, NOW + 120002), false);
          assert.strictEqual(t.expires(1), 0);
        ''')

    def test_stale_history_is_pruned_on_observe_not_on_read(self):
        self.run_js(r'''
          var retention = 6 * 60 * 60 * 1000;
          var t = createGoalTracker({durationMs: 10 * retention, maxGapMs: 10 * retention});
          t.observe([fixture(1, 0, 0)], NOW);
          t.observe([fixture(1, 1, 0)], NOW + 1);
          assert.strictEqual(t.active(1, NOW + retention + 2), true);
          t.observe([], NOW + retention + 2);
          assert.strictEqual(t.expires(1), 0, "stale fixture must have been removed");
          t.observe([fixture(1, 2, 0)], NOW + retention + 3);
          assert.strictEqual(t.active(1, NOW + retention + 3), false);
          t.observe([fixture(1, 3, 0)], NOW + retention + 4);
          assert.strictEqual(t.active(1, NOW + retention + 4), true);
        ''')

    def test_inputs_are_not_mutated_or_retained_by_reference(self):
        self.run_js(r'''
          var options = Object.freeze({durationMs: 20000, maxGapMs: 120000});
          var t = createGoalTracker(options);
          var first = fixture(1, 0, 0), batch = [first];
          var original = JSON.stringify(batch);
          t.observe(batch, NOW);
          assert.strictEqual(JSON.stringify(batch), original);
          first.gh = 99;
          var goal = Object.freeze(fixture(1, 1, 0));
          var goals = Object.freeze([goal, Object.freeze(fixture(1, 4, 0))]);
          t.observe(goals, NOW + 1);
          assert.strictEqual(t.active(1, NOW + 1), true);
          t.observe(Object.freeze([Object.freeze(fixture(1, 1, 0))]), NOW + 2);
          assert.strictEqual(t.expires(1), NOW + 20001);
          assert.strictEqual(goal.gh, 1);
          assert.strictEqual(goals.length, 2);
        ''')

    def test_prototype_like_ids_and_numeric_zero_are_safe(self):
        self.run_js(r'''
          var t = createGoalTracker();
          ["__proto__", "constructor", "toString", "hasOwnProperty", 0].forEach(function (id) {
            t.observe([fixture(id, 0, 0)], NOW);
            t.observe([fixture(id, 1, 0)], NOW + 1);
            assert.strictEqual(t.active(id, NOW + 1), true, String(id));
          });
        ''')

    def test_malformed_rows_or_batches_do_not_create_fake_fixtures(self):
        self.run_js(r'''
          var t = createGoalTracker();
          [null, undefined, {}, "bad"].forEach(function (batch) { t.observe(batch, NOW); });
          t.observe([null, false, 3, {}, fixture(null, 0, 0), fixture("", 0, 0), fixture("  ", 0, 0), fixture(NaN, 0, 0)], NOW);
          [null, undefined, "", "  ", NaN, Infinity, {}].forEach(function (id) {
            assert.strictEqual(t.active(id, NOW), false);
            assert.strictEqual(t.expires(id), 0);
          });
          t.observe([fixture(1, 2, 0)], NOW + 1);
          assert.strictEqual(t.active(1, NOW + 1), false);
        ''')

    def test_backwards_observation_time_rebaselines(self):
        self.run_js(r'''
          var t = createGoalTracker();
          t.observe([fixture(1, 0, 0)], NOW);
          t.observe([fixture(1, 1, 0)], NOW - 1);
          assert.strictEqual(t.active(1, NOW - 1), false);
          t.observe([fixture(1, 2, 0)], NOW);
          assert.strictEqual(t.active(1, NOW), true);
        ''')


if __name__ == "__main__":
    unittest.main()
