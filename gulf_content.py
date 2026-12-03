#!/usr/bin/env python3
"""Additive Blogger content engine. No LLM, social publishing, or scheduler changes.

CLI: python gulf_content.py {run,bootstrap,dry} [--apply|--dry]. Default is dry.
Manifest: content/gulf_plan.json version=1; pages support kind=page|post.
Optional settings: asia_schedule_key, asia_standings_key. Channel file schema:
{"fixtures":{"123":{"verified":true,"channels":["..."],"source_url":"https://...",
"verified_at":"2026-12-01T12:00:00+03:00"}}}. Never infer channels by league.
Only marked, state-known resources are updated. Lost-state markers are NOT adopted.
The legacy Blogger adapter has no If-Match: two fresh GETs/hash checks narrow, but
cannot eliminate, the final GET/PATCH race. Use a single workflow concurrency group.
"""
import argparse
import ast
import copy
import hashlib
import html
import importlib
import json
import os
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
TZ = ZoneInfo("Asia/Riyadh")
SITE = "https://www.fottballcia.com"
API_SOURCE = "https://www.api-football.com/"
FINISHED = {"FT", "AET", "PEN"}
PROTECTED = {"saudi-league-table", "matches-today", "premier-league-table",
             "champions-league-table"}
BIG_SLUGS = {"al-hilal", "al-nassr", "al-ittihad", "al-ahli"}
E = html.escape


def load(path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return copy.deepcopy(default)


def dump(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def signature(obj):
    fields = {k: obj.get(k) for k in ("id", "url", "title", "content", "labels", "status", "published")}
    # Page insert returns LIVE but pages.get omits status. An explicit DRAFT
    # stays distinct; publication is separately proven using the live listing.
    if "status" not in obj:
        fields["status"] = "LIVE"
    # Blogger insert truncates published to seconds, while a subsequent GET
    # returns milliseconds. Compare the same instant at supported precision,
    # not transport formatting. Other mutable content remains byte-sensitive.
    if fields["published"]:
        try:
            fields["published"] = moment(fields["published"]).replace(microsecond=0).isoformat()
        except (AttributeError, TypeError, ValueError):
            pass
    return digest(fields)


def moment(value):
    d = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if d.tzinfo is None:
        raise ValueError("Fixture/source date must include timezone")
    return d.astimezone(TZ)


def https(value):
    p = urlparse(str(value))
    return p.scheme == "https" and bool(p.netloc)


def teams_from_file(root):
    """Read the existing literal registry without importing its publishing modules."""
    tree = ast.parse((root / "team_pages.py").read_text(encoding="utf-8"))
    registry = next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                    and any(isinstance(t, ast.Name) and t.id == "TEAMS" for t in n.targets))
    teams = {int(k): v for k, v in registry.items() if v[0] in BIG_SLUGS}
    if len(teams) != 4 or {v[2] for v in teams.values()} != {307}:
        raise ValueError("Four curated Saudi provider identities are required")
    return teams


def prepare(title, body, description=None):
    # Lazy import permits isolated mock-only tests and avoids importing news writers.
    try:
        from content_seo import prepare_content
    except ModuleNotFoundError as exc:
        if exc.name != "content_seo":
            raise
        title = re.sub(r"\s+", " ", title).strip()[:60]
        desc = re.sub(r"<[^>]+>", " ", description or body)
        return title, body, re.sub(r"\s+", " ", html.unescape(desc)).strip()[:155]
    return prepare_content(title, body, description=description)


class Engine:
    def __init__(self, blogger=None, football=None, *, root=ROOT, now=None, apply=False,
                 output="/tmp/gulf-output.json", backup="/tmp/gulf-before", sleep=time.sleep):
        self.root, self.now = Path(root), (now or datetime.now(TZ)).astimezone(TZ)
        self.apply = apply and os.environ.get("DRY_RUN", "").lower() not in {"1", "true", "yes"}
        if blogger is None or football is None:
            sb = importlib.import_module("sports_bot")
            blogger, football = blogger or sb.blogger, football or sb.football
        self.blogger, self.football, self.sleep = blogger, football, sleep
        self.state_path = self.root / "data/gulf_content_state.json"
        self.state = load(self.state_path, {"version": 1, "entries": {}, "fixtures": {}, "cache": {}})
        for key in ("entries", "fixtures", "cache"):
            self.state.setdefault(key, {})
        self.output, self.backup = Path(output), Path(backup)
        self.actions, self.listed = [], {}
        self.teams = teams_from_file(self.root)
        self.names = load(self.root / "names_ar.json", {}).get("teams", {})
        self.names.update(load(self.root / "data/names_cache.json", {}))

    def note(self, action, key, **extra):
        self.actions.append(dict(action=action, key=key, **extra))

    def call(self, fn, path, method="GET", data=None, **params):
        for attempt in range(4):
            try:
                return fn(path, method, data, **params) if fn == self.blogger else fn(path, **params)
            except Exception as exc:
                code = getattr(exc, "code", None)
                if code != 429 and not re.search(r"\b429\b", str(exc)):
                    raise
                if attempt == 3:
                    raise
                headers = getattr(exc, "headers", {}) or {}
                delay = str(headers.get("Retry-After", ""))
                self.sleep(min(60, int(delay) if delay.isdigit() else 2 ** attempt))

    def blog(self, path, method="GET", data=None, **params):
        if method != "GET" and not self.apply:
            raise RuntimeError("Dry-run write blocked")
        return self.call(self.blogger, path, method, data, **params)

    def feed(self, path, **params):
        return self.call(self.football, path, **params)

    def listing(self, kind, refresh=False):
        if kind in self.listed and not refresh:
            return self.listed[kind]
        items, token, seen = [], None, set()
        while True:
            params = dict(maxResults=100, fetchBodies="true", status="live")
            if token:
                params["pageToken"] = token
            page = self.blog(f"/{kind}s", **params)
            items.extend(page.get("items") or [])
            token = page.get("nextPageToken")
            if not token:
                break
            if token in seen:
                raise RuntimeError("Repeated Blogger pagination token")
            seen.add(token)
        self.listed[kind] = items
        return items

    @staticmethod
    def marked(obj, key):
        return bool(re.search(r'data-gulf-key=[\"\']' + re.escape(key) + r'[\"\']', obj.get("content", "")))

    def identity(self, obj, kind, rid, url):
        p = urlparse(url)
        if str(obj.get("id")) != str(rid) or obj.get("url") != url:
            raise ValueError("Blogger identity/URL changed")
        if p.scheme != "https" or p.netloc != urlparse(SITE).netloc:
            raise ValueError("Unexpected Blogger canonical host")
        if kind == "page" and p.path.rsplit("/", 1)[-1].removesuffix(".html") in PROTECTED:
            raise ValueError("Page is owned by an existing pipeline")

    def sources(self, entry):
        out = ["<h2>المصادر والتحقق</h2><ul>"]
        for src in entry["sources"]:
            checked = src.get("verified_at") or entry.get("verified_at")
            stamp = f" — تحقق المصدر: {E(str(checked))}" if checked else " — تاريخ التحقق غير مرفق"
            out.append(f'<li><a href="{E(src["url"], quote=True)}" rel="nofollow noopener">'
                       f'{E(src.get("title") or src["url"])}</a>{stamp}</li>')
        return "".join(out) + "</ul>"

    def sync(self, entry, *, fixture=None, dynamic=False, revision=None, round_summary=None):
        key, kind = str(entry["key"]), entry.get("kind", "page")
        topic = entry.get("topic_id", key if key.isdigit() else None)
        if str(topic) in {"7", "8", "16", "20"}:
            paths = {"7": ["saudi-league-table"], "8": ["saudi-league-table.html#top-scorers"],
                     "16": ["matches-today"], "20": ["premier-league-table", "champions-league-table"]}[str(topic)]
            self.note("reused", key, urls=[SITE + "/p/" + p + ("" if ".html" in p else ".html") for p in paths]); return
        if str(topic) in {"17", "18", "19"}:
            self.note("existing-news-writer", key); return
        slug, old = entry["slug"], self.state["entries"].get(str(entry["key"]))
        if kind == "page" and slug in PROTECTED:
            self.note("protected", key); return
        items = self.listing(kind)
        marked = [p for p in items if self.marked(p, key)]
        candidates = [p for p in items if urlparse(p.get("url", "")).path == f"/p/{slug}.html"] if kind == "page" else marked
        if len(marked) > 1 or len(candidates) > 1:
            self.note("ambiguous", key); return
        if not old and (marked or candidates):
            self.note("existing-unowned-or-lost-state", key); return
        if old and (old.get("kind") != kind or old.get("slug") != slug):
            self.note("identity-config-changed", key); return
        if old and revision and old.get("revision") == revision and not dynamic:
            self.note("manifest-unchanged", key); return
        if old and old.get("dynamic") and revision and not dynamic:
            self.note("retain-verified-runtime-data", key); return
        title, body, description = prepare(entry["title"], entry["html"], entry.get("description"))
        if https(entry.get("image_url")) and entry.get("image_alt") and (entry.get("image_verified") is True or https(entry.get("image_source_url"))):
            body = f'<figure><img src="{E(entry["image_url"], quote=True)}" alt="{E(entry["image_alt"], quote=True)}" loading="lazy"><figcaption>{E(entry.get("image_credit", ""))}</figcaption></figure>' + body
        elif kind == "post":
            self.note("image-policy-blocker", key, reason="No verified relevant image supplied; no generated/site banner substituted")
            return
        title = title[:60]
        marker = f'data-gulf-key="{E(key, quote=True)}"'
        if fixture is not None:
            marker += f' data-gulf-fixture="{int(fixture)}"'
        if "/p/matches-today.html" not in body:
            body += f'<h2>تابع المباريات والنتائج</h2><p><a href="{SITE}/p/matches-today.html">مباريات اليوم</a> · <a href="{SITE}/p/saudi-league-table.html#top-scorers">ترتيب الدوري السعودي والهدافون</a></p>'
        content = f'<section dir="rtl" {marker}>{body}{self.sources(entry)}</section>'
        payload = dict(title=title, content=content)
        if kind == "post":
            payload["labels"] = ["gulf:topic:" + key] + ([f"gulf:fixture:{fixture}", "موعد المباراة"] if fixture else [])
        planned = dict(kind=kind, slug=slug, payload=payload, description=description[:155])
        if old:
            path = f'/{kind}s/{old["id"]}'
            fresh = self.blog(path)
            self.identity(fresh, kind, old["id"], old["url"])
            if not self.marked(fresh, key) or signature(fresh) != old["hash"]:
                dump(self.backup / f'read-{kind}-{old["id"]}.json', fresh)
                self.note("concurrent-or-user-edit", key); return
            if all(fresh.get(k) == v for k, v in payload.items()):
                self.note("unchanged", key); return
            second = self.blog(path)
            self.identity(second, kind, old["id"], old["url"])
            if signature(second) != signature(fresh):
                self.note("concurrent-edit", key); return
            self.note("update", key, **planned)
            dump(self.backup / f'{kind}-{old["id"]}-{digest(fresh)[:12]}.json', fresh)
            if not self.apply:
                return
            result = self.blog(path, "PATCH", payload)
            self.identity(result, kind, old["id"], old["url"])
        else:
            # Refresh immediately before create, including all pagination, to close stale-list gaps.
            current = self.listing(kind, refresh=True)
            if fixture is not None and self.covered(fixture, current):
                self.note("fixture-create-race-skip", key, fixture=fixture); return
            if round_summary is not None and self.round_covered(*round_summary, current):
                self.note("create-race-skip", key); return
            if any(self.marked(p, key) or (kind == "page" and urlparse(p.get("url", "")).path == f"/p/{slug}.html") for p in current):
                self.note("create-race-skip", key); return
            self.note("create", key, **planned)
            if not self.apply:
                return
            initial = dict(payload, title=slug.replace("-", " ")) if kind == "page" else payload
            result = self.blog(f"/{kind}s", "POST", initial)
            rid, url = str(result["id"]), result["url"]
            self.identity(result, kind, rid, url)
            if kind == "page" and urlparse(url).path != f"/p/{slug}.html":
                raise ValueError("Blogger did not preserve requested English page slug")
            # Save immediately: a crash before Arabic PATCH must not create another page.
            self.state["entries"][key] = dict(kind=kind, slug=slug, id=rid, url=url, hash=signature(result))
            dump(self.state_path, self.state)
            fresh, second = self.blog(f"/{kind}s/{rid}"), self.blog(f"/{kind}s/{rid}")
            self.identity(fresh, kind, rid, url)
            self.identity(second, kind, rid, url)
            if signature(fresh) != signature(result) or signature(second) != signature(fresh):
                raise ValueError("New resource concurrently changed before title patch")
            if kind == "page":
                dump(self.backup / f'page-{rid}-{digest(fresh)[:12]}.json', fresh)
                result = self.blog(f"/{kind}s/{rid}", "PATCH", payload)
                self.identity(result, kind, rid, url)
        readback = self.blog(f'/{kind}s/{result["id"]}')
        self.identity(readback, kind, result["id"], result["url"])
        if not self.marked(readback, key) or any(readback.get(k) != v for k, v in payload.items()):
            raise ValueError("Blogger readback does not match submitted content")
        if readback.get("status", "LIVE") != "LIVE":
            raise ValueError("Readback is not a live publication")
        if "status" not in readback:
            live = self.listing(kind, refresh=True)
            if not any(str(p.get("id")) == str(readback["id"]) and p.get("url") == readback["url"]
                       and p.get("status", "LIVE") == "LIVE" for p in live):
                raise ValueError("Readback is absent from Blogger's live publications")
        self.state["entries"][key] = dict(kind=kind, slug=slug, id=str(readback["id"]), url=readback["url"],
            hash=signature(readback), revision=revision, dynamic=dynamic, fixture=fixture, status="published")
        if fixture is not None:
            self.state["fixtures"][str(fixture)] = key
        dump(self.state_path, self.state)
        self.listed.pop(kind, None)

    def cached(self, key, seconds, fetch):
        old = self.state["cache"].get(key)
        if old and 0 <= (self.now - moment(old["at"])).total_seconds() < seconds:
            return old["data"]
        data = fetch()
        self.state["cache"][key] = dict(at=self.now.isoformat(), data=data)
        return data

    def manifest(self):
        plan = load(self.root / "content/gulf_plan.json", {"version": 1, "pages": [], "settings": {}})
        if plan.get("settings", {}).get("asian_cup_auto_resume") is True:
            try:
                watcher = importlib.import_module("asian_cup_watch")
            except Exception as exc:
                self.note("asian-review-pending", "asian-cup", reason=f"Review helper unavailable: {type(exc).__name__}: {exc}")
            else:
                try:
                    reviewed = self.cached("asian-official-review:" + digest(plan)[:16], 86400, lambda: watcher.review(copy.deepcopy(plan), self.feed))
                    if not isinstance(reviewed, dict) or reviewed.get("version") != 1 or not isinstance(reviewed.get("pages"), list):
                        raise ValueError("Official review returned an invalid manifest")
                    plan = reviewed
                except Exception as exc:
                    self.note("asian-review-pending", "asian-cup", reason=f"{type(exc).__name__}: {exc}")
        if plan.get("version") != 1:
            raise ValueError("Unsupported manifest version")
        keys, slugs, valid = set(), set(), []
        for entry in plan.get("pages", []):
            if entry.get("publication_ready") is not True:
                continue
            if plan.get("settings", {}).get("asian_cup_enabled") is False and ("asia" in entry.get("slug", "") or "آسيا" in entry.get("title", "")):
                self.note("asian-cup-deferred", str(entry.get("key"))); continue
            key, slug, kind = str(entry.get("key", "")), entry.get("slug", ""), entry.get("kind", "page")
            if not re.fullmatch(r"[A-Za-z0-9_.:-]+", key) or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", slug) or kind not in {"page", "post"}:
                raise ValueError("Invalid manifest identity")
            if key in keys or (kind, slug) in slugs:
                raise ValueError("Duplicate manifest identity")
            keys.add(key); slugs.add((kind, slug))
            if not entry.get("title") or not entry.get("html", "").strip() or not entry.get("sources") or not all(https(s.get("url")) for s in entry["sources"]):
                self.note("unverified-manifest", key); continue
            if ("asia" in slug or "آسيا" in entry["title"]) and any(s in slug for s in ("standings", "table")) and not re.search(r"<td[^>]*>\s*\d+\s*</td>", entry["html"]):
                self.note("standings-no-real-rows", key); continue
            valid.append(entry)
        return plan, valid

    def asia(self, plan, entries):
        settings = plan.get("settings", {})
        if settings.get("asian_cup_enabled") is False:
            return
        for role, endpoint in (("schedule", "fixtures"), ("standings", "standings")):
            reviewed = settings.get("asian_cup_review", {})
            if role == "schedule" and reviewed.get("status") == "verified":
                # The official-source watcher already supplied a fully checked
                # schedule. Never replace it with a partial API-only rendering.
                continue
            key = str(settings.get(f"asia_{role}_key", ""))
            candidate = next((e for e in plan.get("pages", []) if str(e.get("key")) == key), None)
            if not candidate:
                candidate = next((e for e in plan.get("pages", []) if ("asia" in e.get("slug", "") or "آسيا" in e.get("title", "")) and
                                  any(s in e.get("slug", "") for s in (("schedule", "fixtures") if role == "schedule" else ("standings", "table")))), None)
            automatic_standings = role == "standings" and reviewed.get("status") == "verified" and not candidate
            if automatic_standings:
                candidate = dict(key="asian-cup-standings", slug="asian-cup-2027-standings", kind="page", topic_id=6,
                                 title="ترتيب مجموعات كأس آسيا 2027", publication_ready=True,
                                 description="ترتيب مجموعات كأس آسيا 2027 والنقاط والمباريات الملعوبة، وفق بيانات البطولة المتاحة بعد التحقق من الجدول المعدل.")
            if not candidate or candidate.get("kind", "page") != "page" or candidate.get("publication_ready") is not True:
                continue
            if not re.fullmatch(r"[A-Za-z0-9_.:-]+", str(candidate.get("key", ""))) or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", candidate.get("slug", "")) or not candidate.get("title"):
                raise ValueError("Invalid Asia runtime manifest identity")
            window = settings.get("asian_cup_window", {})
            if not window.get("start") or not window.get("end") or not window.get("status"):
                self.note("asia-official-window-unverified", str(candidate["key"])); continue
            data = self.cached("asia-" + role, 86400, lambda: self.feed(endpoint, league=7, season=2027, timezone="Asia/Riyadh") if role == "schedule" else self.feed(endpoint, league=7, season=2027))
            if automatic_standings:
                actual_rows = [r for block in data for group in block.get("league", {}).get("standings", []) for r in group]
                ids = {r.get("team", {}).get("id") for r in actual_rows}
                groups = {r.get("group") for r in actual_rows}
                if len(actual_rows) != 24 or len(ids) != 24 or None in ids or len(groups) != 6 or None in groups:
                    self.note("asia-standings-awaiting-complete-groups", str(candidate["key"])); continue
            body = self.asia_html(role, data, window)
            if not body:
                self.note("asia-data-unavailable", str(candidate["key"])); continue
            entry = copy.deepcopy(candidate)
            # Runtime validation never unlocks a deliberately blocked manifest entry.
            sources = list(candidate.get("sources", []))
            sources.append(dict(url=API_SOURCE, title="API-Football — بيانات كأس آسيا 2027"))
            official_url = settings.get("asian_cup_window", {}).get("source_url")
            if https(official_url) and all(s.get("url") != official_url for s in sources):
                sources.append(dict(url=official_url, title="الاتحاد الآسيوي — الجدول المعدل الموثق"))
            entry.update(publication_ready=True, html=body, sources=sources)
            stampkey = "asia-verified-" + role
            prior = self.state["cache"].get(stampkey, {})
            checked = prior.get("at") if prior.get("hash") == digest(data) else self.now.isoformat()
            self.state["cache"][stampkey] = dict(hash=digest(data), at=checked)
            entry["verified_at"] = checked
            previous = next((e for e in entries if str(e["key"]) == str(entry["key"])), None)
            if previous:
                entries.remove(previous)
            entry["_dynamic"] = True
            entries.append(entry)

    def asia_html(self, role, data, window=None):
        if not window or not window.get("start") or not window.get("end") or not window.get("status"):
            return None
        start, end = window["start"], window["end"]
        try:
            first, last = datetime.fromisoformat(start).date(), datetime.fromisoformat(end).date()
            if first.year != 2027 or last < first or (last - first).days > 45:
                return None
        except (TypeError, ValueError):
            return None
        notice = "<p>المواعيد وفق إعلان الاتحاد الآسيوي؛ موافقة FIFA لم تُؤكد بعد.</p>" if window["status"] == "afc_announced_fifa_approval_not_confirmed" else ""
        rows = []
        if role == "schedule":
            ids, teamids, dates = set(), set(), set()
            for f in data:
                try:
                    d, lg, fx = moment(f["fixture"]["date"]), f["league"], f["fixture"]
                    if lg["id"] != 7 or lg["season"] != 2027 or not (start <= d.date().isoformat() <= end) or fx["id"] in ids:
                        return None
                    ids.add(fx["id"])
                    h, a = (self.name(f["teams"][s]) for s in ("home", "away"))
                    if not h or not a or not all(f["teams"][s].get("id") for s in ("home", "away")) or any(re.search(r"\b(?:TBD|TBA|Unknown|Winner|Runner-up)\b", t.get("name", ""), re.I) for t in f["teams"].values()):
                        return None
                    teamids.update(t["id"] for t in f["teams"].values()); dates.add(d.date().isoformat())
                    rows.append(f"<tr><td>{d:%Y-%m-%d %H:%M}</td><td>{h} — {a}</td><td>{E(str(lg.get('round') or ''))}</td></tr>")
                except (KeyError, TypeError, ValueError):
                    return None
            complete = len(ids) == 51 and len(teamids) == 24 and min(dates) == start and max(dates) == end
            label = "الجدول الكامل (51 مباراة)" if complete else f"المواعيد المتاحة من المزوّد ({len(ids)} مباراة)؛ ليست تأكيدًا لاكتمال الجدول"
            return notice + f"<h2>{label}</h2><p>الأوقات بتوقيت السعودية (UTC+3).</p><table><thead><tr><th>الموعد</th><th>المباراة</th><th>الدور</th></tr></thead><tbody>{''.join(rows)}</tbody></table>" if rows else None
        for block in data:
            lg = block.get("league", {})
            if lg.get("id") != 7 or lg.get("season") != 2027:
                return None
            for group in lg.get("standings", []):
                for row in group:
                    try:
                        rank, points, played = row["rank"], row["points"], row["all"]["played"]
                        if any(type(v) is not int or v < 0 for v in (rank, points, played)) or not row.get("group") or not row.get("team", {}).get("id") or not row["team"].get("name"):
                            return None
                        if self.now.date() < first and (played or points):
                            return None
                        rows.append(f"<tr><td>{E(row['group'])}</td><td>{rank}</td><td>{self.name(row['team'])}</td><td>{played}</td><td>{points}</td></tr>")
                    except (KeyError, TypeError):
                        return None
        return notice + "<h2>ترتيب المجموعات وفق البيانات المتاحة</h2><table><thead><tr><th>المجموعة</th><th>المركز</th><th>المنتخب</th><th>لعب</th><th>النقاط</th></tr></thead><tbody>" + "".join(rows) + "</tbody></table>" if rows else None

    def name(self, team):
        item = self.teams.get(team.get("id"))
        return E(item[1] if item else self.names.get(team.get("name"), team.get("name") or ""))

    def eligible(self, f, tid):
        try:
            delta = moment(f["fixture"]["date"]) - self.now
            pair = f["teams"]
            own = next(t for t in pair.values() if t["id"] == tid)
            if own["name"] != self.teams[tid][3]:
                return False
            return f["fixture"]["status"]["short"] == "NS" and timedelta(0) < delta <= timedelta(days=14) and all(t.get("id") and t.get("name") for t in pair.values())
        except (KeyError, TypeError, ValueError, StopIteration):
            return False

    def covered(self, fid, posts):
        if str(fid) in self.state["fixtures"]:
            return True
        preview = load(self.root / "data/previews_state.json", {}).get("posts", [])
        pages = load(self.root / "data/match_pages_state.json", {}).get("pages", {})
        if any(str(p.get("fid")) == str(fid) and not p.get("dry") and p.get("post_id") for p in preview) or str(fid) in pages:
            return True
        for p in posts:
            text = p.get("content", "")
            if f"gulf:fixture:{fid}" in p.get("labels", []):
                return True
            ids = re.findall(r'(?:data-gulf-fixture=[\"\']|data-id=[\"\']|[?&]id=|fixture\s*[=:]\s*)(\d+)', text)
            if str(fid) in ids:
                return True
        return False

    def channels(self, fid):
        row = load(self.root / "content/gulf_channels.json", {}).get("fixtures", {}).get(str(fid), {})
        try:
            age = self.now - moment(row["verified_at"])
            if row.get("verified") is True and https(row.get("source_url")) and timedelta(0) <= age <= timedelta(days=14) and isinstance(row.get("channels"), list) and all(isinstance(x, str) and x.strip() for x in row["channels"]) and row["channels"]:
                return f'{E("، ".join(row["channels"]))} — <a href="{E(row["source_url"], quote=True)}">مصدر الإعلان</a> (تحقق: {E(row["verified_at"])})'
        except (KeyError, TypeError, ValueError):
            pass
        return "غير معلنة لهذه المباراة حتى آخر تحقق"

    def previews(self):
        posts, used = self.listing("post"), set()
        guides = load(self.root / "data/team_pages.json", {})
        for tid in sorted(self.teams):
            guide = guides.get(str(tid), {})
            if guide.get("id") and https(guide.get("url")):
                self.note("reused", f"next:{tid}", url=guide["url"], owner="team_pages.py")
            fetch = lambda: self.feed("fixtures", team=tid, next=1, timezone="Asia/Riyadh")
            response = self.cached(f"guide-next-{tid}", 3600, fetch) if guide.get("id") else fetch()
            if len(response) != 1 or not self.eligible(response[0], tid):
                continue
            fid = response[0]["fixture"]["id"]
            if fid in used:
                continue
            pair = {t["id"] for t in response[0]["teams"].values()}
            if guide.get("id") and https(guide.get("url")) and not (pair <= set(self.teams) and moment(response[0]["fixture"]["date"]) - self.now <= timedelta(hours=48)):
                used.add(fid); continue
            fresh = self.feed("fixtures", id=fid, timezone="Asia/Riyadh")
            if len(fresh) != 1 or fresh[0].get("fixture", {}).get("id") != fid or not self.eligible(fresh[0], tid):
                continue
            f = fresh[0]
            if {t["id"] for t in f["teams"].values()} != {t["id"] for t in response[0]["teams"].values()}:
                continue
            pair = {t["id"] for t in f["teams"].values()}
            derby = pair <= set(self.teams) and moment(f["fixture"]["date"]) - self.now <= timedelta(hours=48)
            # Existing guides belong to team_pages.py: never become its second writer.
            # A genuinely uncovered imminent major clash may have ONE event article.
            if guide.get("id") and https(guide.get("url")) and not derby:
                used.add(fid); continue
            key = self.state["fixtures"].get(str(fid)) or (f"derby:{fid}" if guide.get("id") else f"next:{tid}")
            if key not in self.state["entries"] and self.covered(fid, posts):
                self.note("fixture-already-covered", key, fixture=fid); used.add(fid); continue
            used.add(fid)
            owner = int(key.split(":")[1]) if key.startswith("next:") else tid
            if owner not in self.teams:
                continue
            h, a = (self.name(f["teams"][s]) for s in ("home", "away"))
            d = moment(f["fixture"]["date"])
            league = "الدوري السعودي للمحترفين" if f["league"]["id"] == 307 else E(f["league"]["name"])
            derby = {t["id"] for t in f["teams"].values()} <= set(self.teams) and d - self.now <= timedelta(hours=48)
            body = f"<p>يلتقي {h} و{a} في {league} يوم {d:%Y-%m-%d}، الساعة {d:%H:%M} بتوقيت السعودية (UTC+3).</p><h2>{'موعد القمة والقناة الناقلة' if derby else 'موعد المباراة والقناة الناقلة'}</h2><p>القنوات: {self.channels(fid)}.</p>"
            venue = (f["fixture"].get("venue") or {}).get("name")
            if venue:
                body += f"<h3>ملعب المباراة</h3><p>{E(venue)}</p>"
            body += f'<h2>تابع المباراة والنتائج</h2><p><a href="{SITE}/p/match.html?id={fid}">مركز المباراة وتحديثاتها</a> · <a href="{SITE}/p/matches-today.html">مباريات اليوم والنتائج</a> · <a href="{SITE}/p/saudi-league-table.html">ترتيب الدوري السعودي</a></p>'
            title = f"موعد مباراة {html.unescape(h)} و{html.unescape(a)} والقنوات الناقلة" if key.startswith("derby:") else f"موعد مباراة {self.teams[owner][1]} القادمة والقناة الناقلة"
            entry = dict(key=key, kind="post", slug=self.teams[owner][0] + "-next-match", title=title, html=body, sources=[dict(url=API_SOURCE, title="API-Football — موعد المباراة")])
            home = f["teams"]["home"]
            logo = home.get("logo")
            if home["id"] in self.teams and logo == f'https://media.api-sports.io/football/teams/{home["id"]}.png':
                entry.update(image_url=logo, image_alt=f"شعار نادي {html.unescape(h)}", image_verified=True,
                             image_source_url=API_SOURCE, image_credit="شعار النادي — API-Football / API-Sports؛ ليس صورة من المباراة.")
            else:
                # Licensed Saudi stadium archive; preserve the explicit archive caption.
                image = load(self.root / "content/gulf_plan.json", {}).get("settings", {}).get("saudi_round_image", {})
                entry.update(image)
                if https(image.get("image_source_url")):
                    entry["sources"].append(dict(url=image["image_source_url"], title="مصدر الصورة الأرشيفية"))
            self.sync(entry, fixture=fid, dynamic=True)

    def round_covered(self, year, rnd, posts):
        key = f"round:307:{year}:{rnd}"
        number = re.search(r"\d+$", rnd)
        for post in posts:
            if post.get("status", "LIVE") != "LIVE":
                continue
            if self.marked(post, key) or "gulf:topic:" + key in post.get("labels", []):
                return True
            title = html.unescape(re.sub(r"<[^>]+>", " ", post.get("title", "")))
            summary = re.search(r"(?<!\w)(?:نتائج|ملخص)\s+(?:مباريات\s+)?الجولة\s+(\d+)(?!\w)", title)
            if not number or not summary or int(summary[1]) != int(number[0]) or not re.search(r"(?<!\w)(?:السعودي|سعودي|روشن)(?!\w)", title):
                continue
            # An explicit title season takes precedence over incidental body dates.
            body = html.unescape(re.sub(r"<[^>]+>", " ", post.get("content", "")))
            title_years = re.findall(r"(?<!\d)(?:19|20)\d{2}(?!\d)", title)
            seasons = re.findall(r"(?<!\d)((?:19|20)\d{2})\s*[-/–—]\s*((?:19|20)\d{2})(?!\d)", title if title_years else body)
            if seasons:
                if all((int(start), int(end)) == (year, year + 1) for start, end in seasons):
                    return True
                continue
            years = set(map(int, title_years or re.findall(r"(?:الموسم|موسم)\s+((?:19|20)\d{2})(?!\d)", body)))
            if years:
                if year in years and years <= {year, year + 1}:
                    return True
                continue
            try:
                if moment(post["published"]).year in {year, year + 1}:
                    return True
            except (KeyError, TypeError, ValueError, AttributeError):
                pass
        return False

    def summaries(self):
        seasons = self.cached("saudi-season", 86400, lambda: self.feed("leagues", id=307, current="true"))
        years = [s["year"] for row in seasons if row.get("league", {}).get("id") == 307 for s in row.get("seasons", []) if s.get("current") is True]
        if len(years) != 1:
            return
        year = years[0]
        recent = self.cached(f"saudi-recent-{self.now.date()}", 3600, lambda: self.feed("fixtures", league=307, season=year, **{"from": (self.now - timedelta(days=14)).date().isoformat(), "to": self.now.date().isoformat(), "timezone": "Asia/Riyadh"}))
        rounds = set()
        for f in recent:
            try:
                if f["league"]["id"] == 307 and f["league"]["season"] == year and self.now - timedelta(days=14) <= moment(f["fixture"]["date"]) <= self.now and f["fixture"]["status"]["short"] in FINISHED:
                    rounds.add(f["league"]["round"])
            except (KeyError, TypeError, ValueError):
                continue
        if not rounds:
            return
        table = self.cached(f"saudi-teams-{year}", 86400, lambda: self.feed("standings", league=307, season=year))
        teamids = {r["team"]["id"] for b in table if b.get("league", {}).get("id") == 307 and b["league"].get("season") == year for g in b["league"].get("standings", []) for r in g}
        if len(teamids) < 2 or len(teamids) % 2:
            return
        for rnd in sorted(rounds):
            key = f"round:307:{year}:{rnd}"
            if key in self.state["entries"] or self.round_covered(year, rnd, self.listing("post")):
                continue
            full = self.feed("fixtures", league=307, season=year, round=rnd, timezone="Asia/Riyadh")
            activation = load(self.root / "content/gulf_plan.json", {}).get("settings", {}).get("round_summaries_not_before")
            if activation:
                kickoff_days = [moment(f["fixture"]["date"]).date().isoformat() for f in full if f.get("fixture", {}).get("date")]
                if not kickoff_days or max(kickoff_days) < activation:
                    self.note("pre-activation-round-skipped", key); continue
            seen, participants, rows = set(), [], []
            for f in full:
                try:
                    fid, lg = f["fixture"]["id"], f["league"]
                    goals = [f["goals"][s] for s in ("home", "away")]
                    if fid in seen or lg["id"] != 307 or lg["season"] != year or lg["round"] != rnd or f["fixture"]["status"]["short"] not in FINISHED or any(type(g) is not int or g < 0 for g in goals) or moment(f["fixture"]["date"]) > self.now:
                        break
                    suffix = " (بعد وقت إضافي)" if f["fixture"]["status"]["short"] == "AET" else ""
                    if f["fixture"]["status"]["short"] == "PEN":
                        penalty = (f.get("score") or {}).get("penalty") or {}
                        ph, pa = penalty.get("home"), penalty.get("away")
                        if any(type(v) is not int or v < 0 for v in (ph, pa)) or ph == pa:
                            break
                        suffix = f" (ركلات الترجيح {ph} — {pa})"
                    seen.add(fid); participants.extend(t["id"] for t in f["teams"].values())
                    rows.append(f'<li>{self.name(f["teams"]["home"])} {goals[0]} — {goals[1]} {self.name(f["teams"]["away"])}{suffix}</li>')
                except (KeyError, TypeError, ValueError):
                    break
            else:
                if len(seen) * 2 == len(teamids) and len(participants) == len(set(participants)) and set(participants) == teamids:
                    number = re.search(r"\d+$", rnd)
                    title = f"نتائج الجولة {number.group() if number else rnd} من دوري روشن السعودي"
                    from gulf_round_report import render_round_summary
                    body = render_round_summary(full, year, f"الجولة {number.group()}" if number else rnd, self.name)
                    image = load(self.root / "content/gulf_plan.json", {}).get("settings", {}).get("saudi_round_image", {})
                    sources = [dict(url=API_SOURCE, title="API-Football — النتائج النهائية")]
                    if image.get("image_verified") is True and https(image.get("image_source_url")):
                        sources += [dict(url=image["image_source_url"], title="مصدر الصورة الأرشيفية: Meshari Alawfi"),
                                    dict(url="https://creativecommons.org/licenses/by/4.0/", title="ترخيص الصورة CC BY 4.0؛ تصغير دون قص")]
                    self.sync(dict(key=key, kind="post", slug=f"saudi-{year}-round-{digest(rnd)[:8]}", title=title, html=body,
                                   sources=sources, verified_at=self.now.isoformat(), **image), round_summary=(year, rnd))

    def run(self, mode="run"):
        try:
            return self._run(mode)
        except Exception as exc:
            dump(self.output, dict(dry_run=not self.apply, mode=mode, checked_at=self.now.isoformat(),
                                   error=f"{type(exc).__name__}: {exc}", actions=self.actions))
            raise

    def _run(self, mode):
        self.backup.mkdir(parents=True, exist_ok=True)
        plan, entries = self.manifest()
        revisions = {str(e["key"]): digest(e) for e in plan.get("pages", [])}
        if mode != "bootstrap":
            self.asia(plan, entries)
        for entry in entries:
            self.sync(entry, dynamic=entry.pop("_dynamic", False), revision=revisions.get(str(entry["key"])))
        # 2026-12-03: retain Pages and official Asia monitoring, but suspend
        # legacy timetable/round-news Posts. New analytical articles use the
        # shared draft-only editorial path and its total three/day quota.
        if self.apply:
            # Prune bounded lookback cache, never the fixture deduplication history.
            self.state["cache"] = {k: v for k, v in self.state["cache"].items() if not k.startswith("saudi-recent-") or k >= "saudi-recent-" + (self.now - timedelta(days=14)).date().isoformat()}
            dump(self.state_path, self.state)
        result = dict(dry_run=not self.apply, mode=mode, checked_at=self.now.isoformat(), actions=self.actions)
        if plan.get("settings", {}).get("asian_cup_review"):
            result["asian_cup_review"] = plan["settings"]["asian_cup_review"]
        dump(self.output, result)
        return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", nargs="?", choices=("run", "bootstrap", "dry"), default="run")
    flags = parser.add_mutually_exclusive_group()
    flags.add_argument("--apply", action="store_true")
    flags.add_argument("--dry", action="store_true")
    args = parser.parse_args(argv)
    # Single-host lock; parent workflow must also use a repository concurrency group.
    import fcntl
    with open("/tmp/gulf-content.lock", "a", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        result = Engine(apply=args.apply and not args.dry and args.command != "dry").run(args.command)
    print(json.dumps(dict(dry_run=result["dry_run"], actions=len(result["actions"]), output="/tmp/gulf-output.json")))
    return result


if __name__ == "__main__":
    main()
