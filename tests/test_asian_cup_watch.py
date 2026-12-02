"""Offline tests: no Blogger writes, external requests, or live API calls."""
import copy
import importlib.util
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import asian_cup_watch as aw

NOW = datetime(2026, 12, 2, 3, 0, tzinfo=aw.TZ)
NEW_PDF = "https://assets.the-afc.com/2027_AFC_Asian_Cup/AFC-Asian-Cup-2027™_Match-Schedule_2027-12.pdf"
NEWS = "https://www.the-afc.com/en/national/afc_asian_cup.html/news/important-update-asian-cup-2027™"
TEXT = "AFC Asian Cup Saudi Arabia 2027 Match Schedule 23 December 2027 - 21 January 2028"


def pdf_bytes(text=TEXT):
    """Create a small real PDF with stdlib only, for pypdf extraction tests."""
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 10 Tf 20 100 Td ({escaped}) Tj ET".encode("ascii")
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>",
               b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 1000 200] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
               b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream"]
    out, offsets = bytearray(b"%PDF-1.4\n"), [0]
    for i, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out.extend(f"{i} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref = len(out)
    out.extend(b"xref\n0 6\n0000000000 65535 f \n")
    for offset in offsets[1:]:
        out.extend(f"{offset:010d} 00000 n \n".encode())
    out.extend(f"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return bytes(out)


def fixtures():
    first = datetime(2027, 12, 23, 18, 0, tzinfo=aw.TZ)
    return [dict(fixture=dict(id=1000 + i, date=(first + timedelta(hours=i * 13)).isoformat()),
                 league=dict(id=7, season=2027, round="Group Stage - 1"),
                 teams=dict(home=dict(id=1 + i % 24, name="Team " + str(1 + i % 24)),
                            away=dict(id=1 + (i + 1) % 24, name="Team " + str(1 + (i + 1) % 24))))
            for i in range(51)]


def plan():
    return dict(version=1, settings=dict(asian_cup_enabled=False),
                pages=[dict(key="roshn", slug="saudi-league", publication_ready=True, html="Untouched")])


def fetch_map(mapping):
    return Mock(side_effect=lambda url: mapping[url])


class WatchTests(unittest.TestCase):
    def setUp(self):
        self.manifest, self.state = plan(), {}
        self.api = Mock(return_value=fixtures())
        self.fetch = fetch_map({aw._url(aw.HOME): f'<a href="{NEW_PDF}">Match schedule</a>'.encode(),
                                aw._url(NEW_PDF): pdf_bytes()})
        # Source validation is tested separately with the real optional parser.
        self.parser = patch.object(aw, "_pdf_text", return_value=TEXT)
        self.parser.start()
        self.addCleanup(self.parser.stop)

    def run_review(self, **kwargs):
        return aw.review_manifest(self.manifest, self.state, self.api,
                                  now=kwargs.pop("now", NOW), fetcher=kwargs.pop("fetcher", self.fetch), **kwargs)

    def assert_deferred(self, result, status=None):
        self.assertIs(result["settings"]["asian_cup_enabled"], False)
        self.assertFalse(any(p.get("key") == aw.KEY for p in result["pages"]))
        self.assertEqual(result["pages"][0], self.manifest["pages"][0])
        if status:
            self.assertEqual(self.state["asia_watch"]["status"], status)

    def test_known_old_pdf_blocked_even_with_query_or_encoded_unicode(self):
        for suffix in ("", "?cache=new"):
            with self.subTest(suffix=suffix):
                self.state = {}
                old = aw._url(aw.KNOWN_STALE_URL) + suffix
                fetch = fetch_map({aw._url(aw.HOME): f'<a href="{old}">Schedule</a>'.encode()})
                self.assert_deferred(self.run_review(fetcher=fetch), "pending")
                self.assertIn("October", self.state["asia_watch"]["reason"])
                self.assertEqual(fetch.call_count, 1)
        self.api.assert_not_called()

    def test_escaped_ssr_old_pdf_is_found_but_never_requested(self):
        source = ('<script>{"body":"\\u003Ca href=\\"' + aw.KNOWN_STALE_URL
                  + '\\"\\u003Ematch schedule\\u003C/a\\u003E"}</script>')
        self.assert_deferred(self.run_review(fetcher=fetch_map({aw._url(aw.HOME): source.encode()})), "pending")
        self.api.assert_not_called()

    def test_network_failure_cached_once_per_riyadh_day(self):
        fetch = Mock(side_effect=OSError("network failure"))
        self.assert_deferred(self.run_review(fetcher=fetch), "source_unavailable")
        self.assert_deferred(self.run_review(fetcher=fetch, now=NOW + timedelta(hours=15)))
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(self.state["asia_watch"]["checked_day"], "2026-12-02")
        self.run_review(fetcher=fetch, now=NOW + timedelta(days=1))
        self.assertEqual(fetch.call_count, 2)
        self.api.assert_not_called()

    def test_current_full_51_fixtures_activate_and_deepcopy_input(self):
        original = copy.deepcopy(self.manifest)
        result = self.run_review()
        self.assertEqual(self.manifest, original)
        self.assertTrue(result["settings"]["asian_cup_enabled"])
        self.assertEqual(result["settings"]["asia_schedule_key"], aw.KEY)
        self.assertEqual(self.state["asia_watch"]["status"], "verified")
        entry = result["pages"][-1]
        self.assertEqual((entry["key"], entry["slug"], entry["kind"], entry["topic_id"]),
                         (aw.KEY, aw.SLUG, "page", 1))
        self.assertTrue(entry["publication_ready"])
        self.assertLessEqual(len(entry["title"]), 60)
        self.assertLessEqual(len(entry["description"]), 155)
        self.assertEqual(entry["html"].count("<tr>"), 52)
        self.assertIn("بتوقيت السعودية", entry["html"])
        self.assertIn("https://www.fottballcia.com/p/match.html?id=1000", entry["html"])
        self.assertEqual([s["url"] for s in entry["sources"]], [aw._url(NEW_PDF), aw.API_SOURCE])
        self.api.assert_called_once_with("fixtures", league=7, season=2027, timezone="Asia/Riyadh")

    def test_same_day_cached_snapshot_reinserted_but_not_shared_or_duplicated(self):
        first = self.run_review()
        self.manifest = first
        self.manifest["pages"].append(dict(key=aw.KEY, slug=aw.SLUG, publication_ready=False))
        again = self.run_review(now=NOW + timedelta(hours=16))
        self.assertEqual(sum(e.get("key") == aw.KEY for e in again["pages"]), 1)
        self.assertEqual(self.api.call_count, 1)
        self.assertEqual(self.fetch.call_count, 2)
        self.assertEqual(again["pages"][-1], self.state["asia_watch"]["snapshot"])
        again["pages"][-1]["title"] = "mutated caller copy"
        self.assertNotEqual(again["pages"][-1]["title"], self.state["asia_watch"]["snapshot"]["title"])

    def test_next_day_rechecks_provider_and_stable_evidence_keeps_entry_identical(self):
        first = self.run_review()
        second = self.run_review(now=NOW + timedelta(days=1))
        self.assertEqual(self.api.call_count, 2)
        self.assertEqual(first["pages"][-1], second["pages"][-1])
        changed = fixtures()
        changed[0]["fixture"]["date"] = "2027-12-23T19:00:00+03:00"
        self.api.return_value = changed
        third = self.run_review(now=NOW + timedelta(days=2))
        self.assertNotEqual(first["pages"][-1]["html"], third["pages"][-1]["html"])
        self.assertNotEqual(first["pages"][-1]["verified_at"], third["pages"][-1]["verified_at"])

    def test_next_day_invalid_api_does_not_replay_old_snapshot(self):
        self.run_review()
        self.api.return_value = []
        self.assert_deferred(self.run_review(now=NOW + timedelta(days=1)), "pending")
        self.assertNotIn("snapshot", self.state["asia_watch"])
        self.assertEqual(self.state["asia_watch"]["source_url"], aw._url(NEW_PDF))

    def test_riyadh_midnight_not_utc_controls_daily_cache(self):
        self.run_review(now=datetime(2026, 12, 2, 20, 59, tzinfo=timezone.utc))
        self.run_review(now=datetime(2026, 12, 2, 21, 1, tzinfo=timezone.utc))
        self.assertEqual(self.api.call_count, 2)
        self.assertEqual(self.state["asia_watch"]["checked_day"], "2026-12-03")

    def test_revised_url_with_old_pdf_dates_rejected(self):
        with patch.object(aw, "_pdf_text", return_value="Asian Cup 2027 Match Schedule 7 January 2027 - 5 February 2027"):
            self.assert_deferred(self.run_review(), "pending")
        self.api.assert_not_called()

    def test_article_rescheduling_notice_without_full_schedule_pdf_rejected(self):
        fetch = fetch_map({aw._url(aw.HOME): f'<a href="{NEWS}">Important update</a>'.encode(),
                           aw._url(NEWS): TEXT.encode()})
        self.assert_deferred(self.run_review(fetcher=fetch), "pending")
        self.api.assert_not_called()

    def test_news_discovery_follows_at_most_three_allowlisted_relevant_articles(self):
        urls = [NEWS + f"-{i}" for i in range(5)]
        external = 'https://evil.example/en/national/afc_asian_cup.html/news/match-schedule'
        homepage = ''.join(f'<a href="{u}">match schedule</a>' for u in urls + [external])
        mapping = {aw._url(aw.HOME): homepage.encode()}
        mapping.update({aw._url(u): b"No PDF" for u in urls})
        fetch = fetch_map(mapping)
        self.assert_deferred(self.run_review(fetcher=fetch), "pending")
        self.assertEqual(fetch.call_count, 4)
        self.assertNotIn(aw._url(urls[3]), [c.args[0] for c in fetch.call_args_list])

    def test_new_schedule_pdf_can_be_discovered_in_unicode_news_ssr(self):
        source = ('<script>{"body":"\\u003Ca href=\\"' + NEW_PDF
                  + '\\"\\u003EMatch schedule\\u003C/a\\u003E"}</script>')
        fetch = fetch_map({aw._url(aw.HOME): f'<a href="{NEWS}">Important update</a>'.encode(),
                           aw._url(NEWS): source.encode(), aw._url(NEW_PDF): pdf_bytes()})
        self.assertTrue(self.run_review(fetcher=fetch)["settings"]["asian_cup_enabled"])
        self.assertIn("%E2%84%A2", fetch.call_args_list[1].args[0])

    def test_bad_or_partial_or_old_api_fixtures_rejected(self):
        for kind in ("old_january", "wrong_league", "wrong_season", "duplicate", "naive", "empty_team", "empty_stage", "missing_team_id", "unknown_team", "only50", "bool_id", "outside_window"):
            with self.subTest(kind=kind):
                self.state = {}
                data = fixtures()
                if kind == "old_january":
                    for f in data:
                        f["fixture"]["date"] = "2027-01-08T18:00:00+03:00"
                elif kind == "wrong_league": data[0]["league"]["id"] = 307
                elif kind == "wrong_season": data[0]["league"]["season"] = 2028
                elif kind == "duplicate": data[1]["fixture"]["id"] = data[0]["fixture"]["id"]
                elif kind == "naive": data[0]["fixture"]["date"] = "2027-12-24T18:00:00"
                elif kind == "empty_team": data[0]["teams"]["home"]["name"] = " "
                elif kind == "empty_stage": data[0]["league"]["round"] = ""
                elif kind == "missing_team_id": del data[0]["teams"]["home"]["id"]
                elif kind == "unknown_team": data[0]["teams"]["home"]["name"] = "TBD"
                elif kind == "only50": data.pop()
                elif kind == "bool_id": data[0]["fixture"]["id"] = True
                elif kind == "outside_window": data[0]["fixture"]["date"] = "2028-01-22T00:00:00+03:00"
                self.api.return_value = data
                self.assert_deferred(self.run_review(), "pending")

    def test_api_error_never_blocks_roshn(self):
        self.api.side_effect = RuntimeError("provider unavailable")
        self.assert_deferred(self.run_review(), "source_unavailable")

    def test_malicious_pdf_links_and_redirects_rejected(self):
        for url in ("http://assets.the-afc.com/2027_AFC_Asian_Cup/Match-Schedule.pdf",
                    "https://assets.the-afc.com.evil.example/2027_AFC_Asian_Cup/Match-Schedule.pdf",
                    "https://evil.example/2027_AFC_Asian_Cup/Match-Schedule.pdf",
                    "https://assets.the-afc.com/2027_AFC_Asian_Cup/%2e%2e/Match-Schedule.pdf",
                    "https://assets.the-afc.com/2027_AFC_Asian_Cup/Other.pdf",
                    "https://assets.the-afc.com/2023_AFC_Asian_Cup/Match-Schedule.pdf"):
            with self.subTest(url=url):
                self.state = {}
                fetch = fetch_map({aw._url(aw.HOME): f'<a href="{url}">Schedule</a>'.encode()})
                self.assert_deferred(self.run_review(fetcher=fetch), "pending")
                self.assertEqual(fetch.call_count, 1)
        self.state = {}
        fetch = fetch_map({aw._url(aw.HOME): f'<a href="{NEW_PDF}">Schedule</a>'.encode(),
                           aw._url(NEW_PDF): aw.FetchResult(pdf_bytes(), "https://evil.example/Match-Schedule.pdf")})
        self.assert_deferred(self.run_review(fetcher=fetch), "source_unavailable")
        self.api.assert_not_called()

    def test_default_transport_blocks_redirect_before_following(self):
        redirector = aw._OfficialRedirects("pdf")
        request = aw.Request(aw._url(NEW_PDF))
        with self.assertRaises(aw.ReviewBlocked):
            redirector.redirect_request(request, None, 302, "Found", {}, "https://evil.example/Match-Schedule.pdf")
        with self.assertRaises(aw.ReviewBlocked):
            redirector.redirect_request(request, None, 302, "Found", {}, aw._url(aw.KNOWN_STALE_URL))

    def test_no_fake_fifa_approval_or_channel_ticket_squad_claims(self):
        result = self.run_review()
        body = result["pages"][-1]["html"]
        self.assertIn("موافقة FIFA", body)
        self.assertIn("لم تُؤكد", body)
        self.assertIn("API-Football", body)
        self.assertIn("وليست نتيجة مطابقة كل صف", body)
        self.assertNotIn("تذاكر", body)
        self.assertNotIn("القنوات", body)
        self.assertNotIn("القائمة النهائية", body)
        self.assertEqual(result["settings"]["asian_cup_window"]["status"], aw.WINDOW_STATUS)
        self.assertEqual(len(result["pages"]), 2)  # no fake standings page

    def test_parser_failure_and_missing_dependency_are_safe(self):
        for reason in ("Official schedule PDF could not be parsed", "PDF validation unavailable: install pypdf in the workflow"):
            with self.subTest(reason=reason), patch.object(aw, "_pdf_text", side_effect=aw.ReviewBlocked(reason)):
                self.state = {}
                self.assert_deferred(self.run_review(), "pending")
                self.assertIn(reason, self.state["asia_watch"]["reason"])
        self.api.assert_not_called()

    def test_oversized_pdf_rejected_before_parsing(self):
        self.fetch = fetch_map({aw._url(aw.HOME): f'<a href="{NEW_PDF}">Schedule</a>'.encode(),
                                aw._url(NEW_PDF): b"%PDF-" + b"x" * aw.MAX_PDF_BYTES})
        self.assert_deferred(self.run_review(), "pending")
        self.api.assert_not_called()

    def test_html_escape_provider_names(self):
        data = fixtures()
        data[0]["teams"]["home"]["name"] = '<script>alert("x")</script>'
        self.api.return_value = data
        body = self.run_review()["pages"][-1]["html"]
        self.assertIn("&lt;script&gt;", body)
        self.assertNotIn("<script>", body)

    def test_compatibility_wrapper_exposes_status_metadata(self):
        with patch.object(aw, "_fetch", side_effect=OSError("offline")):
            result = aw.review(self.manifest, self.api)
        self.assertFalse(result["settings"]["asian_cup_enabled"])
        self.assertEqual(result["settings"]["asian_cup_review"]["status"], "source_unavailable")
        self.assertIn("checked_day", result["settings"]["asian_cup_review"])
        self.assertNotIn("snapshot", result["settings"]["asian_cup_review"])


class PDFTests(unittest.TestCase):
    def test_common_revised_date_formats(self):
        for first, last in (("23 December 2027", "21 January 2028"), ("23 Dec. 2027", "21 Jan. 2028"),
                            ("December 23, 2027", "January 21, 2028"), ("2027-12-23", "2028-01-21"),
                            ("23/12/2027", "21/01/2028"), ("12/23/2027", "01/21/2028"),
                            ("٢٣ ديسمبر ٢٠٢٧", "٢١ يناير ٢٠٢٨")):
            with self.subTest(first=first):
                self.assertTrue(aw._current_window("Asian Cup 2027 Match Schedule " + first + " - " + last))
        self.assertFalse(aw._current_window("Asian Cup 2027 Important update " + TEXT.split("Match Schedule ")[-1]))
        self.assertFalse(aw._current_window("Asian Cup 2027 Match Schedule 7 January 2027 - 5 February 2027"))
        self.assertFalse(aw._current_window("Asian Cup 2027 Match Schedule 23 December 2027"))
        self.assertFalse(aw._current_window(TEXT + " Old fixture: 7 January 2027"))

    def test_missing_pypdf_dependency(self):
        with patch.dict(sys.modules, {"pypdf": None}):
            with self.assertRaisesRegex(aw.ReviewBlocked, "install pypdf"):
                aw._pdf_text(pdf_bytes())

    def test_invalid_pdf_magic_rejected(self):
        with self.assertRaisesRegex(aw.ReviewBlocked, "not a PDF"):
            aw._pdf_text(b"<html>Match Schedule</html>")

    @unittest.skipUnless(importlib.util.find_spec("pypdf"), "Optional pypdf not installed")
    def test_real_pdf_text_extraction(self):
        self.assertTrue(aw._current_window(aw._pdf_text(pdf_bytes())))
        with self.assertRaisesRegex(aw.ReviewBlocked, "could not be parsed"):
            aw._pdf_text(b"%PDF-corrupt")


if __name__ == "__main__":
    unittest.main()
