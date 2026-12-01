"""Homepage goal badge, composed into canonical Blogger XML without extra requests."""
from pathlib import Path
import re
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / 'themes/Footballcia_Theme.xml'
JS_START = '    // FOOTBALLCIA_GOAL_ALERT_V1_START'
JS_END = '    // FOOTBALLCIA_GOAL_ALERT_V1_END'
CSS_START = '/* FOOTBALLCIA_GOAL_ALERT_CSS_V1_START */'
CSS_END = '/* FOOTBALLCIA_GOAL_ALERT_CSS_V1_END */'
CSS = '''/* FOOTBALLCIA_GOAL_ALERT_CSS_V1_START */
#fb-home .match.has-goal,#fb-home .strip-match.has-goal{position:relative;background:#eafff1!important;box-shadow:inset 0 0 0 2px #16864c;padding-top:36px!important}
#fb-home .fb-goal-badge{position:absolute;top:5px;left:50%;transform:translateX(-50%);z-index:1;display:inline-flex;align-items:center;justify-content:center;gap:6px;white-space:nowrap;pointer-events:none;border-radius:999px;background:#08743d;color:#fff;padding:2px 13px;line-height:1.5;font-size:16px;font-weight:900;box-shadow:0 2px 7px rgba(8,116,61,.16)}
#fb-home .fb-goal-ball{font-size:18px;line-height:1}
#fb-home .fb-goal-announcer{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap}
/* FOOTBALLCIA_GOAL_ALERT_CSS_V1_END */
'''
# Timers below only expire visible badges; they never fetch fixture data.
UI_JS = r'''    var goalTracker = createGoalTracker({ durationMs: 20000, maxGapMs: 120000 });
    var goalExpiryTimer = null, goalAnnounced = Object.create(null), goalLastStamp = 0, goalFeedFresh = false;
    function goalBadge() {
      return h("span", { class: "fb-goal-badge", "aria-hidden": "true" }, [
        h("span", { class: "fb-goal-ball", text: "⚽" }), h("strong", { text: "قووول!" })
      ]);
    }
    function decorateGoalCard(card, key) {
      if (key && goalFeedFresh && goalTracker.active(key, Date.now())) {
        card.classList.toggle("has-goal", true);
        card.appendChild(goalBadge());
      }
      return card;
    }
    function paintGoalAlerts() {
      if (goalExpiryTimer !== null) clearTimeout(goalExpiryTimer);
      goalExpiryTimer = null;
      var now = Date.now(), next = 0, announced = Object.create(null), messages = [];
      var nodes = box.querySelectorAll(".match[data-match-id],.strip-match[data-match-id]");
      for (var i = 0; i < nodes.length; i++) {
        var card = nodes[i], key = card.getAttribute("data-match-id");
        var active = goalFeedFresh && !document.hidden && goalTracker.active(key, now);
        card.classList.toggle("has-goal", active);
        var badge = card.querySelector(".fb-goal-badge");
        if (active) {
          if (!badge) card.appendChild(goalBadge());
          var expiry = goalTracker.expires(key);
          if (!next || expiry < next) next = expiry;
          if (!announced[key] && goalAnnounced[key] !== expiry) {
            var m = matchStore[key];
            messages.push("قووول!" + (m ? " في مباراة " + tn(m.home) + " و" + tn(m.away) : ""));
          }
          announced[key] = expiry;
        } else if (badge && badge.parentNode) {
          badge.parentNode.removeChild(badge);
        }
      }
      goalAnnounced = announced;
      var status = document.getElementById("fb-goal-status");
      if (!status) {
        status = h("div", { id: "fb-goal-status", class: "fb-goal-announcer", role: "status", "aria-live": "polite", "aria-atomic": "true" });
        box.appendChild(status);
      }
      if (messages.length) status.textContent = messages.join(". ");
      if (next > now) goalExpiryTimer = setTimeout(paintGoalAlerts, next - now + 25);
    }
    function resetGoalAlerts() {
      goalTracker = createGoalTracker({ durationMs: 20000, maxGapMs: 120000 });
      goalLastStamp = 0;
      goalFeedFresh = false;
      paintGoalAlerts();
    }
    function observeGoalScores(liveData, todayData) {
      var now = Date.now();
      var stamp = liveData && Date.parse(liveData.updated || "");
      // Ignore stale fallback files, unknown timestamps, background catch-up and clock-skewed payloads.
      if (document.hidden || !isFinite(stamp) || stamp > now + 30000 || now - stamp > 120000) {
        resetGoalAlerts();
        return;
      }
      goalFeedFresh = false;
      if (stamp < goalLastStamp) return;
      goalLastStamp = stamp;
      goalFeedFresh = true;
      var matches = ((liveData && liveData.matches) || []).filter(isEligibleMatch);
      var todayStamp = todayData && Date.parse(todayData.updated || "");
      // Live is first/authoritative. A fresh today feed can also contain a just-finished last-minute goal.
      if (isFinite(todayStamp) && todayStamp <= now + 30000 && now - todayStamp <= 120000) {
        matches = matches.concat((todayData.matches || []).filter(isEligibleMatch));
      }
      goalTracker.observe(matches, now);
    }
    document.addEventListener("visibilitychange", function () { if (document.hidden) resetGoalAlerts(); });
    window.addEventListener("pageshow", function (e) { if (e.persisted) resetGoalAlerts(); });
'''


def runtime_js():
    tracker = (ROOT / 'tools/goal_alert_tracker.js').read_text(encoding='utf-8')
    assert '// GOAL_TRACKER_EXPORTS' in tracker
    tracker = tracker.split('// GOAL_TRACKER_EXPORTS', 1)[0].strip()
    tracker = '\n'.join('    ' + line if line else '' for line in tracker.splitlines())
    return JS_START + '\n' + tracker + '\n' + UI_JS + JS_END + '\n'


def replace_once(text, old, new):
    if old not in text:
        raise ValueError('Expected exactly one goal integration anchor: ' + old[:90])
    if text.count(old) != 1:
        raise ValueError('Ambiguous goal integration anchor: ' + old[:90])
    return text.replace(old, new, 1)


def apply_goal_alerts(text):
    block = runtime_js()
    if JS_START in text:
        if text.count(JS_START) != 1 or text.count(JS_END) != 1:
            raise ValueError('Incomplete or repeated goal alert markers')
        text = re.sub(re.escape(JS_START) + r'[\s\S]*?' + re.escape(JS_END) + r'\n?', lambda _: block, text, count=1)
        text = re.sub(re.escape(CSS_START) + r'[\s\S]*?' + re.escape(CSS_END) + r'\n?', lambda _: CSS, text, count=1)
        ET.fromstring(text)
        return text
    text = replace_once(text, '    var lastScore = {};', block.rstrip('\n'))
    old = '''      var sc = (m.gh == null ? "-" : m.gh) + ":" + (m.ga == null ? "-" : m.ga);
      var changed = live && key && lastScore[key] != null && lastScore[key] !== sc;
      if (key) lastScore[key] = sc;
'''
    text = replace_once(text, old, '')
    old = '''      return h("div", { class: "match" + (live ? " is-live" : "") + (changed ? " flash" : ""), role: "button", tabindex: "0", "data-match-id": key, "aria-label": label }, kids);'''
    new = '''      return decorateGoalCard(h("div", { class: "match" + (live ? " is-live" : ""), role: "button", tabindex: "0", "data-match-id": key, "aria-label": label }, kids), key);'''
    text = replace_once(text, old, new)
    old = '''      return h("div", { class: "strip-match", role: "button", tabindex: "0", "data-match-id": key,'''
    new = '''      return decorateGoalCard(h("div", { class: "strip-match", role: "button", tabindex: "0", "data-match-id": key,'''
    text = replace_once(text, old, new)
    old = '''        h("small", { class: "strip-status" + (live ? " live" : ""), "data-lm": live && key ? key : null, text: status })
      ]);'''
    new = '''        h("small", { class: "strip-status" + (live ? " live" : ""), "data-lm": live && key ? key : null, text: status })
      ]), key);'''
    text = replace_once(text, old, new)
    text = replace_once(text, '        renderHomeMatches(live, today, days);', '        observeGoalScores(r[0], r[1]);\n        renderHomeMatches(live, today, days);')
    text = replace_once(text, '        applySearch();\n        refreshOpenModal();', '        applySearch();\n        paintGoalAlerts();\n        refreshOpenModal();')
    start = text.index("<div id='fb-home'>")
    end = text.rindex('/*]]>*/</style>', 0, start)
    text = text[:end] + CSS + text[end:]
    ET.fromstring(text)
    return text.rstrip('\n') + '\n'


if __name__ == '__main__':
    import argparse
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('path', nargs='?', default=TARGET, type=Path)
    args = p.parse_args()
    args.path.write_text(apply_goal_alerts(args.path.read_text(encoding='utf-8')), encoding='utf-8')
