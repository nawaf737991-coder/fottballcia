"""Offline timeout regressions: real helpers, mocked urllib; no provider/Blogger I/O."""
from contextlib import redirect_stderr, redirect_stdout
import inspect
import io
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
import urllib.error
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import sports_bot as sb


class GeminiGenerationTimeoutTests(unittest.TestCase):
    def setUp(self):
        transport = patch.object(sb.urllib.request, "urlopen",
                                 side_effect=AssertionError("No real network allowed"))
        self.urlopen = transport.start()
        self.addCleanup(transport.stop)

    def response(self, payload):
        self.urlopen.side_effect = None
        self.urlopen.return_value.__enter__.return_value.read.return_value = json.dumps(payload).encode("utf-8")

    def request(self, timeout):
        self.urlopen.assert_called_once()
        self.assertEqual(self.urlopen.call_args.kwargs, {"timeout": timeout})
        request, = self.urlopen.call_args.args
        return request

    def test_generation_uses_120_for_both_models_with_unchanged_payload_and_key_header(self):
        for model in ("gemini-3.5-flash-lite", "gemini-3.5-flash"):
            with self.subTest(model=model):
                self.urlopen.reset_mock()
                self.response({"candidates": [{"content": {"parts": [{"text": "نص "}, {"text": "اختباري"}]}}]})
                key = "offline-secret-key"
                self.assertEqual(sb._gemini_once(model, "offline prompt", 6000, key), "نص اختباري")
                request = self.request(120)
                self.assertEqual(request.full_url,
                                 f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent")
                self.assertNotIn(key, request.full_url)
                self.assertEqual(request.get_header("X-goog-api-key"), key)
                self.assertEqual(request.get_method(), "POST")
                self.assertEqual(request.get_header("Content-type"), "application/json")
                self.assertEqual(json.loads(request.data), {
                    "contents": [{"role": "user", "parts": [{"text": "offline prompt"}]}],
                    "generationConfig": {"maxOutputTokens": 12000, "temperature": 0.6},
                })

    def test_generation_preserves_minimum_output_token_budget(self):
        self.response({"candidates": [{"content": {"parts": [{"text": "ready"}]}}]})
        self.assertEqual(sb._gemini_once("gemini-3.5-flash-lite", "prompt", 900, "offline-key"), "ready")
        self.assertEqual(json.loads(self.request(120).data)["generationConfig"]["maxOutputTokens"], 4096)

    def test_public_default_call_shape_is_unchanged_including_explicit_none(self):
        url, headers, payload = "https://example.invalid/data", {"X-test": "value"}, {"test": True}
        for options in ({}, {"timeout": None}):
            with self.subTest(options=options), patch.object(sb, "_http", return_value={"ok": True}) as transport:
                self.assertEqual(sb.http(url, "POST", headers, payload, **options), {"ok": True})
                transport.assert_called_once_with(url, method="POST", headers=headers, data=payload)
        self.urlopen.assert_not_called()

    def test_explicit_timeout_is_forwarded_and_keyword_only(self):
        with patch.object(sb, "_http", return_value={}) as transport:
            sb.http("https://example.invalid/data", timeout=120)
        transport.assert_called_once_with("https://example.invalid/data", method="GET", headers=None,
                                          data=None, timeout=120)
        for helper, default in ((sb.http, None), (sb._http, 30)):
            with self.subTest(helper=helper.__name__):
                param = inspect.signature(helper).parameters["timeout"]
                self.assertEqual(param.kind, inspect.Parameter.KEYWORD_ONLY)
                self.assertEqual(param.default, default)

    def test_other_http_requests_still_use_30_even_on_gemini_hostname(self):
        urls = ("https://example.invalid/data", "https://feeds.bbci.co.uk/sport/football/rss.xml",
                "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent",
                "https://www.googleapis.com/blogger/v3/blogs/offline-blog/posts")
        for helper in (sb.http, sb._http):
            for url in urls:
                with self.subTest(helper=helper.__name__, url=url):
                    self.urlopen.reset_mock()
                    self.response({"ok": True})
                    self.assertEqual(helper(url), {"ok": True})
                    self.assertEqual(self.request(30).full_url, url)

    def test_api_football_keeps_30_and_existing_key_and_query(self):
        self.response({"response": [{"fixture": "offline"}]})
        with patch.dict(os.environ, {"API_FOOTBALL_KEY": "offline-football-key"}):
            self.assertEqual(sb.football("fixtures", date="2026-12-04"), [{"fixture": "offline"}])
        request = self.request(30)
        self.assertEqual(request.get_header("X-apisports-key"), "offline-football-key")
        self.assertEqual(parse_qs(urlsplit(request.full_url).query), {"date": ["2026-12-04"]})

    def test_anthropic_keeps_30_and_existing_payload(self):
        self.response({"content": [{"text": "offline answer"}]})
        with patch.dict(os.environ, {"GEMINI_API_KEY": "", "ANTHROPIC_API_KEY": "offline-anthropic-key"}):
            self.assertEqual(sb.claude("offline prompt", 6000), "offline answer")
        request = self.request(30)
        self.assertEqual(request.full_url, "https://api.anthropic.com/v1/messages")
        self.assertEqual(request.get_header("X-api-key"), "offline-anthropic-key")
        self.assertEqual(json.loads(request.data), {"model": sb.CLAUDE_MODEL, "max_tokens": 6000,
                                                  "messages": [{"role": "user", "content": "offline prompt"}]})

    def test_blogger_reads_and_existing_post_patch_keep_30(self):
        for method, path, payload in (("GET", "/posts", None),
                                      ("PATCH", "/posts/existing", {"title": "عنوان معدل"})):
            with self.subTest(method=method):
                self.urlopen.reset_mock()
                self.response({"id": "existing"})
                with patch.dict(os.environ, {"BLOGGER_BLOG_ID": "offline-blog"}), \
                        patch.object(sb, "blogger_token", return_value="offline-token"):
                    self.assertEqual(sb.blogger(path, method, payload), {"id": "existing"})
                request = self.request(30)
                self.assertEqual(request.get_method(), method)
                self.assertEqual(request.get_header("Authorization"), "Bearer offline-token")
                self.assertEqual(urlsplit(request.full_url).path, "/blogger/v3/blogs/offline-blog" + path)

    def test_oauth_refresh_keeps_30(self):
        self.response({"access_token": "offline-access-token"})
        with patch.dict(sb._token, {}, clear=True), patch.dict(os.environ, {
                "GOOGLE_CLIENT_ID": "offline-client", "GOOGLE_CLIENT_SECRET": "offline-secret",
                "GOOGLE_REFRESH_TOKEN": "offline-refresh"}):
            self.assertEqual(sb.blogger_token(), "offline-access-token")
        request = self.request(30)
        self.assertEqual(request.full_url, "https://oauth2.googleapis.com/token")
        self.assertEqual(parse_qs(request.data.decode())["grant_type"], ["refresh_token"])

    def test_http_errors_keep_status_and_redact_url_query_body_headers_and_key(self):
        key = "offline-sensitive-key"
        for status in (400, 403, 404, 429, 500, 503):
            with self.subTest(status=status):
                self.urlopen.reset_mock()
                remote_body = io.BytesIO(("private response " + key).encode())
                error = urllib.error.HTTPError(
                    "https://generativelanguage.googleapis.com/private?key=" + key,
                    status, "private reason " + key, {"x-secret": key}, remote_body)
                self.urlopen.side_effect = error
                output = io.StringIO()
                with redirect_stdout(output), redirect_stderr(output):
                    with self.assertRaises(sb.HTTPRequestError) as caught:
                        sb._gemini_once("gemini-3.5-flash-lite", "prompt", 6000, key)
                self.request(120)
                self.assertEqual(caught.exception.status_code, status)
                self.assertEqual(str(caught.exception), f"HTTP {status} من generativelanguage.googleapis.com")
                self.assertTrue(caught.exception.__suppress_context__)
                self.assertIsNone(caught.exception.__cause__)
                self.assertNotIn(key, str(caught.exception) + output.getvalue())
                self.assertEqual(remote_body.tell(), 0)

    def test_read_timeout_remains_an_error_not_an_empty_success_or_new_retry(self):
        self.response({})
        self.urlopen.return_value.__enter__.return_value.read.side_effect = TimeoutError("The read operation timed out")
        with patch.object(sb.time, "sleep") as sleep:
            with self.assertRaisesRegex(TimeoutError, "The read operation timed out"):
                sb._gemini_once("gemini-3.5-flash-lite", "prompt", 6000, "offline-key")
        self.request(120)
        sleep.assert_not_called()

    def test_timeout_keyword_cannot_bypass_blogger_guard_before_transport(self):
        short_article = {"title": "تحليل رياضي موثق", "labels": ["أخبار", "تحليل", "كرة القدم"],
                         "content": "<h2>سياق التحليل</h2><p>نص قصير لا يستوفي السياسة.</p>"}
        operations = (("/posts/", "POST", short_article),
                      ("/posts/existing/publish", "POST", None),
                      ("/posts/existing/revert", "POST", None),
                      ("/posts/existing", "DELETE", None))
        for host in ("www.googleapis.com", "blogger.googleapis.com"):
            for path, method, payload in operations:
                with self.subTest(host=host, path=path), \
                        patch.dict(os.environ, {"BLOGGER_BLOG_ID": "offline-blog"}), \
                        patch.object(sb, "blogger_token") as token, \
                        patch.object(sb, "_http") as transport, \
                        patch.object(sb, "_blogger_request") as blogger_transport:
                    with self.assertRaises(sb.editorial.PolicyError):
                        sb.http(f"https://{host}/blogger/v3/blogs/offline-blog{path}?isDraft=false",
                                method=method, data=payload, timeout=120)
                    token.assert_not_called()
                    transport.assert_not_called()
                    blogger_transport.assert_not_called()
        self.urlopen.assert_not_called()

    def test_public_blogger_timeout_is_not_forwarded_to_query_or_transport(self):
        self.response({"id": "existing"})
        with patch.dict(os.environ, {"BLOGGER_BLOG_ID": "offline-blog"}), \
                patch.object(sb, "blogger_token", return_value="offline-token"):
            self.assertEqual(sb.http(
                "https://www.googleapis.com/blogger/v3/blogs/offline-blog/posts/existing",
                method="PATCH", data={"title": "عنوان معدل"}, timeout=120), {"id": "existing"})
        request = self.request(30)
        self.assertNotIn("timeout", parse_qs(urlsplit(request.full_url).query))


if __name__ == "__main__":
    unittest.main()
