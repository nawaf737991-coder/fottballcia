"""Center-only shootout and lineup regressions against the complete real script.

The Node VM/DOM/scheduler is shared with the live-update suite. All responses
are frozen or synthetic; no network, browser, new API, or third-party JS runs.
"""
import unittest

import test_match_center_live_updates as live


@unittest.skipUnless(live.NODE, "Node.js required for offline center regressions")
class MatchCenterPenaltiesLineupsTests(unittest.TestCase):
    def run_js(self, code):
        live.MatchCenterLiveUpdateTests.run_js(self, code)

    def test_regular_and_in_play_penalty_goals_use_score_without_waiting_for_name_or_minute(self):
        self.run_js(r'''
        for (const side of ["home", "away"]) for (const detail of ["Normal Goal", "Penalty"]) {
          const h = await boot(); h.jump(1000);
          const goals = {home: 0, away: 0}; goals[side] = 1;
          await h.load(fixture({goals, events: [goal({team: side === "home" ? 101 : 202, detail, p: null, m: null})]}));
          assert(h.visible(), "Score increments must not await player or event minute");
          assert(h.badge().textContent.includes(side === "home" ? "Home Team" : "Away Team"));
          assert.equal(h.badge().textContent.includes("ركلة جزاء"), detail === "Penalty");
          assert(!h.badge().textContent.includes("ركلة ترجيح"));
          assert(h.read("pendingGoal")[side]);
        }
        ''')

    def test_absent_events_do_not_invent_penalty_type_and_late_metadata_does_not_replay(self):
        self.run_js(r'''
        const h = await boot(); h.jump(1000);
        await h.load(fixture({goals: {home: 1, away: 0}}));
        assert(h.visible()); assert(!h.badge().textContent.includes("ركلة جزاء"));
        const until = h.read("centerGoalTracker").expires(9001), token = h.read("goalAnnounced");
        h.jump(1000);
        await h.load(fixture({goals: {home: 1, away: 0}, events: [goal({detail: "Penalty"})]}));
        assert.equal(h.read("goalAnnounced"), token);
        assert.equal(h.read("centerGoalTracker").expires(9001), until);
        assert(!h.badge().textContent.includes("ركلة جزاء"), "Do not reclassify the previous alert from late metadata");
        ''')

    def test_historical_penalty_metadata_does_not_label_a_different_new_goal(self):
        self.run_js(r'''
        const h = await boot(fixture({goals: {home: 1, away: 0}})); h.jump(1000);
        await h.load(fixture({goals: {home: 2, away: 0}, events: [goal({detail: "Penalty", m: 10})]}));
        assert(h.visible()); assert(!h.badge().textContent.includes("ركلة جزاء"));
        ''')

    def test_scored_shootouts_alert_for_correct_home_or_away_without_changing_ordinary_score(self):
        self.run_js(r'''
        for (const side of ["home", "away"]) {
          const h = await boot(fixture({status: "P", goals: {home: 4, away: 4}, score: {penalty: {home: 2, away: 2}}}));
          h.jump(1000); const penalty = {home: 2, away: 2}; penalty[side]++;
          await h.load(fixture({status: "P", goals: {home: 4, away: 4}, score: {penalty}}));
          assert(h.visible()); assert(h.badge().textContent.includes("GOAL!"));
          assert(h.badge().textContent.includes(side === "home" ? "Home Team" : "Away Team"));
          assert(h.badge().textContent.includes("ركلة ترجيح"));
          assert(!h.badge().textContent.includes("ركلة جزاء"));
          assert.equal(h.read("centerGoalTracker").active(9001, h.now()), false);
          assert.equal(h.read("pendingGoal"), null);
          assert.deepEqual(h.root.querySelectorAll("[data-score-side]").map(n => n.textContent), ["4", "4"]);
          assert.deepEqual(h.root.querySelectorAll("[data-penalty-side]").map(n => n.textContent), [String(penalty.home), String(penalty.away)]);
          assert(h.root.querySelectorAll(".mc-pending-goal").every(n => n.hidden));
        }
        ''')

    def test_missed_penalty_and_var_events_with_unchanged_scores_never_create_alert(self):
        self.run_js(r'''
        for (const status of ["2H", "P"]) {
          const base = fixture({status, score: {penalty: {home: 1, away: 1}}});
          const h = await boot(base); h.jump(1000);
          for (const e of [goal({detail: "Missed Penalty", comments: status === "P" ? "Penalty Shootout" : null}),
            goal({type: "Var", detail: "Penalty confirmed"}), goal({type: "Var", detail: "Goal cancelled"})]) {
            await h.load(Object.assign({}, base, {events: [e]})); assert.equal(h.visible(), false);
          }
        }
        ''')

    def test_missed_kick_does_not_extend_an_existing_shootout_alert(self):
        self.run_js(r'''
        const h = await boot(fixture({status: "P", score: {penalty: {home: 1, away: 1}}})); h.jump(1000);
        await h.load(fixture({status: "P", score: {penalty: {home: 2, away: 1}}}));
        const expiry = h.read("centerPenaltyTracker").expires(9001); h.jump(1000);
        await h.load(fixture({status: "P", score: {penalty: {home: 2, away: 1}},
          events: [goal({team: 202, detail: "Missed Penalty", comments: "Penalty Shootout"})]}));
        assert(h.visible()); assert.equal(h.read("centerPenaltyTracker").expires(9001), expiry);
        assert(h.badge().textContent.includes("Home Team"));
        ''')

    def test_last_winning_kick_p_to_pen_alerts_but_final_to_final_does_not(self):
        self.run_js(r'''
        const h = await boot(fixture({status: "P", score: {penalty: {home: 3, away: 3}}})); h.jump(1000);
        await h.load(fixture({status: "PEN", score: {penalty: {home: 4, away: 3}}}));
        assert(h.visible()); const expiry = h.read("centerPenaltyTracker").expires(9001), token = h.read("goalAnnounced");
        h.jump(1000); await h.load(fixture({status: "PEN", score: {penalty: {home: 5, away: 3}}}));
        assert.equal(h.read("centerPenaltyTracker").expires(9001), expiry);
        assert.equal(h.read("goalAnnounced"), token, "Final metadata changes are not a new goal");
        h.jump(20001); h.call("syncGoalAlert"); assert.equal(h.visible(), false);
        await h.load(fixture({status: "PEN", score: {penalty: {home: 6, away: 3}}})); assert.equal(h.visible(), false);
        ''')

    def test_entry_during_p_or_pen_baselines_existing_shootout_goals(self):
        self.run_js(r'''
        for (const status of ["P", "PEN"]) {
          const h = await boot(fixture({status, goals: {home: 4, away: 4}, score: {penalty: {home: 4, away: 3}},
            events: [goal({detail: "Penalty", comments: "Penalty Shootout", m: 120, x: 5})]}));
          assert.equal(h.visible(), false); assert.equal(h.read("pendingGoal"), null);
          h.call("render"); assert.equal(h.visible(), false);
        }
        ''')

    def test_transition_from_et_to_p_or_pen_cannot_replay_shootout_totals(self):
        self.run_js(r'''
        for (const status of ["P", "PEN"]) {
          const h = await boot(fixture({status: "ET", score: {penalty: {home: 0, away: 0}}})); h.jump(1000);
          await h.load(fixture({status, score: {penalty: {home: 3, away: 2}}})); assert.equal(h.visible(), false);
        }
        ''')

    def test_invalid_shootout_score_and_recovery_require_fresh_baseline(self):
        self.run_js(r'''
        for (const bad of [null, "2", "", -1, 1.5, true, false, {}, []]) for (const side of ["home", "away"]) {
          const h = await boot(fixture({status: "P", score: {penalty: {home: 1, away: 1}}})); h.jump(1000);
          const penalty = {home: 2, away: 1}; penalty[side] = bad;
          await h.load(fixture({status: "P", score: {penalty}})); assert.equal(h.visible(), false);
          h.jump(1000); await h.load(fixture({status: "P", score: {penalty: {home: 3, away: 2}}}));
          assert.equal(h.visible(), false, "Unknown/invalid scores must not catch up");
          h.jump(1000); await h.load(fixture({status: "P", score: {penalty: {home: 3, away: 3}}})); assert(h.visible());
        }
        ''')

    def test_wrong_missing_or_flattened_penalty_field_never_uses_ordinary_goals(self):
        self.run_js(r'''
        for (const score of [null, {}, {penalty: null}, {penalty: {home: 2}}, {penalty: {away: 2}},
          {penalties: {home: 2, away: 1}}, {penalty: {h: 2, a: 1}}, {home: 2, away: 1}]) {
          const h = await boot(fixture({status: "P", score: {penalty: {home: 1, away: 1}}})); h.jump(1000);
          await h.load(fixture({status: "P", goals: {home: 2, away: 1}, score}));
          assert.equal(h.visible(), false); assert.equal(h.read("pendingGoal"), null);
        }
        ''')

    def test_shootout_decrease_or_redistribution_cancels_instead_of_alerting(self):
        self.run_js(r'''
        for (const corrected of [{home: 1, away: 1}, {home: 1, away: 2}]) {
          const h = await boot(fixture({status: "P", score: {penalty: {home: 1, away: 1}}})); h.jump(1000);
          await h.load(fixture({status: "P", score: {penalty: {home: 2, away: 1}}})); assert(h.visible());
          h.jump(1000); await h.load(fixture({status: "P", score: {penalty: corrected}}));
          assert.equal(h.visible(), false); assert.equal(h.read("centerPenaltyTracker").expires(9001), 0);
        }
        ''')

    def test_gap_above_two_minutes_rebaselines_shootout_without_historical_flash(self):
        self.run_js(r'''
        const h = await boot(fixture({status: "P", score: {penalty: {home: 1, away: 1}}})); h.jump(120001);
        await h.load(fixture({status: "P", score: {penalty: {home: 4, away: 3}}})); assert.equal(h.visible(), false);
        h.jump(1000); await h.load(fixture({status: "P", score: {penalty: {home: 4, away: 4}}})); assert(h.visible());
        ''')

    def test_shootout_badge_expires_at_twenty_seconds_locally_without_api(self):
        self.run_js(r'''
        const h = await boot(fixture({status: "P", score: {penalty: {home: 1, away: 1}}})); h.jump(1000);
        await h.load(fixture({status: "P", score: {penalty: {home: 2, away: 1}}}));
        const count = h.requests.length; await h.tick(19999); assert(h.visible());
        await h.tick(1); assert.equal(h.visible(), false); assert.equal(h.requests.length, count);
        ''')

    def test_badge_survives_content_tabs_with_one_sr_announcement_and_stable_deadline(self):
        self.run_js(r'''
        for (const shootout of [false, true]) {
          const h = await boot(fixture(shootout ? {status: "P", score: {penalty: {home: 1, away: 1}}} : {}));
          const sr = h.doc.querySelector(".mc-sr-only"); let writes = 0;
          const desc = Object.getOwnPropertyDescriptor(Element.prototype, "textContent");
          Object.defineProperty(sr, "textContent", {get: () => desc.get.call(sr), set: value => { writes++; desc.set.call(sr, value); }});
          h.jump(1000);
          await h.load(fixture(shootout ? {status: "P", score: {penalty: {home: 1, away: 2}}} : {goals: {home: 0, away: 1}}));
          const tracker = h.read(shootout ? "centerPenaltyTracker" : "centerGoalTracker"), until = tracker.expires(9001), count = h.requests.length;
          assert.equal(writes, 1); assert.equal(sr.getAttribute("aria-atomic"), "true");
          for (const tab of ["lu", "st", "tb", "sum"]) {
            h.root.querySelector("[data-t='" + tab + "']").onclick();
            assert(h.visible()); assert(h.badge().textContent.includes("Away Team"));
            assert.equal(tracker.expires(9001), until); assert.equal(writes, 1);
          }
          assert.equal(h.requests.length, count); assert.equal(h.doc.querySelectorAll("[aria-live]").length, 1);
          h.jump(20000); h.call("syncGoalAlert"); assert.equal(h.visible(), false);
          h.root.querySelector("[data-t='lu']").onclick(); assert.equal(h.visible(), false); assert.equal(writes, 1);
        }
        ''')

    def test_same_timestamp_distinct_goals_get_distinct_sr_tokens_without_rerender_duplicates(self):
        self.run_js(r'''
        for (const shootout of [false, true]) {
          const make = n => fixture(shootout ? {status: "P", score: {penalty: {home: n, away: 0}}} : {goals: {home: n, away: 0}});
          const h = await boot(make(0)); h.jump(1000);
          await h.load(make(1)); const one = h.read("goalAnnounced");
          await h.load(make(2)); assert.notEqual(h.read("goalAnnounced"), one);
          const two = h.read("goalAnnounced"); h.call("render"); assert.equal(h.read("goalAnnounced"), two);
        }
        ''')

    def test_shootout_polling_remains_thirty_seconds_and_makes_no_extra_api_requests(self):
        self.run_js(r'''
        const value = fixture({status: "P", score: {penalty: {home: 1, away: 1}}});
        const h = await boot(value); h.queue(value); await h.tick(29999); assert.equal(h.requests.length, 1);
        await h.tick(1); assert.equal(h.requests.length, 2);
        h.queue(value); await h.tick(30000); assert.equal(h.requests.length, 3);
        assert.deepEqual(h.requests.map(r => r.at - START), [0, 30000, 60000]); assert.equal(h.auxiliary.length, 4);
        ''')

    def test_hidden_and_bfcache_reset_shootout_state_and_prevent_catchup(self):
        self.run_js(r'''
        for (const bfcache of [false, true]) {
          const h = await boot(fixture({status: "P", score: {penalty: {home: 1, away: 1}}})); h.jump(1000);
          await h.load(fixture({status: "P", score: {penalty: {home: 2, away: 1}}})); assert(h.visible());
          if (bfcache) await h.emit("window", "pageshow", {persisted: true});
          else { h.doc.hidden = true; await h.emit("document", "visibilitychange"); h.doc.hidden = false; await h.emit("document", "visibilitychange"); }
          assert.equal(h.visible(), false);
          h.jump(1000); await h.load(fixture({status: "P", score: {penalty: {home: 4, away: 2}}})); assert.equal(h.visible(), false);
          h.jump(1000); await h.load(fixture({status: "P", score: {penalty: {home: 4, away: 3}}})); assert(h.visible());
        }
        ''')

    def test_ordinary_pending_and_badge_do_not_leak_into_shootout(self):
        self.run_js(r'''
        const h = await boot(); h.jump(1000); await h.load(fixture({goals: {home: 1, away: 0}}));
        assert(h.visible()); assert(h.read("pendingGoal")); h.jump(1000);
        await h.load(fixture({status: "P", goals: {home: 1, away: 0}, score: {penalty: {home: 0, away: 0}}}));
        assert.equal(h.visible(), false); assert.equal(h.read("pendingGoal"), null);
        assert(h.root.querySelectorAll(".mc-pending-goal").every(n => n.hidden));
        ''')

    def test_real_europa_rayo_excerpt_keeps_shootout_events_separate_and_correctly_labelled(self):
        # Exact fields excerpted from the frozen 2026-12-02 Europa/Rayo response:
        # goals=4:4, penalty=4:3, scorer team IDs 593/728, m=120/x=1..5.
        self.run_js(r'''
        const events = [
          goal({p: "R. Nteka", team: 728, m: 20}),
          goal({p: "A. Exposito", team: 593, detail: "Penalty", comments: "Penalty Shootout", m: 120, x: 1}),
          goal({p: "F. Ribeiro", team: 593, detail: "Missed Penalty", comments: "Penalty Shootout", m: 120, x: 2}),
          goal({p: "M. Angles Sanchez", team: 593, detail: "Penalty", comments: "Penalty Shootout", m: 120, x: 5}),
          goal({p: "M. Sadick", team: 728, detail: "Missed Penalty", comments: "Penalty Shootout", m: 120, x: 5})
        ];
        const d = fixture({status: "PEN", elapsed: 120, home: {id: 593, name: "Europa Fc", logo: "home.png"},
          away: {id: 728, name: "Rayo Vallecano", logo: "away.png"}, goals: {home: 4, away: 4},
          score: {penalty: {home: 4, away: 3}}, events});
        const h = await boot(d); assert.equal(h.visible(), false);
        assert.equal(h.call("completedGoalCount", d), 1);
        assert.equal(h.call("marks", d, "A. Exposito"), "");
        assert(!h.call("teamEvents", d, "home").includes("A. Exposito"));
        assert(h.call("teamEvents", d, "away").includes("R. Nteka"));
        assert(!h.call("teamEvents", d, "away").includes("M. Sadick"));
        assert(h.call("evText", events[1]).includes("ركلة ترجيح مسجلة"));
        assert(h.call("evText", events[2]).includes("ركلة ترجيح ضائعة"));
        assert(!h.call("evText", events[1]).includes("ركلة جزاء"));
        assert.equal(h.root.querySelectorAll(".mc-ev").length, events.length);
        assert.deepEqual(h.root.querySelectorAll("[data-score-side]").map(n => n.textContent), ["4", "4"]);
        assert.deepEqual(h.root.querySelectorAll("[data-penalty-side]").map(n => n.textContent), ["4", "3"]);
        ''')

    def test_shootout_events_cannot_complete_pending_ordinary_goal_details(self):
        self.run_js(r'''
        const h = await boot(); h.jump(1000); await h.load(fixture({goals: {home: 1, away: 0}}));
        h.jump(1000); await h.load(fixture({goals: {home: 1, away: 0}, events: [goal({detail: "Penalty", comments: "Penalty Shootout"})]}));
        assert(h.read("pendingGoal")); assert.equal(h.call("completedGoalCount", h.read("data")), 0);
        ''')

    def test_complete_xi_appear_once_on_pitch_substitutes_only_below_and_coach_retained(self):
        self.run_js(r'''
        const xi = Array.from({length: 11}, (_, i) => ({id: i + 1, n: "Starter " + String(i + 1).padStart(2, "0"), num: i + 1,
          grid: i === 0 ? "1:1" : i <= 4 ? "2:" + i : i <= 8 ? "3:" + (i - 4) : "4:" + (i - 8)}));
        const subs = [{id: 20, n: "Reserve Alpha", num: 20}, {id: 21, n: "Reserve Beta", num: 21}];
        const h = await boot(fixture({lineups: [{team: 101, formation: "4-4-2", xi, subs, coach: "Coach Exact"}]}));
        h.root.querySelector("[data-t='lu']").onclick();
        const pitches = h.root.querySelectorAll(".mc-pitch"); assert.equal(pitches.length, 1);
        assert.equal(pitches[0].querySelectorAll(".mc-pl").length, 11);
        for (const p of xi) {
          assert.equal(h.root.textContent.split(p.n).length - 1, 1);
          const player = pitches[0].querySelectorAll(".mc-pl").find(n => n.textContent.includes(p.n));
          assert.equal(player.querySelector("i").textContent, String(p.num));
        }
        assert.equal(h.root.querySelectorAll(".mc-lineup-unplaced").length, 0);
        assert.equal(h.root.querySelectorAll(".mc-list").length, 1, "Only the substitutes need a list with complete grid");
        for (const p of subs) { assert.equal(h.root.textContent.split(p.n).length - 1, 1); assert(!pitches[0].textContent.includes(p.n)); }
        assert(h.root.textContent.indexOf("البدلاء") > h.root.textContent.indexOf("Starter 11"));
        assert(h.root.textContent.includes("المدرب: Coach Exact"));
        ''')

    def test_partially_missing_grid_renders_known_players_and_only_unplaced_fallback(self):
        self.run_js(r'''
        const xi = [{n: "Known Keeper", num: 1, grid: "1:1"}, {n: "Known Defender", num: 3, grid: "2:1"},
          {n: "Unknown Position", num: 8, grid: null}, {n: "Missing Position", num: 9}];
        const h = await boot(fixture({lineups: [{team: 101, xi, subs: [{n: "Bench Only", num: 20}]}]}));
        h.root.querySelector("[data-t='lu']").onclick();
        assert.equal(h.root.querySelectorAll(".mc-pl").length, 2);
        const unplaced = h.root.querySelector(".mc-lineup-unplaced"); assert(unplaced);
        assert(unplaced.textContent.includes("Unknown Position")); assert(unplaced.textContent.includes("Missing Position"));
        assert(!unplaced.textContent.includes("Known Keeper")); assert(!unplaced.textContent.includes("Known Defender"));
        for (const p of xi) assert.equal(h.root.textContent.split(p.n).length - 1, 1);
        ''')

    def test_all_grid_missing_shows_all_xi_without_an_empty_pitch(self):
        self.run_js(r'''
        const xi = [{n: "Keeper Without Grid", num: 1, grid: null}, {n: "Defender Without Grid", num: 3}];
        const h = await boot(fixture({lineups: [{team: 101, xi, subs: [{n: "Bench Only", num: 20}], coach: "No Grid Coach"}]}));
        h.root.querySelector("[data-t='lu']").onclick();
        assert.equal(h.root.querySelectorAll(".mc-pitch").length, 0);
        assert.equal(h.root.querySelectorAll(".mc-pl").length, 0);
        const unplaced = h.root.querySelector(".mc-lineup-unplaced"); assert(unplaced);
        for (const p of xi) { assert.equal(unplaced.textContent.split(p.n).length - 1, 1); assert.equal(h.root.textContent.split(p.n).length - 1, 1); }
        assert(h.root.textContent.includes("البدلاء")); assert(h.root.textContent.includes("Bench Only")); assert(h.root.textContent.includes("No Grid Coach"));
        ''')

    def test_malformed_or_duplicate_grid_never_hides_a_player_or_emits_nan(self):
        self.run_js(r'''
        const grids = ["1:1", "1:1", "0:2", "-1:1", "2:0", "2:99", "99:1", "foo", 12, {}, "2:1.5", "2:1:3", "2:1"];
        const xi = grids.map((grid, i) => ({n: "Player " + String(i).padStart(2, "0"), num: i, grid}));
        const h = await boot(fixture({lineups: [{team: 101, xi}]})); h.root.querySelector("[data-t='lu']").onclick();
        for (const p of xi) assert.equal(h.root.textContent.split(p.n).length - 1, 1);
        assert(!/NaN|Infinity|undefined/.test(h.root.innerHTML));
        assert.equal(h.root.querySelectorAll(".mc-pl").length, 2);
        ''')

    def test_lineup_names_remain_escaped_and_unmatched_substitution_names_do_not_replace_xi(self):
        self.run_js(r'''
        const original = "Jozhua Vertrouwd", sub = "Pelayo Fernández";
        const h = await boot(fixture({events: [goal({type: "subst", detail: "Substitution 1", p: "J. Vertrouwd", a: "P. Fernandez"})],
          lineups: [{team: 101, xi: [{n: original, num: 33, grid: "1:1"}, {n: "<script>unsafe</script>", num: 2, grid: null}], subs: [{n: sub, num: 22}], coach: "<img>Coach"}]}));
        h.root.querySelector("[data-t='lu']").onclick();
        assert(h.root.querySelector(".mc-pitch").textContent.includes(original));
        assert(!h.root.querySelector(".mc-pitch").textContent.includes(sub));
        assert(h.root.textContent.includes("التشكيلة الأساسية حسب المصدر"));
        assert.equal(h.root.querySelectorAll("script").length, 0);
        assert(h.root.textContent.includes("<script>unsafe</script>"));
        assert(h.root.textContent.includes("<img>Coach"));
        ''')

    def test_first_kick_from_explicit_null_requires_new_shootout_event_and_keeps_null_source(self):
        self.run_js(r'''
        for (const side of ["home", "away"]) for (const status of ["P", "PEN"]) {
          const h = await boot(fixture({status: "P", score: {penalty: null}}));
          assert.equal(h.read("data").score.penalty, null, "Null must never be coerced into a zero score");
          h.jump(1000); const penalty = {home: 0, away: 0}; penalty[side] = 1;
          await h.load(fixture({status, score: {penalty}, events: [goal({team: side === "home" ? 101 : 202,
            detail: "Penalty", comments: "Penalty Shootout", m: 120, x: 1})]}));
          assert(h.visible()); assert(h.badge().textContent.includes(side === "home" ? "Home Team" : "Away Team"));
          assert(h.badge().textContent.includes("ركلة ترجيح")); assert.equal(h.read("pendingGoal"), null);
          assert.equal(h.read("centerPenaltyTracker").expires(9001), h.now() + 20000);
          const count = h.requests.length; await h.tick(20000); assert.equal(h.visible(), false);
          assert.equal(h.requests.length, count);
        }
        ''')

    def test_null_to_score_without_unambiguous_new_scored_kick_is_only_a_baseline(self):
        self.run_js(r'''
        for (const events of [[], [goal({detail: "Penalty"})],
          [goal({detail: "Missed Penalty", comments: "Penalty Shootout"})],
          [goal({type: "Var", detail: "Penalty confirmed", comments: "Penalty Shootout"})],
          [goal({detail: "Penalty", comments: "Penalty Shootout", team: 999})],
          [goal({detail: "Penalty", comments: "Penalty Shootout", team: 202})],
          [goal({detail: "Penalty", comments: "Penalty Shootout"}), goal({detail: "Missed Penalty", comments: "Penalty Shootout", team: 202})]]) {
          const h = await boot(fixture({status: "P", score: {penalty: null}})); h.jump(1000);
          await h.load(fixture({status: "P", score: {penalty: {home: 1, away: 0}}, events}));
          assert.equal(h.visible(), false, "Ambiguous/missing/missed events cannot manufacture a first kick");
        }
        ''')

    def test_first_kick_exception_never_infers_zero_from_missing_partial_or_invalid_score(self):
        self.run_js(r'''
        for (const score of [null, {}, {penalty: {}}, {penalty: {home: null, away: null}}, {penalty: {home: 0, away: null}},
          {penalty: {home: null, away: 0}}, {penalty: {home: "0", away: "0"}}, {penalty: {home: -1, away: 0}}]) {
          const h = await boot(fixture({status: "P", score})); h.jump(1000);
          await h.load(fixture({status: "P", score: {penalty: {home: 1, away: 0}},
            events: [goal({detail: "Penalty", comments: "Penalty Shootout"})]}));
          assert.equal(h.visible(), false);
        }
        ''')

    def test_first_kick_exception_rejects_entry_gap_final_or_existing_attempts(self):
        self.run_js(r'''
        const kick = goal({detail: "Penalty", comments: "Penalty Shootout", m: 120, x: 1});
        const target = fixture({status: "P", score: {penalty: {home: 1, away: 0}}, events: [kick]});
        const entered = await boot(target); assert.equal(entered.visible(), false);
        for (const status of ["ET", "PEN"]) {
          const h = await boot(fixture({status, score: {penalty: null}})); h.jump(1000); await h.load(target);
          assert.equal(h.visible(), false);
        }
        for (const events of [[kick], [goal({detail: "Missed Penalty", comments: "Penalty Shootout"})]]) {
          const h = await boot(fixture({status: "P", score: {penalty: null}, events})); h.jump(1000); await h.load(target);
          assert.equal(h.visible(), false, "A null score with prior attempts is unknown, not zero");
        }
        const gap = await boot(fixture({status: "P", score: {penalty: null}})); gap.jump(120001); await gap.load(target);
        assert.equal(gap.visible(), false);
        const missing = fixture({status: "P", score: {penalty: null}}); delete missing.events;
        const h = await boot(missing); h.jump(1000); await h.load(target); assert.equal(h.visible(), false);
        ''')

    def test_first_kick_alert_preserves_deadline_then_uses_next_score_and_cancels_on_correction(self):
        self.run_js(r'''
        const kick = goal({detail: "Penalty", comments: "Penalty Shootout"});
        const first = fixture({status: "P", score: {penalty: {home: 1, away: 0}}, events: [kick]});
        const h = await boot(fixture({status: "P", score: {penalty: null}})); h.jump(1000); await h.load(first);
        assert(h.visible()); const expiry = h.read("centerPenaltyTracker").expires(9001), announced = h.read("goalAnnounced");
        h.jump(1000); await h.load(first); h.root.querySelector("[data-t='lu']").onclick();
        assert(h.visible()); assert.equal(h.read("centerPenaltyTracker").expires(9001), expiry);
        assert.equal(h.read("goalAnnounced"), announced);
        h.jump(1000); await h.load(fixture({status: "P", score: {penalty: {home: 1, away: 1}}}));
        assert(h.visible()); assert(h.badge().textContent.includes("Away Team"));
        assert.notEqual(h.read("goalAnnounced"), announced);
        h.jump(1000); await h.load(fixture({status: "P", score: {penalty: {home: 0, away: 1}}}));
        assert.equal(h.visible(), false);
        ''')

    def test_hidden_inflight_response_cannot_seed_a_first_kick_catchup_after_resume(self):
        self.run_js(r'''
        const h = await boot(fixture({status: "P", score: {penalty: null}}));
        const pending = deferred(); h.queue(pending); const loading = h.call("load"); await settle();
        h.doc.hidden = true; await h.emit("document", "visibilitychange");
        pending.resolve(fixture({status: "P", score: {penalty: null}})); await loading; await settle();
        h.doc.hidden = false; await h.emit("document", "visibilitychange"); h.jump(1000);
        await h.load(fixture({status: "P", score: {penalty: {home: 1, away: 0}},
          events: [goal({detail: "Penalty", comments: "Penalty Shootout"})]}));
        assert.equal(h.visible(), false);
        ''')

    def test_null_after_observed_shootout_history_cannot_replay_a_historical_first_kick(self):
        self.run_js(r'''
        const kick = goal({detail: "Penalty", comments: "Penalty Shootout"});
        for (const initial of [fixture({status: "P", score: {penalty: {home: 2, away: 1}}}),
          fixture({status: "P", score: {penalty: null}, events: [kick]})]) {
          const h = await boot(initial); h.jump(1000);
          await h.load(fixture({status: "P", score: {penalty: null}, events: []}));
          h.jump(1000); await h.load(fixture({status: "P", score: {penalty: {home: 1, away: 0}}, events: [kick]}));
          assert.equal(h.visible(), false, "Lost source fields do not erase known shootout history");
        }
        ''')


if __name__ == "__main__":
    unittest.main()
