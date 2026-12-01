"""Offline live-update regressions against the actual, complete ``match.js``.

Each scenario runs in a fresh Node vm with a small DOM, deterministic Date and
scheduler, and queued fetch responses. No browser, network, real-time waits, or
third-party JS packages are used. The only source instrumentation exposes the
IIFE's lexical bindings; the page bootstrap and all production functions run.
"""
import json
from pathlib import Path
import re
import shutil
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


HARNESS = r'''
"use strict";
const assert = require("node:assert/strict");
const vm = require("node:vm");
const SOURCE = __SOURCE__;
const START = Date.parse("2026-12-01T18:30:00Z");

function decode(text) {
  return String(text).replace(/&(amp|lt|gt|quot|#39|#x27|nbsp);/g,
    (_, key) => ({amp: "&", lt: "<", gt: ">", quot: '"', "#39": "'", "#x27": "'", nbsp: " "})[key]);
}
class Element {
  constructor(tag = "div", text = "") {
    this.tagName = tag.toUpperCase(); this.attrs = {}; this.children = [];
    this.parentNode = null; this._text = text; this.style = {}; this.listeners = {};
  }
  appendChild(node) { node.parentNode = this; this.children.push(node); return node; }
  removeChild(node) { this.children = this.children.filter(n => n !== node); node.parentNode = null; return node; }
  replaceChildren(...nodes) { this._text = ""; this.children = []; nodes.forEach(n => this.appendChild(n)); }
  setAttribute(key, value) { this.attrs[key] = String(value); }
  getAttribute(key) { return Object.hasOwn(this.attrs, key) ? this.attrs[key] : null; }
  hasAttribute(key) { return Object.hasOwn(this.attrs, key); }
  removeAttribute(key) { delete this.attrs[key]; }
  get className() { return this.attrs.class || ""; }
  set className(value) { this.attrs.class = String(value); }
  get hidden() { return this.hasAttribute("hidden"); }
  set hidden(value) { if (value) this.setAttribute("hidden", ""); else this.removeAttribute("hidden"); }
  get dataset() {
    const self = this;
    return new Proxy({}, {
      get: (_, key) => self.getAttribute("data-" + String(key).replace(/[A-Z]/g, c => "-" + c.toLowerCase())),
      set: (_, key, value) => { self.setAttribute("data-" + String(key).replace(/[A-Z]/g, c => "-" + c.toLowerCase()), value); return true; }
    });
  }
  get classList() {
    const self = this;
    function change(name, on) {
      const classes = new Set(self.className.split(/\s+/).filter(Boolean));
      if (on) classes.add(name); else classes.delete(name);
      self.className = [...classes].join(" "); return on;
    }
    return {
      contains: name => self.className.split(/\s+/).includes(name),
      add: (...names) => names.forEach(name => change(name, true)),
      remove: (...names) => names.forEach(name => change(name, false)),
      toggle: (name, on) => change(name, on === undefined ? !self.classList.contains(name) : !!on)
    };
  }
  get textContent() { return this._text + this.children.map(n => n.textContent).join(""); }
  set textContent(value) { this._text = String(value); this.children = []; }
  get innerText() { return this.textContent; }
  set innerText(value) { this.textContent = value; }
  get innerHTML() {
    if (this.tagName === "#TEXT") return this._text;
    return this._text + this.children.map(n => n.tagName === "#TEXT" ? n._text :
      "<" + n.tagName.toLowerCase() + Object.entries(n.attrs).map(([k, v]) => " " + k + "='" + v + "'").join("") + ">" + n.innerHTML + "</" + n.tagName.toLowerCase() + ">").join("");
  }
  set innerHTML(html) {
    this._text = ""; this.children = []; const stack = [this];
    const voids = /^(IMG|BR|HR|INPUT|META|LINK|SOURCE|WBR)$/;
    for (const token of String(html).match(/<!--[\s\S]*?-->|<[^>]+>|[^<]+/g) || []) {
      if (token.startsWith("<!--")) continue;
      if (token.startsWith("</")) {
        const tag = token.slice(2, -1).trim().toUpperCase();
        for (let i = stack.length - 1; i > 0; i--) if (stack[i].tagName === tag) { stack.length = i; break; }
      } else if (token.startsWith("<")) {
        const tag = /^<([\w-]+)/.exec(token); if (!tag) continue;
        const node = new Element(tag[1]);
        const attrs = token.slice(tag[0].length, token.length - 1);
        const pattern = /([^\s=\/>]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?/g;
        let attr;
        while ((attr = pattern.exec(attrs))) node.setAttribute(attr[1], decode(attr[2] ?? attr[3] ?? attr[4] ?? ""));
        stack[stack.length - 1].appendChild(node);
        if (!voids.test(node.tagName) && !token.endsWith("/>")) stack.push(node);
      } else stack[stack.length - 1].appendChild(new Element("#text", decode(token)));
    }
  }
  matches(selector) {
    const attrs = [...selector.matchAll(/\[([^\]=]+)(?:=["']?([^\]"']*)["']?)?\]/g)];
    const rest = selector.replace(/\[[^\]]+\]/g, "");
    const tag = /^[\w-]+/.exec(rest);
    if (tag && this.tagName !== tag[0].toUpperCase()) return false;
    for (const match of rest.matchAll(/\.([\w-]+)/g)) if (!this.classList.contains(match[1])) return false;
    const id = /#([\w-]+)/.exec(rest); if (id && this.getAttribute("id") !== id[1]) return false;
    return attrs.every(([, name, value]) => this.hasAttribute(name) && (value === undefined || this.getAttribute(name) === value));
  }
  querySelectorAll(selector) {
    const out = [], variants = selector.split(",").map(s => s.trim().split(/\s+/));
    function matchesChain(node, parts) {
      if (!node.matches(parts[parts.length - 1])) return false;
      let parent = node.parentNode;
      for (let i = parts.length - 2; i >= 0; i--) {
        while (parent && !parent.matches(parts[i])) parent = parent.parentNode;
        if (!parent) return false; parent = parent.parentNode;
      }
      return true;
    }
    function walk(node) { node.children.forEach(child => {
      if (variants.some(parts => matchesChain(child, parts))) out.push(child); walk(child);
    }); }
    walk(this); return out;
  }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
  addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
}
function fixture(overrides = {}) {
  return Object.assign({
    id: 9001, status: "2H", elapsed: 68, extra: null,
    kickoff: "2026-12-01T17:00:00Z",
    home: {id: 101, name: "Home Team", logo: "home.png"},
    away: {id: 202, name: "Away Team", logo: "away.png"},
    league: {id: 39, name: "Test League", logo: "league.png", round: "Regular Season - 5"},
    goals: {home: 0, away: 0}, events: []
  }, overrides);
}
function goal(overrides = {}) {
  return Object.assign({p: "Scorer", team: 101, type: "Goal", detail: "Normal Goal", m: 68, x: null}, overrides);
}
function deferred() {
  let resolve, reject; const promise = new Promise((ok, fail) => { resolve = ok; reject = fail; });
  return {promise, resolve, reject};
}
async function settle() { for (let i = 0; i < 35; i++) await Promise.resolve(); }
async function boot(first = fixture()) {
  let now = START, nextTimer = 0, rootWrites = 0;
  const timers = new Map(), queue = [first], requests = [], auxiliary = [];
  const root = new Element("div"); root.setAttribute("id", "mc-root"); root.setAttribute("data-id", "9001");
  const descriptor = Object.getOwnPropertyDescriptor(Element.prototype, "innerHTML");
  Object.defineProperty(root, "innerHTML", {
    get: () => descriptor.get.call(root),
    set: value => { rootWrites++; descriptor.set.call(root, value); }
  });
  const doc = new Element("document"); doc.hidden = false; doc.title = "";
  doc.head = doc.appendChild(new Element("head")); doc.body = doc.appendChild(new Element("body"));
  doc.body.appendChild(root); doc.createElement = tag => new Element(tag);
  doc.createTextNode = text => new Element("#text", String(text));
  doc.getElementById = id => id === "mc-root" ? root : doc.querySelector("#" + id);
  const win = new Element("window");
  const location = {search: "?id=9001", href: "https://example.invalid/p/match.html?id=9001",
    reload() { throw new Error("Manual page reload is forbidden"); }};
  function schedule(fn, delay, repeat) {
    const id = ++nextTimer;
    timers.set(id, {fn, at: now + Number(delay || 0), delay: Number(delay || 0), repeat}); return id;
  }
  class FakeDate extends Date { constructor(...args) { super(...(args.length ? args : [now])); } static now() { return now; } }
  function response(value) {
    if (value instanceof Error) return Promise.reject(value);
    if (value && value.promise) return value.promise.then(response);
    if (value && value.httpStatus) return Promise.resolve({ok: false, status: value.httpStatus, json: async () => ({})});
    return Promise.resolve({ok: true, status: 200, json: async () => JSON.parse(JSON.stringify(value))});
  }
  const context = vm.createContext({
    document: doc, window: win, location, Date: FakeDate, URLSearchParams, console,
    setTimeout: (fn, delay) => schedule(fn, delay, false),
    clearTimeout: id => timers.delete(id),
    setInterval: (fn, delay) => schedule(fn, delay, true),
    clearInterval: id => timers.delete(id),
    fetch(url, options) {
      if (String(url).includes("/match.json?id=9001")) {
        requests.push({url: String(url), options, at: now});
        if (!queue.length) return Promise.reject(new Error("No queued match response (network is disabled)"));
        return response(queue.shift());
      }
      if (/names_cache\.json|names_ar\.json|embed_tweets\.json|embed_videos\.json/.test(String(url))) {
        auxiliary.push(String(url)); return response({});
      }
      throw new Error("Unexpected fetch URL (network is disabled): " + url);
    }
  });
  for (const key of ["setTimeout", "clearTimeout", "setInterval", "clearInterval", "fetch", "Date", "location"]) win[key] = context[key];
  win.document = doc;
  const end = SOURCE.lastIndexOf("})();"); assert(end >= 0, "Expected the actual page IIFE");
  const instrumented = SOURCE.slice(0, end) +
    '\n globalThis.__centerRead = function(name) { return eval(name); };\n' + SOURCE.slice(end);
  vm.runInContext(instrumented, context, {filename: "match.js", timeout: 2000});
  await settle();
  const h = {
    root, doc, win, requests, auxiliary, timers,
    now: () => now, writes: () => rootWrites,
    read: name => context.__centerRead(name),
    call: (name, ...args) => context.__centerRead(name)(...args),
    queue: (...values) => queue.push(...values),
    jump: ms => { now += ms; },
    async emit(target, type, event = {}) {
      for (const fn of (target === "document" ? doc : win).listeners[type] || []) fn(event);
      await settle();
    },
    async tick(ms) {
      const until = now + ms; let steps = 0;
      for (;;) {
        const due = [...timers.entries()].filter(([, t]) => t.at <= until).sort((a, b) => a[1].at - b[1].at || a[0] - b[0])[0];
        if (!due) break;
        assert(++steps < 20000, "Runaway timer scheduling");
        const [id, timer] = due; now = Math.max(now, timer.at);
        if (timer.repeat) timer.at = now + timer.delay; else timers.delete(id);
        timer.fn(); await settle();
      }
      now = until; await settle();
    },
    async load(value) { if (value !== undefined) queue.push(value); await h.call("load"); await settle(); },
    badge: () => root.querySelector(".mc-head .mc-goal-alert"),
    status: () => root.querySelector(".mc-st[data-match-status]"),
    visible: () => {
      const b = h.badge();
      return !!b && !b.hidden && b.style.display !== "none";
    },
    minute: () => {
      const n = h.status(); assert(n, "The actual header must expose .mc-st[data-match-status]");
      const match = n.textContent.match(/(\d+)(?:\s*\+\s*(\d+))?/);
      return match ? Number(match[1]) + Number(match[2] || 0) : null;
    }
  };
  return h;
}
'''


@unittest.skipUnless(NODE, "Node.js required for offline match-center regressions")
class MatchCenterLiveUpdateTests(unittest.TestCase):
    def run_js(self, code):
        # Read at execution time so tests always exercise the current actual file.
        source = (ROOT / "match.js").read_text(encoding="utf-8")
        script = HARNESS.replace("__SOURCE__", json.dumps(source, ensure_ascii=False))
        script += "\n(async () => {\n" + code + "\n})().catch(error => { console.error(error.stack); process.exitCode = 1; });\n"
        result = subprocess.run([NODE], input=script, text=True, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_canonical_goal_tracker_is_bundled_without_behavioral_fork(self):
        source = (ROOT / "match.js").read_text(encoding="utf-8")
        tracker = (ROOT / "tools" / "goal_alert_tracker.js").read_text(encoding="utf-8")
        canonical = tracker[tracker.index("function createGoalTracker("):tracker.index("// GOAL_TRACKER_EXPORTS")].strip()
        # Indentation is immaterial when embedding the exact canonical factory.
        normalize = lambda text: "\n".join(line.strip() for line in text.splitlines() if line.strip())
        self.assertIn(normalize(canonical), normalize(source))
        self.assertEqual(len(re.findall(r"\bfunction\s+createGoalTracker\s*\(", source)), 1)
        embedded = source.split("  // BEGIN SHARED GOAL TRACKER — tools/goal_alert_tracker.js\n", 1)[1].split("  // END SHARED GOAL TRACKER", 1)[0].rstrip("\n")
        expected = "\n".join("  " + line if line else "" for line in tracker.split("// GOAL_TRACKER_EXPORTS", 1)[0].strip().splitlines())
        self.assertEqual(embedded, expected, "The canonical tracker must stay byte-identical, including whitespace")

    def test_first_response_baselines_existing_goals_and_badge_is_hidden(self):
        self.run_js(r'''
        const h = await boot(fixture({goals: {home: 3, away: 2}, events: [goal()]}));
        assert.equal(h.requests.length, 1); assert.equal(h.auxiliary.length, 4);
        assert(h.badge(), "Goal badge must be part of the real match header");
        assert.equal(h.visible(), false, "Old goals must not flash on first load");
        assert(h.status()); assert.equal(h.minute(), 68);
        const tracker = h.read("centerGoalTracker");
        assert.equal(typeof tracker.observe, "function"); assert.equal(tracker.active(9001, h.now()), false);
        assert.equal(h.requests[0].options.cache, "no-store");
        ''')

    def test_home_and_away_score_increases_alert_without_any_new_event(self):
        self.run_js(r'''
        for (const side of ["home", "away"]) {
          const h = await boot(); h.jump(15000);
          const goals = {home: 0, away: 0}; goals[side] = 1;
          await h.load(fixture({goals}));
          assert.equal(h.visible(), true, side + " score increment must alert even with unchanged events=[]");
          assert(h.badge().textContent.includes("GOAL!"), "The requested visual goal label is English");
          assert.equal(h.read("centerGoalTracker").active(9001, h.now()), true);
        }
        ''')

    def test_badge_expires_locally_after_twenty_seconds_without_fetch(self):
        self.run_js(r'''
        const h = await boot(); h.jump(5000);
        await h.load(fixture({goals: {home: 1, away: 0}}));
        const count = h.requests.length;
        assert.equal(h.visible(), true);
        await h.tick(19999); assert.equal(h.visible(), true, "Must not expire early");
        await h.tick(101); assert.equal(h.visible(), false, "A local timeout must hide the badge");
        assert.equal(h.requests.length, count, "Expiry must not fetch or reload the page");
        ''')

    def test_late_events_rerenders_and_unchanged_scores_do_not_extend_or_reflash(self):
        self.run_js(r'''
        const h = await boot(); h.jump(5000);
        await h.load(fixture({goals: {home: 1, away: 0}}));
        const expires = h.read("centerGoalTracker").expires(9001);
        h.jump(5000);
        await h.load(fixture({goals: {home: 1, away: 0}, events: [goal()]}));
        h.call("render"); h.call("syncGoalAlert");
        assert.equal(h.visible(), true);
        assert.equal(h.read("centerGoalTracker").expires(9001), expires);
        await h.tick(15100); assert.equal(h.visible(), false);
        await h.load(fixture({goals: {home: 1, away: 0}, events: [goal({a: "Late assist"})]}));
        assert.equal(h.visible(), false, "Event metadata is not a new goal");
        assert.equal(h.read("centerGoalTracker").expires(9001), expires);
        ''')

    def test_var_decrease_and_score_redistribution_clear_instead_of_flashing(self):
        self.run_js(r'''
        for (const corrected of [{home: 0, away: 0}, {home: 0, away: 1}]) {
          const h = await boot(); h.jump(10000);
          await h.load(fixture({goals: {home: 1, away: 0}})); assert(h.visible());
          h.jump(1000); await h.load(fixture({goals: corrected}));
          assert.equal(h.visible(), false, "A simultaneous increase and decrease is a correction, not a goal");
          assert.equal(h.read("centerGoalTracker").active(9001, h.now()), false);
        }
        ''')

    def test_shootout_ignores_ordinary_goals_and_requires_its_own_baseline(self):
        self.run_js(r'''
        for (const initialStatus of ["P", "2H"]) {
          const h = await boot(fixture({status: initialStatus})); h.jump(15000);
          await h.load(fixture({status: "P", goals: {home: 1, away: 0},
            score: {penalty: {home: 1, away: 0}}, events: [goal({detail: "Penalty"})]}));
          assert.equal(h.visible(), false);
          h.jump(15000);
          await h.load(fixture({status: "P", goals: {home: 2, away: 0}, score: {penalty: {home: 1, away: 0}}}));
          assert.equal(h.visible(), false);
          h.jump(15000);
          await h.load(fixture({status: "P", goals: {home: 2, away: 0}, score: {penalty: {home: 2, away: 0}}}));
          assert.equal(h.visible(), true, "Only the separate, baselined shootout increase may alert");
          assert.equal(h.read("centerGoalTracker").active(9001, h.now()), false);
        }
        ''')

    def test_last_live_goal_can_arrive_with_final_but_initial_final_is_baseline(self):
        self.run_js(r'''
        for (const status of ["FT", "AET"]) {
          const h = await boot(); h.jump(15000);
          await h.load(fixture({status, goals: {home: 1, away: 0}})); assert.equal(h.visible(), true);
          const initial = await boot(fixture({status, goals: {home: 1, away: 0}, events: [goal()]}));
          assert.equal(initial.visible(), false);
        }
        ''')

    def test_invalid_score_then_recovery_rebaselines_instead_of_false_goal(self):
        self.run_js(r'''
        for (const invalid of [null, "1", -1, 1.5]) {
          const h = await boot(); h.jump(1000);
          await h.load(fixture({goals: {home: invalid, away: 0}})); assert.equal(h.visible(), false);
          h.jump(1000); await h.load(fixture({goals: {home: 2, away: 0}})); assert.equal(h.visible(), false);
          h.jump(1000); await h.load(fixture({goals: {home: 3, away: 0}})); assert.equal(h.visible(), true);
        }
        ''')

    def test_visibility_hidden_resets_badge_and_next_response_is_a_baseline(self):
        self.run_js(r'''
        const h = await boot(); h.jump(10000);
        await h.load(fixture({goals: {home: 1, away: 0}})); assert(h.visible());
        h.doc.hidden = true; await h.emit("document", "visibilitychange"); assert.equal(h.visible(), false);
        const count = h.requests.length; await h.tick(120000); assert.equal(h.requests.length, count);
        h.queue(fixture({goals: {home: 4, away: 0}})); h.doc.hidden = false;
        await h.emit("document", "visibilitychange"); assert.equal(h.requests.length, count + 1);
        assert.equal(h.visible(), false, "Background goals must not replay on resume");
        h.jump(1000); await h.load(fixture({goals: {home: 5, away: 0}})); assert.equal(h.visible(), true);
        ''')

    def test_bfcache_pageshow_resets_active_badge_without_forcing_fresh_fetch(self):
        self.run_js(r'''
        const h = await boot(); h.jump(10000);
        await h.load(fixture({goals: {home: 1, away: 0}})); assert(h.visible());
        const count = h.requests.length;
        await h.emit("window", "pageshow", {persisted: true});
        assert.equal(h.visible(), false); assert.equal(h.requests.length, count);
        h.jump(1000); await h.load(fixture({goals: {home: 3, away: 0}})); assert.equal(h.visible(), false);
        h.jump(1000); await h.load(fixture({goals: {home: 4, away: 0}})); assert.equal(h.visible(), true);
        ''')

    def test_live_polling_is_thirty_seconds_with_two_polls_per_minute(self):
        self.run_js(r'''
        const h = await boot(); h.queue(fixture({elapsed: 69}));
        await h.tick(29999); assert.equal(h.requests.length, 1, "No live poll before 30 seconds");
        await h.tick(1); assert.equal(h.requests.length, 2);
        h.queue(fixture({elapsed: 70}));
        await h.tick(29999); assert.equal(h.requests.length, 2);
        await h.tick(1); assert.equal(h.requests.length, 3, "Two live polls per 60 seconds, in addition to bootstrap");
        assert.deepEqual(h.requests.map(r => r.at - START), [0, 30000, 60000]);
        assert(h.requests.every(r => r.options.cache === "no-store"));
        ''')

    def test_not_started_polling_keeps_existing_five_minute_interval(self):
        self.run_js(r'''
        const h = await boot(fixture({status: "NS", elapsed: null}));
        h.queue(fixture({status: "NS", elapsed: null}));
        await h.tick(299999); assert.equal(h.requests.length, 1);
        await h.tick(1); assert.equal(h.requests.length, 2);
        ''')

    def test_final_response_stops_live_polling_and_resumes_only_after_sixty_seconds(self):
        self.run_js(r'''
        const h = await boot(); h.queue(fixture({status: "FT", elapsed: 90}));
        await h.tick(30000); assert.equal(h.requests.length, 2);
        assert.equal(h.read("data").status, "FT");
        await h.tick(59999); assert.equal(h.requests.length, 2, "Final status must cancel the 30-second live poll");
        await h.emit("window", "online"); assert.equal(h.requests.length, 2, "Final resume remains fresh for 60 seconds");
        h.queue(fixture({status: "FT", elapsed: 90})); await h.tick(1);
        assert.equal(h.requests.length, 2, "Final status must not poll periodically at 60 seconds either");
        await h.emit("window", "online"); assert.equal(h.requests.length, 3);
        ''')

    def test_load_deduplicates_requests_while_one_is_in_flight(self):
        self.run_js(r'''
        const h = await boot(); const pending = deferred(); h.queue(pending);
        const one = h.call("load"), two = h.call("load"), three = h.call("load");
        await settle(); assert.equal(h.requests.length, 2, "Only one new request may be in flight");
        pending.resolve(fixture({elapsed: 69})); await Promise.all([one, two, three]); await settle();
        assert.equal(h.minute(), 69);
        await h.load(fixture({elapsed: 70})); assert.equal(h.requests.length, 3, "Guard must clear on success");
        ''')

    def test_failed_request_releases_inflight_guard_for_the_next_attempt(self):
        self.run_js(r'''
        const h = await boot(); h.queue(new Error("offline"));
        await h.call("load").catch(() => {}); await settle();
        await h.load(fixture({elapsed: 69}));
        assert.equal(h.requests.length, 3); assert.equal(h.minute(), 69);
        ''')

    def test_live_poll_ticks_do_not_burst_while_a_request_is_in_flight(self):
        self.run_js(r'''
        const h = await boot(); const pending = deferred(); h.queue(pending);
        await h.tick(30000); assert.equal(h.requests.length, 2);
        await h.tick(60000); assert.equal(h.requests.length, 2, "Pending request must absorb subsequent 30-second poll ticks");
        await h.emit("window", "online"); await h.emit("document", "visibilitychange");
        assert.equal(h.requests.length, 2, "Resume events must not add an in-flight burst either");
        pending.resolve(fixture({elapsed: 69})); await settle();
        await h.tick(29999); assert.equal(h.requests.length, 2, "Settling must not replay skipped poll ticks");
        h.queue(fixture({elapsed: 70})); await h.tick(1);
        assert.equal(h.requests.length, 3, "Resume the normal 30-second cadence after success");
        ''')

    def test_initial_failure_recovers_on_sixty_second_retry_without_manual_reload(self):
        self.run_js(r'''
        const h = await boot(new Error("offline")); assert.equal(h.requests.length, 1);
        assert(h.root.textContent.includes("تعذر"), "The initial failure should still show its error message");
        h.queue(fixture()); await h.tick(59999); assert.equal(h.requests.length, 1);
        await h.tick(1); assert.equal(h.requests.length, 2);
        assert(h.status(), "The retry must render successful data without a reload");
        assert.equal(h.visible(), false);
        ''')

    def test_resume_events_do_not_fetch_while_last_response_is_fresh(self):
        self.run_js(r'''
        for (const [status, age] of [["2H", 29999], ["NS", 299999], ["FT", 59999], ["TBD", 59999]]) {
          const h = await boot(fixture({status})); h.jump(age);
          for (let i = 0; i < 3; i++) {
            await h.emit("document", "visibilitychange");
            await h.emit("window", "pageshow", {persisted: false}); await h.emit("window", "online");
          }
          assert.equal(h.requests.length, 1, status + " must use its status-specific freshness interval");
        }
        ''')

    def test_each_resume_event_catches_up_a_stale_response_exactly_once(self):
        self.run_js(r'''
        for (const [target, type] of [["document", "visibilitychange"], ["window", "pageshow"], ["window", "online"]]) {
          for (const [status, age] of [["2H", 30000], ["NS", 300000], ["FT", 60000], ["TBD", 60000]]) {
            const h = await boot(fixture({status})); h.jump(age); const pending = deferred(); h.queue(pending);
            await h.emit(target, type, {persisted: false}); assert.equal(h.requests.length, 2, type + ": catch up");
            await h.emit("window", "online"); await h.emit("window", "pageshow", {persisted: false});
            await h.emit("document", "visibilitychange"); assert.equal(h.requests.length, 2, "Event burst must deduplicate pending load");
            pending.resolve(fixture({status, elapsed: 69})); await settle();
            await h.emit("window", "online"); await h.emit("document", "visibilitychange");
            assert.equal(h.requests.length, 2, "A successful catch-up makes subsequent resume events fresh");
          }
        }
        ''')

    def test_hidden_resume_events_do_not_fetch(self):
        self.run_js(r'''
        const h = await boot(); h.jump(90000); h.doc.hidden = true;
        await h.emit("document", "visibilitychange"); await h.emit("window", "online");
        await h.emit("window", "pageshow", {persisted: false});
        assert.equal(h.requests.length, 1);
        ''')

    def test_one_second_local_clock_advances_only_after_a_sixty_second_minute(self):
        self.run_js(r'''
        const h = await boot(); const writes = h.writes(); const source = JSON.stringify(h.read("data"));
        // Fail both 30-second polls so only the one-second local clock can advance the header.
        h.queue(new Error("offline at 30s"), new Error("offline at 60s"));
        await h.tick(1000); assert.equal(h.minute(), 68); assert.equal(h.requests.length, 1);
        await h.tick(58999); assert.equal(h.minute(), 68); assert.equal(h.requests.length, 2);
        await h.tick(1); assert.equal(h.requests.length, 3);
        assert.equal(h.minute(), 69); assert.equal(h.writes(), writes, "Clock ticks must only patch the status node");
        assert.equal(JSON.stringify(h.read("data")), source, "Clock estimation must not change authoritative data");
        ''')

    def test_local_clock_never_extrapolates_more_than_two_minutes(self):
        self.run_js(r'''
        const h = await boot(); h.jump(10 * 60000); h.call("updateMatchClock");
        assert.equal(h.minute(), 70);
        h.jump(60 * 60000); h.call("updateMatchClock"); assert.equal(h.minute(), 70);
        assert.equal(h.read("data").elapsed, 68);
        ''')

    def test_clock_clamps_at_first_second_and_extra_time_phase_boundaries(self):
        self.run_js(r'''
        for (const [status, elapsed, maximum] of [["1H", 44, 45], ["2H", 89, 90], ["ET", 104, 105], ["ET", 119, 120]]) {
          const h = await boot(fixture({status, elapsed})); h.jump(180000); h.call("updateMatchClock");
          assert.equal(h.minute(), maximum, status + " at " + elapsed + " must not invent a new phase");
          assert.equal(h.read("data").elapsed, elapsed);
        }
        ''')

    def test_halftime_shootout_and_final_clock_labels_do_not_advance(self):
        self.run_js(r'''
        for (const status of ["HT", "P", "FT", "AET", "PEN", "NS"]) {
          const h = await boot(fixture({status, elapsed: 90})); const text = h.status().textContent;
          h.jump(3600000); h.call("updateMatchClock");
          assert.equal(h.status().textContent, text, status + " clock is paused");
          assert.equal(h.read("data").elapsed, 90);
        }
        ''')

    def test_identical_source_minute_on_refetch_does_not_reset_clock_anchor(self):
        self.run_js(r'''
        const h = await boot(); h.jump(40000); await h.load(fixture());
        h.jump(20000); h.call("updateMatchClock");
        assert.equal(h.minute(), 69, "Repeated elapsed/status/extra must not keep pushing the anchor forward");
        h.jump(60000); h.call("updateMatchClock"); assert.equal(h.minute(), 70);
        ''')

    def test_changed_source_minute_resets_anchor_to_authoritative_response(self):
        self.run_js(r'''
        const h = await boot(); h.jump(90000); h.call("updateMatchClock"); assert.equal(h.minute(), 69);
        await h.load(fixture({elapsed: 71})); assert.equal(h.minute(), 71);
        h.jump(59000); h.call("updateMatchClock"); assert.equal(h.minute(), 71);
        h.jump(1000); h.call("updateMatchClock"); assert.equal(h.minute(), 72);
        ''')

    def test_status_change_resets_anchor_even_when_elapsed_is_unchanged(self):
        self.run_js(r'''
        const h = await boot(fixture({status: "HT", elapsed: 45})); h.jump(120000);
        await h.load(fixture({status: "2H", elapsed: 45})); assert.equal(h.minute(), 45);
        h.jump(59000); h.call("updateMatchClock"); assert.equal(h.minute(), 45);
        h.jump(1000); h.call("updateMatchClock"); assert.equal(h.minute(), 46);
        ''')

    def test_generated_only_refetch_does_not_render_or_reset_clock_anchor(self):
        self.run_js(r'''
        const h = await boot(fixture({generated: "first"})); const writes = h.writes();
        h.jump(40000); await h.load(fixture({generated: "second"}));
        assert.equal(h.writes(), writes, "A generated timestamp alone must not rebuild the page");
        h.jump(20000); h.call("updateMatchClock"); assert.equal(h.minute(), 69);
        ''')

    def test_clock_estimation_preserves_goal_event_minutes_and_source_extra(self):
        self.run_js(r'''
        const original = fixture({status: "1H", elapsed: 45, extra: 2, events: [goal({m: 45, x: 1})]});
        const h = await boot(original); const snapshot = JSON.stringify(h.read("data"));
        const eventText = h.root.querySelector(".mc-event-minute").textContent;
        h.jump(180000); h.call("updateMatchClock"); h.call("render"); h.call("updateMatchClock");
        assert.equal(JSON.stringify(h.read("data")), snapshot);
        assert.equal(h.root.querySelector(".mc-event-minute").textContent, eventText);
        assert.equal(h.read("data").extra, 2); assert.equal(h.read("data").events[0].m, 45);
        assert.equal(h.read("data").events[0].x, 1);
        ''')

    def test_a_new_goal_gets_its_own_deadline_without_reusing_old_expiry(self):
        self.run_js(r'''
        const h = await boot(); h.jump(5000);
        await h.load(fixture({goals: {home: 1, away: 0}}));
        const first = h.read("centerGoalTracker").expires(9001);
        h.jump(10000); await h.load(fixture({goals: {home: 1, away: 1}}));
        const second = h.read("centerGoalTracker").expires(9001);
        assert.equal(second - first, 10000); assert.equal(h.visible(), true);
        await h.tick(10100); assert.equal(h.visible(), true, "The previous goal's timeout must not hide a newer goal");
        await h.tick(10000); assert.equal(h.visible(), false);
        ''')

    def test_response_after_long_observation_gap_is_a_new_baseline(self):
        self.run_js(r'''
        const h = await boot(); h.jump(120001);
        await h.load(fixture({goals: {home: 3, away: 0}}));
        assert.equal(h.visible(), false, "A long unseen score jump must not replay old goals");
        h.jump(1000); await h.load(fixture({goals: {home: 4, away: 0}})); assert.equal(h.visible(), true);
        ''')

    def test_failed_live_resume_events_are_throttled_for_thirty_seconds(self):
        self.run_js(r'''
        const h = await boot(); h.jump(30000); h.queue(new Error("offline"));
        await h.emit("window", "online"); assert.equal(h.requests.length, 2);
        for (let i = 0; i < 3; i++) {
          await h.emit("window", "online"); await h.emit("document", "visibilitychange");
          await h.emit("window", "pageshow", {persisted: false});
        }
        assert.equal(h.requests.length, 2, "Repeated events must not burst-fetch after rejection either");
        h.jump(29999); await h.emit("window", "online"); assert.equal(h.requests.length, 2);
        h.jump(1); h.queue(fixture({elapsed: 69})); await h.emit("window", "online");
        assert.equal(h.requests.length, 3); assert.equal(h.minute(), 69);
        ''')

    def test_repeated_initial_failures_continue_retrying_without_timer_multiplication(self):
        self.run_js(r'''
        const h = await boot(new Error("offline")); h.queue(new Error("still offline"));
        await h.tick(60000); assert.equal(h.requests.length, 2);
        h.queue(fixture()); await h.tick(60000); assert.equal(h.requests.length, 3);
        assert(h.status()); h.queue(fixture({elapsed: 69}));
        await h.tick(29999); assert.equal(h.requests.length, 3);
        await h.tick(1); assert.equal(h.requests.length, 4, "A recovered live match switches from 60-second retry to 30-second polling");
        ''')

    def test_changed_extra_time_resets_anchor_without_altering_source_extra(self):
        self.run_js(r'''
        const h = await boot(fixture({status: "1H", elapsed: 45, extra: 1}));
        h.jump(90000); h.call("updateMatchClock"); assert.equal(h.minute(), 47);
        await h.load(fixture({status: "1H", elapsed: 45, extra: 2})); assert.equal(h.minute(), 47);
        h.jump(59000); h.call("updateMatchClock"); assert.equal(h.minute(), 47);
        h.jump(1000); h.call("updateMatchClock"); assert.equal(h.minute(), 48);
        h.jump(600000); h.call("updateMatchClock"); assert.equal(h.minute(), 49, "Extra-time estimation is also capped at two minutes");
        assert.equal(h.read("data").elapsed, 45); assert.equal(h.read("data").extra, 2);
        ''')

    def test_clock_anchor_changes_only_for_source_status_elapsed_or_extra(self):
        self.run_js(r'''
        const h = await boot(); const anchor = h.read("clockAnchor");
        h.jump(10000); await h.load(fixture({goals: {home: 1, away: 0}, events: [goal()]}));
        assert.equal(h.read("clockAnchor"), anchor, "Goals and timeline metadata are not a clock source change");
        h.jump(1000); await h.load(fixture({elapsed: 69}));
        assert.notEqual(h.read("clockAnchor"), anchor); assert.equal(h.minute(), 69);
        ''')

    def test_clock_estimate_is_indicated_and_authoritative_refresh_clears_indicator(self):
        self.run_js(r'''
        const h = await boot(); assert.equal(h.status().getAttribute("data-clock-estimated"), "false");
        h.jump(60000); h.call("updateMatchClock");
        assert.equal(h.status().getAttribute("data-clock-estimated"), "true");
        assert(h.status().title, "An interpolated minute must be identified as estimated");
        await h.load(fixture({elapsed: 69}));
        assert.equal(h.status().getAttribute("data-clock-estimated"), "false"); assert.equal(h.status().title, "");
        ''')

    def test_hidden_clock_does_not_patch_dom_until_the_page_resumes(self):
        self.run_js(r'''
        const h = await boot(); const text = h.status().textContent;
        h.doc.hidden = true; await h.emit("document", "visibilitychange");
        await h.tick(60000); assert.equal(h.status().textContent, text);
        assert.equal(h.requests.length, 1); h.doc.hidden = false;
        h.queue(fixture({elapsed: 69})); await h.emit("document", "visibilitychange");
        assert.equal(h.minute(), 69); assert.equal(h.requests.length, 2);
        ''')

    def test_missing_scorer_waits_for_confirmation_then_updates_automatically(self):
        self.run_js(r'''
        const h = await boot(fixture({goals: {home: 1, away: 0}, events: [goal({p: null, m: 79})]}));
        const pending = h.root.querySelector(".mc-team-event .mc-event-player");
        assert.equal(pending.textContent, "بانتظار تأكيد اسم المسجل");
        assert(!h.root.textContent.includes("لاعب غير محدد"));
        assert.equal(h.visible(), false, "An unnamed old goal is not a fresh goal");
        h.jump(60000); await h.load(fixture({goals: {home: 1, away: 0}, events: [goal({p: "Confirmed Scorer", m: 79})]}));
        assert.equal(h.root.querySelector(".mc-team-event .mc-event-player").textContent, "Confirmed Scorer");
        assert.equal(h.visible(), false, "A confirmed name must not replay the goal alert");
        assert.equal(h.read("data").events[0].m, 79);
        ''')

    def test_two_late_goal_details_stay_pending_until_both_arrive(self):
        self.run_js(r'''
        const h = await boot(); h.jump(5000);
        await h.load(fixture({goals: {home: 1, away: 0}}));
        h.jump(5000); await h.load(fixture({goals: {home: 1, away: 1}}));
        assert.equal(h.read("pendingGoal").expected, 2);
        h.jump(5000); await h.load(fixture({goals: {home: 1, away: 1}, events: [goal()]}));
        assert(h.read("pendingGoal"), "One completed event must not clear two late details");
        h.jump(5000); await h.load(fixture({goals: {home: 1, away: 1}, events: [goal(), goal({team: 202, p: "Away Scorer"})]}));
        assert.equal(h.read("pendingGoal"), null);
        ''')


if __name__ == "__main__":
    unittest.main()
