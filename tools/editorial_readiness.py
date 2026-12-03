#!/usr/bin/env python3
"""Read-only Blogger readiness. Never inserts, edits, or reconciles unknown dates.

The canonical sports_bot.editorial_budget() runs unchanged against a temporary
copy of the exact ledger. Its ordinary marker recovery is diagnostic only: the
canonical file is not modified, and this command never opens a publishing gate.
Only GET /posts is allowed at the transport boundary (OAuth token refresh may
POST to Google's token endpoint). Artifacts contain metadata, not post bodies,
titles, OAuth values, or remote exception text.
"""
from __future__ import annotations

import argparse
import copy
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
import editorial_policy as ep
import sports_bot as sb

LEDGER = Path("data/editorial_draft_ledger.json")
STATUSES = ("live", "draft", "scheduled")


class Inventory:
    """Observe the guard's real all-status pagination, without altering responses."""

    def __init__(self, transport):
        self.transport = transport
        self.posts = {}
        self.statuses = {status: {"pages": 0, "items": 0, "complete": False} for status in STATUSES}

    def request(self, path, method="GET", data=None, **params):
        if path != "/posts" or method.upper() != "GET" or data is not None:
            raise ep.PolicyError("Readiness permits only GET /posts; mutation refused")
        status = params.get("status")
        if status not in STATUSES or params.get("view") != "ADMIN":
            raise ep.PolicyError("Readiness requires authenticated all-status ADMIN inventory")
        page = self.transport(path, method="GET", **params)
        record = self.statuses[status]
        record["pages"] += 1
        if isinstance(page, dict) and "error" not in page and isinstance(page.get("items", []), list):
            items = page.get("items", [])
            record["items"] += len(items)
            for post in items:
                if not isinstance(post, dict) or not post.get("id"):
                    return page  # The central guard rejects this response.
                detached = dict(post)
                detached.setdefault("status", status.upper())
                self.posts[str(post["id"])] = detached
            record["complete"] = not bool(page.get("nextPageToken"))
        return page

    @property
    def complete(self):
        return all(record["complete"] for record in self.statuses.values())


def _describe(posts, ledger, instant):
    """Classify exact evidence only; updated, ID order and age guesses are ignored."""
    by_id = {str(e["post_id"]): e for e in ledger["entries"] if e.get("post_id")}
    result, known, unknown = [], [], []
    for post in sorted(posts, key=lambda item: str(item["id"])):
        post_id = str(post["id"])
        row = {"id": post_id, "status": post.get("status"), "published": post.get("published"),
               "updated": post.get("updated"), "creation_evidence": None}
        try:
            marker = ep._marker(post)
        except ep.PolicyError:
            row["creation_evidence"] = "invalid_editorial_marker"
            result.append(row)
            known.append(post)  # _snapshot must still fail, never ignore a malformed marker.
            continue
        if marker:
            row["creation_evidence"] = "editorial_marker"
        elif post_id in by_id:
            row["creation_evidence"] = "ledger"
        else:
            try:
                published = ep._stamp(post.get("published"))
            except (ValueError, TypeError):
                row["creation_evidence"] = ("unknown_missing_published" if not post.get("published")
                                            else "unknown_invalid_published")
            else:
                if published > instant:
                    row["creation_evidence"] = "unknown_future_published"
                elif ep.riyadh_day(published) == ep.riyadh_day(instant):
                    row["creation_evidence"] = "published_today_conservative_bound"
                else:
                    row["creation_evidence"] = "historical_published_bound"
        if row["creation_evidence"].startswith("unknown_"):
            unknown.append(row)
        else:
            known.append(post)
        result.append(row)
    return result, known, unknown


def inspect(*, source_root=ROOT):
    """Return readiness metadata, retaining the authoritative fail-closed result."""
    instant = ep._now()
    report = {
        "schema_version": 1, "checked_at": instant.isoformat(), "riyadh_day": ep.riyadh_day(instant),
        "blogger_read_only": True, "canonical_ledger_modified": False,
        "advisory_only": True, "ledger_view": "isolated_budget_snapshot",
        "ledger_path": LEDGER.as_posix(), "ledger_present": (Path(source_root) / LEDGER).is_file(),
        "status": "blocked_reconciliation", "ready": False,
        "used": None, "remaining": 0, "limit": 3, "known_used_lower_bound": None,
        "blocking_reasons": [], "budget_error": None, "inventory_error": None,
        "inventory_complete": False, "statuses": {}, "post_count": 0,
        "unknown_creation_count": None, "unknown_creation_posts": [], "posts": [],
        "unresolved_reservations": [], "updated_used_as_creation": False,
    }
    # Keep credentials out of reports and exception messages, even when invalid.
    transport = sb._blogger_request
    inventory = Inventory(transport)
    with tempfile.TemporaryDirectory(prefix="editorial-readiness-") as temporary:
        isolated_root = Path(temporary)
        isolated_ledger = isolated_root / LEDGER
        isolated_ledger.parent.mkdir(parents=True)
        if report["ledger_present"]:
            shutil.copyfile(Path(source_root) / LEDGER, isolated_ledger)
        # Only relocate ledger I/O. POLICY_PATH and all guard rules are unchanged.
        with patch.object(ep, "ROOT", isolated_root), patch.object(sb, "_blogger_request", inventory.request):
            budget = None
            try:
                budget = sb.editorial_budget()
            except Exception as error:
                report["budget_error"] = (str(error) if isinstance(error, ep.PolicyError)
                                          else type(error).__name__)
            # Corrupt ledger/early GET failure must not prevent a full diagnostic
            # inventory attempt. A later successful GET never clears budget_error.
            if not inventory.complete:
                inventory = Inventory(transport)
                try:
                    ep._all_posts(lambda **params: inventory.request("/posts", **params))
                except Exception as error:
                    report["inventory_error"] = (str(error) if isinstance(error, ep.PolicyError)
                                                 else type(error).__name__)
            report["statuses"] = inventory.statuses
            report["inventory_complete"] = inventory.complete and report["inventory_error"] is None
            report["post_count"] = len(inventory.posts)
            try:
                ledger = ep._read_ledger(isolated_ledger, sb.env("BLOGGER_BLOG_ID"))
                rows, known, unknown = _describe(list(inventory.posts.values()), ledger, instant)
                report["posts"] = rows
                report["unknown_creation_posts"] = unknown
                if report["inventory_complete"]:
                    report["unknown_creation_count"] = len(unknown)
                    # A lower bound is information, NOT permission. Unknown posts
                    # stay blocked; never derive positive remaining from this.
                    try:
                        lower = ep._snapshot(copy.deepcopy(ledger), known, instant)
                        report["known_used_lower_bound"] = lower["used"]
                    except ep.PolicyError:
                        pass
                report["unresolved_reservations"] = [
                    {key: entry.get(key) for key in ("reservation_id", "state", "reserved_at", "post_id")}
                    for entry in ledger["entries"] if entry["state"] in {"reserved", "ambiguous"}
                ]
            except Exception:
                # Never print malformed ledger content or raw remote responses.
                report["blocking_reasons"].append("ledger_or_evidence_invalid")
            if budget is not None and report["inventory_complete"]:
                report.update(used=budget["used"], remaining=budget["remaining"], limit=budget["limit"])
                report["ready"] = budget["remaining"] > 0
                report["status"] = "ready" if report["ready"] else "cap_used"
            else:
                if not report["inventory_complete"]:
                    report["blocking_reasons"].append("incomplete_inventory")
                if report["unknown_creation_count"]:
                    report["status"] = "blocked_unknown_creation_dates"
                    report["blocking_reasons"].append("unknown_creation_dates")
                else:
                    report["blocking_reasons"].append("reconciliation_failed")
            if (report["used"] is not None and report["used"] >= report["limit"]) or (
                report["known_used_lower_bound"] is not None and report["known_used_lower_bound"] >= report["limit"]
            ):
                report["blocking_reasons"].append("daily_cap_used")
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("artifacts/editorial-readiness/readiness.json"))
    args = parser.parse_args(argv)
    try:
        report = inspect()
    except Exception as error:
        report = {"schema_version": 1, "status": "diagnostic_error", "ready": False,
                  "blogger_read_only": True, "used": None, "remaining": 0,
                  "blocking_reasons": ["diagnostic_failed"], "error_type": type(error).__name__}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    summary = {key: report.get(key) for key in ("status", "ready", "used", "remaining", "known_used_lower_bound",
                                               "unknown_creation_count", "inventory_complete", "blocking_reasons")}
    print(json.dumps(summary, ensure_ascii=False))
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as handle:
            handle.write("## Editorial readiness (Blogger GET only)\n\n```json\n" +
                         json.dumps(summary, indent=2) + "\n```\n\nNo Posts were written. Unknown dates require manual evidence; no timestamps were guessed.\n")
    # Holds are a successful diagnostic, not authorisation to create. Operational
    # failures remain nonzero; the workflow always uploads the JSON either way.
    return 1 if report["status"] in {"diagnostic_error", "blocked_reconciliation"} else 0


if __name__ == "__main__":
    raise SystemExit(main())
