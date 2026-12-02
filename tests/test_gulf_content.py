"""Mock-only additive engine tests: no credentials, network, LLM, or Git calls."""
import copy
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gulf_content as g

NOW = datetime(2026, 12, 2, 12, tzinfo=g.TZ)
WINDOW = dict(start="2027-12-23", end="2028-01-21", status="afc_announced_fifa_approval_not_confirmed")
REGISTRY = {
    2932: ("al-hilal", "الهلال", 307, "Al-Hilal Saudi FC"),
    2939: ("al-nassr", "النصر", 307, "Al-Nassr"),
    2938: ("al-ittihad", "الاتحاد", 307, "Al-Ittihad FC"),
    2929: ("al-ahli", "الأهلي", 307, "Al-Ahli Jeddah"),
}
MOCK_IMAGE = dict(image_url="https://images.example.org/saudi-stadium-archive.jpg",
                  image_alt="صورة أرشيفية موثقة لملعب سعودي، وليست من المباراة",
                  image_verified=True, image_source_url="https://images.example.org/license",
                  image_credit="صورة أرشيفية — مصور الاختبار، CC BY 4.0؛ ليست من المباراة.")


def fixture(fid=100, home=2932, away=555, *, hours=24, status="NS", season=2026, league=307):
    names = {k: v[3] for k, v in REGISTRY.items()}
    return {
        "fixture": {"id": fid, "date": (NOW + timedelta(hours=hours)).isoformat(),
                    "status": {"short": status}, "venue": {"name": "الملعب الدولي"}},
        "teams": {"home": {"id": home, "name": names.get(home, "Home FC"),
                           "logo": f"https://media.api-sports.io/football/teams/{home}.png"},
                  "away": {"id": away, "name": names.get(away, "Away FC")}},
        "league": {"id": league, "season": season, "name": "Saudi Pro League", "round": "Regular Season - 12"},
        "goals": {"home": 2 if status in g.FINISHED else None, "away": 1 if status in g.FINISHED else None},
    }


def entry(key="schedule1", kind="page", **extra):
    extra = {**(MOCK_IMAGE if kind == "post" else {}), **extra}
    return dict(key=key, slug="asia-cup-2027-schedule", kind=kind, title="جدول مباريات كأس آسيا 2027",
                description="المواعيد الموثقة للبطولة", html="<h2>المواعيد المعلنة</h2><p>الموعد المعلن 23 ديسمبر 2027؛ موافقة FIFA لم تؤكد.</p>",
                publication_ready=True, verified_at="2026-12-01T12:00:00+03:00",
                sources=[{"url": "https://www.the-afc.com/", "title": "الاتحاد الآسيوي"}], **extra)


class Blogger:
    def __init__(self, pages=(), posts=(), page_size=100):
        self.data = {"page": {str(p["id"]): copy.deepcopy(p) for p in pages},
                     "post": {str(p["id"]): copy.deepcopy(p) for p in posts}}
        self.calls, self.page_size, self.counter = [], page_size, 1000
        self.get_hook = None

    def __call__(self, path, method="GET", data=None, **params):
        self.calls.append((path, method, copy.deepcopy(data), params))
        parts = path.strip("/").split("/")
        kind = parts[0][:-1]
        if method == "GET" and len(parts) == 1:
            start = int(params.get("pageToken", "0"))
            values = list(self.data[kind].values())
            result = {"items": copy.deepcopy(values[start:start + self.page_size])}
            if start + self.page_size < len(values):
                result["nextPageToken"] = str(start + self.page_size)
            return result
        if method == "POST":
            self.counter += 1
            rid = str(self.counter)
            slug = data["title"].lower().replace(" ", "-")
            url = g.SITE + (f"/p/{slug}.html" if kind == "page" else f"/2026/12/post-{rid}.html")
            self.data[kind][rid] = dict(data, id=rid, url=url)
            return copy.deepcopy(self.data[kind][rid])
        rid = parts[1]
        if method == "GET":
            if self.get_hook:
                self.get_hook(kind, rid, self)
            return copy.deepcopy(self.data[kind][rid])
        if method == "PATCH":
            self.data[kind][rid].update(data)
            return copy.deepcopy(self.data[kind][rid])
        raise AssertionError((path, method))

    @property
    def writes(self):
        return [c for c in self.calls if c[1] != "GET"]


class GulfContentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "data").mkdir()
        (self.root / "content").mkdir()
        (self.root / "team_pages.py").write_text("TEAMS = " + repr(REGISTRY), encoding="utf-8")
        self.plan([])
        self.api = Blogger()
        self.feed = Mock(return_value=[])
        self.env = patch.dict(os.environ, {"DRY_RUN": "0"})
        self.env.start()
        self.addCleanup(self.env.stop)

    def engine(self, apply=False, **kwargs):
        return g.Engine(self.api, self.feed, root=self.root, now=NOW, apply=apply,
                        output=self.root / "output.json", backup=self.root / "before", sleep=Mock(), **kwargs)

    def plan(self, pages, settings=None):
        settings = {"saudi_round_image": copy.deepcopy(MOCK_IMAGE), **(settings or {})}
        g.dump(self.root / "content/gulf_plan.json", dict(version=1, pages=pages, settings=settings))

    def writes(self, method):
        return [c for c in self.api.writes if c[1] == method]

    def test_native_page_get_omits_status_but_insert_returns_live(self):
        class NativeBlogger(Blogger):
            def __call__(self, path, method="GET", data=None, **params):
                result = super().__call__(path, method, data, **params)
                if method == "POST":
                    result["status"] = "LIVE"
                elif method == "GET" and len(path.strip("/").split("/")) == 2:
                    result.pop("status", None)
                return result
        self.api = NativeBlogger()
        self.plan([entry()])
        engine = self.engine(True)
        engine.run("bootstrap")
        self.assertEqual(engine.state["entries"]["schedule1"]["status"], "published")
        self.assertEqual(len(self.writes("POST")), 1)
        self.assertEqual(len(self.writes("PATCH")), 1)
        self.assertEqual(next(iter(self.api.data["page"].values()))["title"], entry()["title"])

    def test_missing_status_does_not_prove_live_if_page_is_not_in_live_listing(self):
        class UnlistedBlogger(Blogger):
            def __call__(self, path, method="GET", data=None, **params):
                result = super().__call__(path, method, data, **params)
                if method == "GET" and len(path.strip("/").split("/")) == 1:
                    result["items"] = []
                return result
        self.api = UnlistedBlogger()
        self.plan([entry()])
        engine = self.engine(True)
        with self.assertRaisesRegex(ValueError, "absent from Blogger's live"):
            engine.run("bootstrap")
        self.assertNotEqual(engine.state["entries"]["schedule1"].get("status"), "published")
        self.assertEqual(len(self.writes("POST")), 1)

    def own(self, resource, e, engine):
        kind = e.get("kind", "page")
        resource = copy.deepcopy(resource)
        resource["content"] = '<section data-gulf-key="' + e["key"] + '">' + resource.get("content", "") + '</section>'
        self.api.data[kind][str(resource["id"])] = resource
        engine.state["entries"][e["key"]] = dict(kind=kind, slug=e["slug"], id=str(resource["id"]),
            url=resource["url"], hash=g.signature(resource))
        return resource

    def source(self, f, *, confirmed=None):
        def fetch(path, **params):
            if path != "fixtures":
                return []
            if "team" in params:
                return [copy.deepcopy(f)] if params["team"] in {t["id"] for t in f["teams"].values()} else []
            if "id" in params:
                return [copy.deepcopy(confirmed if confirmed is not None else f)]
            return []
        self.feed.side_effect = fetch

    def test_dry_bootstrap_has_zero_api_or_state_writes_and_outputs_payload(self):
        self.plan([entry()])
        result = self.engine().run("bootstrap")
        self.assertTrue(result["dry_run"])
        self.assertFalse(self.api.writes)
        self.assertFalse((self.root / "data/gulf_content_state.json").exists())
        self.assertTrue((self.root / "output.json").exists())
        self.assertEqual([a["action"] for a in result["actions"]], ["create"])
        self.assertIn("data-gulf-key", result["actions"][0]["payload"]["content"])

    def test_empty_manifest_still_outputs_manifest_and_backup_directory(self):
        self.engine().run("bootstrap")
        self.assertTrue((self.root / "output.json").exists())
        self.assertTrue((self.root / "before").is_dir())

    def test_unready_entries_never_publish(self):
        e = entry(); e["publication_ready"] = False
        self.plan([e])
        self.assertEqual(self.engine(True).run("bootstrap")["actions"], [])
        self.assertFalse(self.api.writes)

    def test_create_page_english_slug_then_arabic_patch_same_url_and_readback(self):
        self.plan([entry()])
        self.engine(True).run("bootstrap")
        self.assertEqual(len(self.writes("POST")), 1)
        self.assertEqual(len(self.writes("PATCH")), 1)
        post = self.writes("POST")[0]
        self.assertEqual(post[0], "/pages")
        self.assertEqual(post[2]["title"], "asia cup 2027 schedule")
        page = next(iter(self.api.data["page"].values()))
        self.assertEqual(page["title"], entry()["title"])
        self.assertEqual(page["url"], g.SITE + "/p/asia-cup-2027-schedule.html")
        self.assertEqual(self.api.calls[-2][0], "/pages/1001")
        self.assertEqual(self.api.calls[-1][0], "/pages")
        self.assertEqual(self.api.calls[-1][3]["status"], "live")

    def test_rerun_is_idempotent(self):
        self.plan([entry()])
        self.engine(True).run("bootstrap")
        count = len(self.api.writes)
        self.engine(True).run("bootstrap")
        self.assertEqual(len(self.api.writes), count)

    def test_pages_listing_fully_paginates_and_lost_state_marker_is_skipped(self):
        self.api = Blogger(pages=[{"id": "1", "url": g.SITE + "/p/other.html", "content": "old"},
            {"id": "2", "url": g.SITE + "/p/asia-cup-2027-schedule.html", "content": '<b data-gulf-key="schedule1">old</b>'}], page_size=1)
        self.plan([entry()])
        out = self.engine(True).run("bootstrap")
        self.assertFalse(self.api.writes)
        self.assertEqual(out["actions"][0]["action"], "existing-unowned-or-lost-state")
        self.assertEqual(self.api.calls[1][3]["pageToken"], "1")

    def test_unowned_existing_slug_is_not_adopted(self):
        self.api.data["page"]["1"] = dict(id="1", url=g.SITE + "/p/asia-cup-2027-schedule.html", content="user article")
        self.plan([entry()])
        self.engine(True).run("bootstrap")
        self.assertFalse(self.api.writes)

    def test_protected_pages_are_never_mutated_or_recreated(self):
        for slug in g.PROTECTED:
            e = entry(); e["slug"] = slug
            self.plan([e])
            self.engine(True).run("bootstrap")
        self.assertFalse(self.api.writes)

    def test_dry_update_collects_before_snapshot_without_patching(self):
        e, engine = entry(), self.engine()
        self.own(dict(id="9", url=g.SITE + "/p/asia-cup-2027-schedule.html", title="old", content="old"), e, engine)
        engine.sync(e)
        self.assertFalse(self.api.writes)
        snapshots = list((self.root / "before").glob("*.json"))
        self.assertEqual(len(snapshots), 1)
        self.assertEqual(g.load(snapshots[0], {})["title"], "old")
        self.assertEqual(len([c for c in self.api.calls if c[0] == "/pages/9"]), 2)

    def test_concurrent_or_user_edit_is_not_overwritten(self):
        e, engine = entry(), self.engine(True)
        self.own(dict(id="9", url=g.SITE + "/p/asia-cup-2027-schedule.html", title="old", content="old"), e, engine)
        self.api.data["page"]["9"]["content"] += " human edit"
        engine.sync(e)
        self.assertFalse(self.api.writes)
        self.assertEqual(engine.actions[-1]["action"], "concurrent-or-user-edit")

    def test_second_get_concurrent_edit_prevents_patch(self):
        e, engine = entry(), self.engine(True)
        self.own(dict(id="9", url=g.SITE + "/p/asia-cup-2027-schedule.html", title="old", content="old"), e, engine)
        counter = []
        def change(kind, rid, api):
            counter.append(1)
            if len(counter) == 2:
                api.data[kind][rid]["title"] = "edited"
        self.api.get_hook = change
        engine.sync(e)
        self.assertFalse(self.api.writes)
        self.assertEqual(engine.actions[-1]["action"], "concurrent-edit")

    def test_history_pointer_without_own_marker_cannot_authorize_update(self):
        e, engine = entry(kind="post"), self.engine(True)
        self.own(dict(id="9", url=g.SITE + "/2026/12/old.html", title="old", content="old"), e, engine)
        original = self.api.data["post"]["9"]
        original["content"] = "existing old pipeline article"
        engine.state["entries"][e["key"]]["hash"] = g.signature(original)
        engine.sync(e)
        self.assertFalse(self.api.writes)
        self.assertEqual(engine.actions[-1]["action"], "concurrent-or-user-edit")

    def test_url_mismatch_fails_closed_before_write(self):
        e, engine = entry(), self.engine(True)
        self.own(dict(id="9", url=g.SITE + "/p/asia-cup-2027-schedule.html", title="old", content="old"), e, engine)
        self.api.data["page"]["9"]["url"] += "?changed=1"
        with self.assertRaisesRegex(ValueError, "identity/URL"):
            engine.sync(e)
        self.assertFalse(self.api.writes)

    def test_rate_limit_retries_get_and_respects_retry_after(self):
        class RateLimit(Exception):
            code, headers = 429, {"Retry-After": "3"}
        engine = self.engine()
        api = Mock(side_effect=[RateLimit(), {"items": []}])
        engine.blogger = api
        self.assertEqual(engine.listing("page"), [])
        engine.sleep.assert_called_once_with(3)

    def test_cli_defaults_dry_even_without_env(self):
        fake = Mock()
        fake.run.return_value = dict(dry_run=True, actions=[])
        with patch.object(g, "Engine", return_value=fake) as cls:
            g.main(["bootstrap"])
            self.assertFalse(cls.call_args.kwargs["apply"])
            g.main(["dry", "--apply"])
            self.assertFalse(cls.call_args.kwargs["apply"])
            g.main(["bootstrap", "--dry"])
            self.assertFalse(cls.call_args.kwargs["apply"])

    def test_environment_dry_run_overrides_apply(self):
        with patch.dict(os.environ, {"DRY_RUN": "1"}):
            self.assertFalse(self.engine(True).apply)

    def test_registry_uses_existing_provider_ids_not_guessed_ids(self):
        engine = self.engine()
        self.assertEqual(set(engine.teams), {2932, 2939, 2938, 2929})
        self.assertNotIn(269, engine.teams)

    def test_preview_requires_fresh_confirmed_fixture_and_no_dry_writes(self):
        f = fixture()
        self.source(f)
        engine = self.engine()
        engine.previews()
        planned = [a for a in engine.actions if a["action"] == "create"]
        self.assertEqual(len(planned), 1)
        self.assertLessEqual(len(planned[0]["payload"]["title"]), 60)
        self.assertIn("غير معلنة لهذه المباراة", planned[0]["payload"]["content"])
        self.assertFalse(self.api.writes)
        self.assertIn(("fixtures", {"team": 2932, "next": 1, "timezone": "Asia/Riyadh"}), [(c.args[0], c.kwargs) for c in self.feed.call_args_list])
        self.assertTrue(any(c.kwargs.get("id") == 100 for c in self.feed.call_args_list))

    def test_preview_uses_only_confirmed_home_logo_with_api_attribution(self):
        candidate, confirmed = fixture(), fixture()
        candidate["teams"]["home"]["logo"] = "https://untrusted.example/logo.png"
        self.source(candidate, confirmed=confirmed)
        self.engine(True).previews()
        self.assertEqual(len(self.writes("POST")), 1)
        body = next(iter(self.api.data["post"].values()))["content"]
        self.assertIn('<img src="' + confirmed["teams"]["home"]["logo"] + '"', body)
        self.assertIn('alt="شعار نادي الهلال"', body)
        self.assertIn("API-Football / API-Sports", body)
        self.assertNotIn(MOCK_IMAGE["image_url"], body)
        self.assertNotIn("untrusted.example", body)

    def test_preview_missing_or_untrusted_logo_uses_archive_with_original_caption(self):
        valid = fixture()["teams"]["home"]["logo"]
        for logo in (None, valid.replace("https:", "http:"), valid.replace("2932", "2939"),
                     valid.replace("media.api-sports.io", "media.api-sports.io.evil.example"),
                     valid.replace("media.api-sports.io", "user@media.api-sports.io"),
                     valid.replace("media.api-sports.io", "media.api-sports.io:443"),
                     valid + "?size=200", valid + "#logo", "https://images.example.org/logo.png"):
            with self.subTest(logo=logo):
                self.api = Blogger()
                candidate, confirmed = fixture(), fixture()
                confirmed["teams"]["home"]["logo"] = logo
                self.source(candidate, confirmed=confirmed)
                self.engine(True).previews()
                self.assertEqual(len(self.writes("POST")), 1)
                body = next(iter(self.api.data["post"].values()))["content"]
                self.assertIn('<img src="' + MOCK_IMAGE["image_url"] + '"', body)
                self.assertIn("<figcaption>" + MOCK_IMAGE["image_credit"] + "</figcaption>", body)
                self.assertIn(MOCK_IMAGE["image_source_url"], body)
                self.assertNotIn('<img src="https://media.api-sports.io/', body)
                (self.root / "data/gulf_content_state.json").unlink()

    def test_preview_without_actual_logo_or_archive_is_blocked(self):
        self.plan([], {"saudi_round_image": {}})
        f = fixture(); del f["teams"]["home"]["logo"]
        self.source(f)
        engine = self.engine(True)
        engine.previews()
        self.assertFalse(self.api.writes)
        self.assertEqual(engine.actions[-1]["action"], "image-policy-blocker")
        self.assertFalse(engine.state["entries"])
        self.assertFalse(engine.state["fixtures"])

    def test_fresh_cancelled_live_finished_or_wrong_identity_never_publishes(self):
        for status in ("PST", "TBD", "1H", "FT", "CANC"):
            with self.subTest(status=status):
                self.source(fixture(), confirmed=fixture(status=status))
                engine = self.engine(True)
                engine.previews()
                self.assertFalse(self.api.writes)
        wrong = fixture(); wrong["fixture"]["id"] = 200
        self.source(fixture(), confirmed=wrong)
        self.engine(True).previews()
        self.assertFalse(self.api.writes)

    def test_unverified_team_name_and_naive_dates_fail_closed(self):
        for value in ("wrong-name", "naive-date"):
            f = fixture()
            if value == "wrong-name":
                f["teams"]["home"]["name"] = "Al Hilal guessed alias"
            else:
                f["fixture"]["date"] = "2026-12-03T15:00:00"
            self.source(f)
            self.engine(True).previews()
        self.assertFalse(self.api.writes)

    def test_future_limit_and_saudi_timezone_date_rollover(self):
        self.source(fixture(hours=14 * 24 + 1))
        self.engine(True).previews()
        self.assertFalse(self.api.writes)
        f = fixture(); f["fixture"]["date"] = "2026-12-02T22:30:00Z"
        self.source(f)
        engine = self.engine()
        engine.previews()
        content = next(a["payload"]["content"] for a in engine.actions if a["action"] == "create")
        self.assertIn("2026-12-03", content)
        self.assertIn("01:30", content)
        self.assertIn("بتوقيت السعودية", content)

    def test_shifted_fixture_updates_same_owned_stable_post(self):
        self.source(fixture())
        self.engine(True).previews()
        original = next(iter(self.api.data["post"]))
        self.source(fixture(fid=101, away=556, hours=80))
        self.engine(True).previews()
        self.assertEqual(list(self.api.data["post"]), [original])
        content = self.api.data["post"][original]["content"]
        self.assertIn('data-gulf-fixture="101"', content)
        self.assertEqual(len(self.writes("POST")), 1)
        state = g.load(self.root / "data/gulf_content_state.json", {})
        self.assertEqual(set(state["fixtures"]), {"100", "101"})

    def test_same_fixture_time_shift_uses_confirmed_date_and_rerun_idempotent(self):
        self.source(fixture(), confirmed=fixture(hours=49))
        self.engine(True).previews()
        content = next(iter(self.api.data["post"].values()))["content"]
        self.assertIn("2026-12-04", content)
        count = len(self.api.writes)
        self.engine(True).previews()
        self.assertEqual(len(self.api.writes), count)

    def test_existing_preview_state_and_crosslive_paginated_marker_prevent_duplicate(self):
        self.source(fixture())
        g.dump(self.root / "data/previews_state.json", {"posts": [{"fid": 100, "post_id": "old"}]})
        self.engine(True).previews()
        self.assertFalse(self.api.writes)
        (self.root / "data/previews_state.json").unlink()
        self.api = Blogger(posts=[dict(id="1", url=g.SITE + "/old", content="other"),
                                  dict(id="2", url=g.SITE + "/covered", content='<div data-id="100"></div>')], page_size=1)
        self.engine(True).previews()
        self.assertFalse(self.api.writes)

    def test_dry_legacy_preview_state_does_not_block_real_publication(self):
        self.source(fixture())
        g.dump(self.root / "data/previews_state.json", {"posts": [{"fid": 100, "dry": True, "post_id": None}]})
        self.engine(True).previews()
        self.assertEqual(len(self.writes("POST")), 1)

    def test_existing_team_guides_are_readonly_reused_no_duplicate_stable_posts(self):
        g.dump(self.root / "data/team_pages.json", {str(t): dict(id=str(t), url=g.SITE + f"/2026/08/{t}.html") for t in REGISTRY})
        self.source(fixture())
        engine = self.engine(True)
        engine.previews()
        self.assertFalse(self.api.writes)
        reused = [a for a in engine.actions if a["action"] == "reused"]
        self.assertEqual(len(reused), 4)
        self.assertTrue(all(a["owner"] == "team_pages.py" for a in reused))

    def test_derby_one_event_only_before_48_hours_no_second_generic_preview(self):
        g.dump(self.root / "data/team_pages.json", {str(t): dict(id=str(t), url=g.SITE + f"/2026/08/{t}.html") for t in REGISTRY})
        self.source(fixture(away=2939, hours=47))
        self.engine(True).previews()
        self.assertEqual(len(self.writes("POST")), 1)
        self.assertIn('data-gulf-key="derby:100"', next(iter(self.api.data["post"].values()))["content"])
        self.engine(True).previews()
        self.assertEqual(len(self.writes("POST")), 1)

    def test_derby_after_48_hours_reuses_guides_only(self):
        g.dump(self.root / "data/team_pages.json", {str(t): dict(id=str(t), url=g.SITE + f"/2026/08/{t}.html") for t in REGISTRY})
        self.source(fixture(away=2939, hours=49))
        self.engine(True).previews()
        self.assertFalse(self.api.writes)

    def test_verified_fixture_specific_channels_only(self):
        engine = self.engine()
        self.assertIn("غير معلنة", engine.channels(100))
        g.dump(self.root / "content/gulf_channels.json", {"fixtures": {"100": dict(verified=True, channels=["القناة المؤكدة"],
               source_url="https://example.org/announcement", verified_at=NOW.isoformat())}})
        self.assertIn("القناة المؤكدة", engine.channels(100))
        self.assertIn("غير معلنة", engine.channels(101))
        row = g.load(self.root / "content/gulf_channels.json", {})
        row["fixtures"]["100"]["verified"] = False
        g.dump(self.root / "content/gulf_channels.json", row)
        self.assertIn("غير معلنة", engine.channels(100))

    def test_source_dates_are_not_falsely_replaced_by_current_time(self):
        self.plan([entry()])
        output = self.engine().run("bootstrap")
        content = output["actions"][0]["payload"]["content"]
        self.assertIn("2026-12-01T12:00:00+03:00", content)
        self.assertNotIn(NOW.isoformat(), content)
        self.assertNotIn("searchDescription", output["actions"][0]["payload"])

    def test_static_owned_posts_are_one_topic_and_never_claim_old_post(self):
        e = entry(key="opening2", kind="post")
        self.plan([e])
        self.engine(True).run("bootstrap")
        self.engine(True).run("bootstrap")
        self.assertEqual(len(self.writes("POST")), 1)
        self.assertTrue(all(c[0].startswith("/posts") for c in self.api.writes))

    def test_verified_relevant_manifest_image_only(self):
        e = entry(kind="post", image_url="https://images.example.org/real.jpg", image_alt="ملعب البطولة", image_verified=True, image_credit="المصدر المرخّص")
        engine = self.engine()
        engine.sync(e)
        body = next(a["payload"]["content"] for a in engine.actions if a["action"] == "create")
        self.assertIn('<img src="https://images.example.org/real.jpg"', body)
        self.assertNotIn("image-policy-blocker", [a["action"] for a in engine.actions])

    def test_missing_or_unverified_post_image_blocks_even_apply(self):
        for image in ({}, dict(image_url="http://images.example.org/photo.jpg", image_alt="ملعب", image_verified=True),
                      dict(image_url="https://images.example.org/photo.jpg", image_alt="ملعب"),
                      dict(image_url="https://images.example.org/photo.jpg", image_verified=True)):
            with self.subTest(image=image):
                e = entry(kind="post")
                for field in MOCK_IMAGE:
                    e.pop(field)
                e.update(image)
                engine = self.engine(True)
                engine.sync(e)
                self.assertFalse(self.api.writes)
                self.assertEqual(engine.actions[-1]["action"], "image-policy-blocker")
                self.assertFalse(engine.state["entries"])
                self.assertFalse((self.root / "data/gulf_content_state.json").exists())

    def test_asia_schedule_validates_competition_season_and_official_date_window(self):
        engine = self.engine()
        f = fixture(league=7, season=2027)
        f["fixture"]["date"] = "2027-12-23T19:00:00+03:00"
        body = engine.asia_html("schedule", [f], WINDOW)
        self.assertIn("ليست تأكيدًا لاكتمال الجدول", body)
        self.assertIn("موافقة FIFA لم تُؤكد", body)
        self.assertNotIn("الجدول الكامل", body)
        for lg, year, date in ((17, 2027, "2027-12-23"), (7, 2026, "2027-12-23"), (7, 2027, "2027-01-07"), (7, 2027, "2028-01-22")):
            wrong = copy.deepcopy(f)
            wrong["league"].update(id=lg, season=year)
            wrong["fixture"]["date"] = date + "T19:00:00+03:00"
            self.assertIsNone(engine.asia_html("schedule", [wrong], WINDOW))
        self.assertIsNone(engine.asia_html("schedule", [], WINDOW))
        self.assertIsNone(engine.asia_html("schedule", [f]))

    def test_asia_refresh_ready_page_real_data_never_daily_reset(self):
        e = entry()
        self.plan([e], {"asia_schedule_key": e["key"], "asian_cup_window": WINDOW})
        f = fixture(league=7, season=2027); f["fixture"]["date"] = "2027-12-23T19:00:00+03:00"
        self.feed.side_effect = lambda path, **params: [f] if path == "fixtures" and params.get("league") == 7 else []
        self.engine(True).run()
        page = next(iter(self.api.data["page"].values()))
        self.assertIn("2027-12-23 19:00", page["content"])
        self.assertEqual([c.kwargs for c in self.feed.call_args_list if c.kwargs.get("league") == 7][0], dict(league=7, season=2027, timezone="Asia/Riyadh"))
        count = len(self.api.writes)
        self.engine(True).run()
        self.assertEqual(len(self.api.writes), count)
        # After API cache expiry an empty feed must preserve verified runtime content.
        self.feed.side_effect = None; self.feed.return_value = []
        engine = self.engine(True); engine.now += timedelta(days=2)
        engine.run()
        self.assertEqual(len(self.api.writes), count)
        self.assertIn("2027-12-23 19:00", next(iter(self.api.data["page"].values()))["content"])

    def test_asia_runtime_cannot_unlock_explicitly_blocked_manifest(self):
        e = entry(); e["publication_ready"] = False
        self.plan([e], {"asia_schedule_key": e["key"], "asian_cup_window": WINDOW})
        self.engine(True).run()
        self.assertFalse(self.api.writes)
        self.assertFalse(any(c.kwargs.get("league") == 7 for c in self.feed.call_args_list))

    def test_empty_asia_api_keeps_official_static_manifest_dates(self):
        self.plan([entry()], {"asia_schedule_key": "schedule1", "asian_cup_window": WINDOW})
        result = self.engine().run()
        body = next(a["payload"]["content"] for a in result["actions"] if a["action"] == "create")
        self.assertIn("23 ديسمبر 2027", body)
        self.assertNotIn("ليست تأكيدًا", body)

    def test_asia_standings_never_placeholder_and_requires_actual_groups(self):
        e = entry(key="standings6"); e.update(slug="asia-cup-2027-standings", title="ترتيب كأس آسيا 2027", html="<p>ستظهر البيانات قريبًا</p>")
        self.plan([e])
        self.engine(True).run("bootstrap")
        self.assertFalse(self.api.writes)
        engine = self.engine()
        self.assertIsNone(engine.asia_html("standings", [], WINDOW))
        actual = [{"league": {"id": 7, "season": 2027, "standings": [[dict(rank=1, points=0, all={"played": 0}, group="Group A", team={"id": 23, "name": "Saudi Arabia"})]]}}]
        self.assertIn("Group A", engine.asia_html("standings", actual, WINDOW))
        actual[0]["league"]["season"] = 2026
        self.assertIsNone(engine.asia_html("standings", actual, WINDOW))

    def round_feed(self, full):
        ids = [2932, 2939, 2938, 2929]
        table = [{"league": {"id": 307, "season": 2026, "standings": [[{"team": {"id": t}} for t in ids]]}}]
        def feed(path, **params):
            if path == "leagues":
                return [{"league": {"id": 307}, "seasons": [{"current": True, "year": 2026}]}]
            if path == "standings":
                return table
            if path == "fixtures" and "round" in params:
                return copy.deepcopy(full)
            if path == "fixtures" and "from" in params:
                return [fixture(home=2932, away=2939, hours=-24, status="FT")]
            return []
        self.feed.side_effect = feed

    def test_round_summary_all_matches_complete_one_post_per_round(self):
        full = [fixture(home=2932, away=2939, hours=-24, status="FT"), fixture(fid=101, home=2938, away=2929, hours=-22, status="FT")]
        self.round_feed(full)
        self.engine(True).summaries()
        self.engine(True).summaries()
        self.assertEqual(len(self.writes("POST")), 1)
        post = next(iter(self.api.data["post"].values()))
        self.assertIn("نتائج الجولة 12 من دوري روشن", post["title"])
        self.assertIn("الهلال 2 — 1 النصر", post["content"])
        self.assertIn("الاتحاد 2 — 1 الأهلي", post["content"])
        query = next(c.kwargs for c in self.feed.call_args_list if "round" in c.kwargs)
        self.assertEqual(query["round"], "Regular Season - 12")
        self.assertNotIn("from", query)
        self.assertEqual(sum("from" in c.kwargs for c in self.feed.call_args_list), 1)

    def test_round_incomplete_postponed_missing_goals_or_partial_response_skips(self):
        a = fixture(home=2932, away=2939, hours=-24, status="FT")
        b = fixture(fid=101, home=2938, away=2929, hours=-22, status="FT")
        cases = [[a], [a, fixture(fid=101, home=2938, away=2929, hours=2)], [a, fixture(fid=101, home=2938, away=2929, status="PST")]]
        bad = copy.deepcopy(b); bad["goals"]["home"] = None
        cases += [[a, bad]]
        for full in cases:
            with self.subTest(full=full):
                self.round_feed(full)
                self.engine(True).summaries()
                self.assertFalse(self.api.writes)

    def test_round_major_report_is_different_topic_not_a_round_duplicate(self):
        self.api.data["post"]["old"] = dict(id="old", url=g.SITE + "/old", content='<!-- match-report:fixture=100 -->', labels=["تقارير المباريات"])
        self.round_feed([fixture(home=2932, away=2939, hours=-24, status="FT"), fixture(fid=101, home=2938, away=2929, hours=-22, status="FT")])
        self.engine(True).summaries()
        self.assertEqual(len(self.writes("POST")), 1)

    def test_legacy_live_round_summary_without_marker_covers_same_round_and_season(self):
        full = [fixture(home=2932, away=2939, hours=-24, status="FT"), fixture(fid=101, home=2938, away=2929, hours=-22, status="FT")]
        cases = [
            dict(title="نتائج الجولة 12 من الدوري السعودي 2026-2027", content="نتائج جميع المباريات"),
            dict(title="ملخص الجولة 12 من دوري روشن", content="<p>موسم 2026-2027</p>"),
            dict(title="نتائج مباريات الجولة ١٢ من دوري روشن 2026/2027", content="نتائج المباريات"),
            dict(title="ملخص الجولة 12 من دوري روشن", content="موسم 2026", published="2024-12-01T12:00:00+03:00"),
            dict(title="نتائج الجولة 12 من الدوري السعودي", published=NOW.isoformat()),
            dict(title="ملخص الجولة 12 من دوري روشن", published="2027-05-01T12:00:00+03:00"),
        ]
        for fields in cases:
            with self.subTest(fields=fields):
                old = dict(id="legacy", url=g.SITE + "/legacy", content="", status="LIVE")
                old.update(fields)
                self.api = Blogger(posts=[dict(id="other", content="unrelated"), old], page_size=1)
                self.round_feed(full)
                engine = self.engine(True)
                engine.summaries()
                self.assertFalse(self.api.writes)
                self.assertFalse(engine.state["entries"])
                self.assertTrue(any(c[3].get("pageToken") == "1" for c in self.api.calls))
                self.assertFalse(any("round" in c.kwargs for c in self.feed.call_args_list))

    def test_legacy_other_round_year_league_draft_or_match_report_does_not_cover_round(self):
        full = [fixture(home=2932, away=2939, hours=-24, status="FT"), fixture(fid=101, home=2938, away=2929, hours=-22, status="FT")]
        title = "نتائج الجولة 12 من الدوري السعودي"
        cases = [
            dict(title=title.replace("12", n)) for n in ("1", "2", "112", "121")
        ] + [
            dict(published="2024-12-01T12:00:00+03:00"),
            dict(content="آخر مراجعة في 2026", published="2024-12-01T12:00:00+03:00"),
            dict(title=title + " 2025-2026", content="تحديث في 2026"),
            dict(content="موسم 2025-2026"),
            dict(content="موسم 2025"),
            dict(title=title + " 2027-2028"),
            dict(title=title + " 2027-2026"),
            dict(title=title + " 2026-2026"),
            dict(title="نتائج الجولة 12 من الدوري الإنجليزي 2026-2027"),
            dict(title=title + " 2026-2027", status="DRAFT"),
            dict(published=None),
            dict(published="2026-12-01T12:00:00"),
            dict(title="ملخص مباراة الهلال والنصر في الجولة 12 من الدوري السعودي 2026-2027"),
            dict(title="نتائج مباراة الهلال والنصر في الجولة 12 من دوري روشن 2026-2027"),
        ]
        for fields in cases:
            with self.subTest(fields=fields):
                old = dict(id="legacy", url=g.SITE + "/legacy", title=title, content="", status="LIVE", published=NOW.isoformat())
                old.update(fields)
                self.api = Blogger(posts=[old])
                self.round_feed(full)
                self.engine(True).summaries()
                self.assertEqual(len(self.writes("POST")), 1)
                self.assertEqual(self.api.data["post"]["legacy"], old)
                (self.root / "data/gulf_content_state.json").unlink()

    def test_legacy_round_summary_appearing_on_create_refresh_blocks_race(self):
        self.round_feed([fixture(home=2932, away=2939, hours=-24, status="FT"), fixture(fid=101, home=2938, away=2929, hours=-22, status="FT")])
        original = self.api
        def raced(path, method="GET", data=None, **params):
            if path == "/posts" and method == "GET" and any(c[0] == "/posts" for c in original.calls):
                original.data["post"]["legacy"] = dict(id="legacy", title="ملخص الجولة 12 من دوري روشن", content="موسم 2026-2027", status="LIVE")
            return original(path, method, data, **params)
        engine = self.engine(True)
        engine.blogger = raced
        engine.summaries()
        self.assertFalse(self.api.writes)
        self.assertEqual(engine.actions[-1]["action"], "create-race-skip")

    def test_round_summary_missing_archive_image_blocks_publication(self):
        self.plan([], {"saudi_round_image": {}})
        self.round_feed([fixture(home=2932, away=2939, hours=-24, status="FT"), fixture(fid=101, home=2938, away=2929, hours=-22, status="FT")])
        engine = self.engine(True)
        engine.summaries()
        self.assertFalse(self.api.writes)
        self.assertEqual(engine.actions[-1]["action"], "image-policy-blocker")
        self.assertFalse(engine.state["entries"])

    def test_content_seo_lazy_helper_contract_and_description_limit(self):
        helper = Mock(return_value=("عنوان سليم", "<p>افتتاحية واضحة</p>", "وصف"))
        module = type(sys)("content_seo"); module.prepare_content = helper
        with patch.dict(sys.modules, {"content_seo": module}):
            out = g.prepare("عنوان", "<p>نص</p>", "وصف أصلي")
        helper.assert_called_once_with("عنوان", "<p>نص</p>", description="وصف أصلي")
        self.assertEqual(out[2], "وصف")
        with patch.dict(sys.modules, {"content_seo": None}):
            self.assertLessEqual(len(g.prepare("س" * 100, "<p>" + "ص" * 500 + "</p>")[2]), 155)

    def test_asia_deferred_flag_blocks_even_ready_entries_and_api_refresh(self):
        self.plan([entry()], {"asian_cup_enabled": False, "asian_cup_window": WINDOW})
        out = self.engine(True).run()
        self.assertFalse(self.api.writes)
        self.assertIn("asian-cup-deferred", [a["action"] for a in out["actions"]])
        self.assertFalse(any(c.kwargs.get("league") == 7 for c in self.feed.call_args_list))

    def test_optional_parent_watch_review_is_daily_and_cannot_lose_new_manifest_revision(self):
        self.plan([], {"asian_cup_enabled": False, "asian_cup_auto_resume": True})
        module = type(sys)("asian_cup_watch")
        module.review = Mock(side_effect=lambda plan, api: plan)
        with patch.dict(sys.modules, {"asian_cup_watch": module}):
            self.engine(True).run("bootstrap")
            self.engine(True).run("bootstrap")
            self.assertEqual(module.review.call_count, 1)
            e = entry(key="thmanyah-guide"); e.update(slug="saudi-tv", title="دليل النقل التلفزيوني")
            self.plan([e], {"asian_cup_enabled": False, "asian_cup_auto_resume": True})
            self.engine(True).run("bootstrap")
            self.assertEqual(module.review.call_count, 2)
            self.assertEqual(len(self.writes("POST")), 1)

    def test_legacy_topic_reuse_and_news_ownership_prevent_new_articles(self):
        engine = self.engine(True)
        for topic in (7, 8, 16, 20, 17, 18, 19):
            e = entry(); e["topic_id"] = topic
            engine.sync(e)
        self.assertFalse(self.api.writes)
        scorer = next(a for a in engine.actions if any("#top-scorers" in u for u in a.get("urls", [])))
        self.assertEqual(scorer["urls"], [g.SITE + "/p/saudi-league-table.html#top-scorers"])

    def test_error_still_emits_output_manifest_without_api_writes(self):
        self.plan([entry()])
        self.api.get_hook = None
        engine = self.engine()
        engine.blogger = Mock(side_effect=RuntimeError("read-only API unavailable"))
        with self.assertRaisesRegex(RuntimeError, "unavailable"):
            engine.run("bootstrap")
        result = g.load(self.root / "output.json", {})
        self.assertTrue(result["dry_run"])
        self.assertIn("unavailable", result["error"])
        self.assertFalse(self.api.writes)

    def test_watcher_network_failure_does_not_block_ready_saudi_page(self):
        e = entry(key="thmanyah-guide"); e.update(slug="saudi-tv", title="دليل النقل التلفزيوني")
        self.plan([e], {"asian_cup_enabled": False, "asian_cup_auto_resume": True})
        module = type(sys)("asian_cup_watch"); module.review = Mock(side_effect=RuntimeError("official website unavailable"))
        with patch.dict(sys.modules, {"asian_cup_watch": module}):
            output = self.engine(True).run("bootstrap")
        self.assertEqual(len(self.writes("POST")), 1)
        self.assertIn("asian-review-pending", [a["action"] for a in output["actions"]])

    def test_registered_guide_next_read_is_cached_and_no_unneeded_confirmation(self):
        g.dump(self.root / "data/team_pages.json", {str(t): dict(id=str(t), url=g.SITE + f"/2026/08/{t}.html") for t in REGISTRY})
        self.source(fixture())
        engine = self.engine()
        engine.previews(); engine.previews()
        self.assertEqual(self.feed.call_count, 4)
        self.assertFalse(any("id" in c.kwargs for c in self.feed.call_args_list))
        self.assertFalse(self.api.writes)

    def test_penalty_round_result_requires_real_penalty_score(self):
        a = fixture(home=2932, away=2939, hours=-24, status="PEN")
        b = fixture(fid=101, home=2938, away=2929, hours=-22, status="AET")
        self.round_feed([a, b])
        self.engine(True).summaries()
        self.assertFalse(self.api.writes)
        a["score"] = {"penalty": {"home": 5, "away": 4}}
        self.round_feed([a, b])
        self.engine(True).summaries()
        self.assertEqual(len(self.writes("POST")), 1)
        self.assertIn("ركلات الترجيح 5 — 4", next(iter(self.api.data["post"].values()))["content"])


if __name__ == "__main__":
    unittest.main()
