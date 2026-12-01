"""Exercise the actual goal badge UI functions offline with Node's mock DOM."""
from pathlib import Path
import re
import subprocess
import sys
import unittest
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.patch_goal_alerts import apply_goal_alerts, runtime_js, JS_START, JS_END, CSS_START, CSS_END
from test_home_match_fallback import DOM, function, declaration

SOURCE = (ROOT / 'themes/Footballcia_Theme.xml').read_text(encoding='utf-8')
EXTRA = r'''
let clock = NOW;
Date.now = () => clock;
let nextTimer = 0;
const timers = {};
function setTimeout(fn, delay) { const id = ++nextTimer; timers[id] = {fn, delay}; return id; }
function clearTimeout(id) { delete timers[id]; }
const listeners = {};
document.hidden = false;
document.addEventListener = (type, fn) => { listeners[type] = fn; };
const window = { addEventListener: (type, fn) => { listeners['window:'+type] = fn; } };
Element.prototype.appendChild = function(n) { n.parentNode = this; this.children.push(n); return n; };
Element.prototype.removeChild = function(n) { this.children = this.children.filter(x => x !== n); n.parentNode = null; return n; };
const originalQuery = box.querySelectorAll.bind(box);
box.querySelectorAll = function(selector) {
  if (selector === '.match[data-match-id],.strip-match[data-match-id]') return originalQuery('.match').concat(originalQuery('.strip-match'));
  return originalQuery(selector);
};
element('fb-goal-status', 'div', box);
function liveFixture(id, gh = 0, ga = 0, status = '2H') { return fixture(id, { gh, ga, status }); }
function feed(matches, age = 0) { return { updated: new Date(clock-age).toISOString(), matches }; }
function drawCopies(m) {
  ids['fb-live'].replaceChildren(matchRow(m));
  let strip = ids['test-strip'] || element('test-strip','div',box);
  strip.replaceChildren(compactMatchCard(m));
  paintGoalAlerts();
  return [ids['fb-live'].children[0], strip.children[0]];
}
function badges() { return box.querySelectorAll('.fb-goal-badge'); }
'''
FUNCS = ['h','safeUrl','tn','logoImg','anchorClock','liveMinute','statusLabel','matchRow','compactMatchCard','isYouthOrWomen','isMainCompetition','isEligibleMatch']
HARNESS = DOM + '\n' + EXTRA + '\n' + '\n'.join(declaration(n) for n in ['LIVE','FIN','LABEL','MAIN_LEAGUES','HALF_END'])
HARNESS += '\n' + '\n'.join(function(n) for n in FUNCS) + '\n' + runtime_js()


class GoalIntegrationTests(unittest.TestCase):
    def run_js(self, code):
        r = subprocess.run(['node'], input=HARNESS+'\n'+code, text=True, capture_output=True, timeout=10)
        self.assertEqual(r.returncode,0,r.stdout+r.stderr)

    def test_patch_is_idempotent_xml_valid_and_embeds_current_tracker(self):
        ET.fromstring(SOURCE)
        self.assertEqual(apply_goal_alerts(SOURCE), SOURCE)
        for m in [JS_START,JS_END,CSS_START,CSS_END]: self.assertEqual(SOURCE.count(m),1)
        self.assertIn(runtime_js(),SOURCE)
        self.assertNotIn('var lastScore = {};',SOURCE)

    def test_no_extra_api_polling_or_header_styles(self):
        ui=runtime_js()
        for unsafe in ['fetch(', 'getJSON(', 'setInterval(', 'Audio(', 'Notification(']: self.assertNotIn(unsafe,ui)
        css=SOURCE.split(CSS_START)[1].split(CSS_END)[0]
        self.assertNotIn('header',css.lower())
        self.assertIn('pointer-events:none',css)
        self.assertIn('refreshMs: 15000',SOURCE)
        self.assertIn('setInterval(tickClocks, 5000)',SOURCE)

    def test_first_load_then_goal_appears_on_both_card_shapes(self):
        self.run_js('''
        let m=liveFixture(1,2,0);
        observeGoalScores(feed([m]),null); drawCopies(m);
        assert.equal(badges().length,0);
        clock+=15000; m=liveFixture(1,3,0);
        observeGoalScores(feed([m]),null);
        const cards=drawCopies(m);
        assert.equal(badges().length,2);
        cards.forEach(c=>{assert(c.classList.contains('has-goal')); assert(c.textContent.includes('⚽قووول!'));});
        assert.equal(ids['fb-goal-status'].textContent.split('قووول!').length,2);
        assert.equal(Object.keys(timers).length,1);
        ''')

    def test_expiry_clears_without_another_poll_or_fetch(self):
        self.run_js('''
        observeGoalScores(feed([liveFixture(1)]),null);
        clock+=15000; observeGoalScores(feed([liveFixture(1,1)]),null);
        const cards=drawCopies(liveFixture(1,1));
        assert.equal(badges().length,2);
        const scheduled=Object.values(timers)[0];
        assert.equal(scheduled.delay,20025);
        clock+=20025; scheduled.fn();
        assert.equal(badges().length,0);
        assert(cards.every(c=>!c.classList.contains('has-goal')));
        assert.equal(Object.keys(timers).length,0);
        ''')

    def test_rerenders_dont_renew_goal_or_announce_each_copy(self):
        self.run_js('''
        observeGoalScores(feed([liveFixture(1)]),null);
        clock+=15000; observeGoalScores(feed([liveFixture(1,1)]),null); drawCopies(liveFixture(1,1));
        const expiry=goalTracker.expires(1), message=ids['fb-goal-status'].textContent;
        clock+=10000; observeGoalScores(feed([liveFixture(1,1)]),null); drawCopies(liveFixture(1,1));
        assert.equal(goalTracker.expires(1),expiry);
        assert.equal(ids['fb-goal-status'].textContent,message);
        assert.equal(Object.values(timers)[0].delay,10025);
        ''')

    def test_score_correction_removes_badge_instead_of_another_goal(self):
        self.run_js('''
        observeGoalScores(feed([liveFixture(1)]),null);
        clock+=15000; observeGoalScores(feed([liveFixture(1,1)]),null); drawCopies(liveFixture(1,1));
        clock+=3000; observeGoalScores(feed([liveFixture(1,0)]),null); drawCopies(liveFixture(1,0));
        assert.equal(badges().length,0); assert.equal(Object.keys(timers).length,0);
        ''')

    def test_stale_payload_recovery_rebaselines(self):
        self.run_js('''
        observeGoalScores(feed([liveFixture(1)]),null);
        clock+=15000; observeGoalScores(feed([liveFixture(1,1)],150000),null);
        assert.equal(goalFeedFresh,false);
        clock+=15000; observeGoalScores(feed([liveFixture(1,2)]),null); drawCopies(liveFixture(1,2));
        assert.equal(badges().length,0);
        clock+=15000; observeGoalScores(feed([liveFixture(1,3)]),null); drawCopies(liveFixture(1,3));
        assert.equal(badges().length,2);
        ''')

    def test_unknown_or_future_source_timestamp_never_alerts(self):
        self.run_js('''
        observeGoalScores(feed([liveFixture(1)]),null);
        clock+=15000; observeGoalScores({matches:[liveFixture(1,1)]},null); drawCopies(liveFixture(1,1));
        assert.equal(badges().length,0);
        observeGoalScores(feed([liveFixture(1,2)],-60000),null); drawCopies(liveFixture(1,2));
        assert.equal(badges().length,0);
        ''')

    def test_live_feed_wins_over_same_id_in_today(self):
        self.run_js('''
        observeGoalScores(feed([liveFixture(1)]),feed([liveFixture(1)]));
        clock+=15000; observeGoalScores(feed([liveFixture(1,1)]),feed([liveFixture(1,0)])); drawCopies(liveFixture(1,1));
        const expiry=goalTracker.expires(1);
        assert.equal(badges().length,2);
        clock+=1000; observeGoalScores(feed([liveFixture(1,1)]),feed([liveFixture(1,0)]));
        assert.equal(goalTracker.expires(1),expiry);
        ''')

    def test_fresh_final_can_show_a_last_minute_goal_but_initial_final_cannot(self):
        self.run_js('''
        observeGoalScores(feed([liveFixture(1)]),null);
        clock+=15000; observeGoalScores(feed([]),feed([liveFixture(1,1,0,'FT')])); drawCopies(liveFixture(1,1,0,'FT'));
        assert.equal(badges().length,2);
        resetGoalAlerts(); observeGoalScores(feed([]),feed([liveFixture(1,1,0,'FT')])); drawCopies(liveFixture(1,1,0,'FT'));
        assert.equal(badges().length,0);
        ''')

    def test_background_and_bfcache_dont_replay_old_goals(self):
        self.run_js('''
        observeGoalScores(feed([liveFixture(1)]),null);
        clock+=15000; observeGoalScores(feed([liveFixture(1,1)]),null); drawCopies(liveFixture(1,1));
        document.hidden=true; listeners.visibilitychange();
        assert.equal(badges().length,0);
        document.hidden=false; clock+=15000;
        observeGoalScores(feed([liveFixture(1,3)]),null); drawCopies(liveFixture(1,3));
        assert.equal(badges().length,0);
        clock+=15000; observeGoalScores(feed([liveFixture(1,4)]),null); drawCopies(liveFixture(1,4));
        assert.equal(badges().length,2);
        listeners['window:pageshow']({persisted:true});
        assert.equal(badges().length,0);
        ''')

    def test_late_snapshot_is_ignored(self):
        self.run_js('''
        observeGoalScores(feed([liveFixture(1)]),null);
        clock+=15000; observeGoalScores(feed([liveFixture(1,1)]),null); drawCopies(liveFixture(1,1));
        const expiry=goalTracker.expires(1);
        clock+=1000; observeGoalScores(feed([liveFixture(1,0)],20000),null); drawCopies(liveFixture(1,0));
        assert.equal(badges().length,0);
        clock+=1000; observeGoalScores(feed([liveFixture(1,1)]),null); drawCopies(liveFixture(1,1));
        assert.equal(goalTracker.expires(1),expiry);
        ''')


if __name__=='__main__': unittest.main()
