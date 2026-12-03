#!/usr/bin/env python3
"""Read-only Blogger readiness. Never inserts, edits, or reconciles unknown dates.

The canonical sports_bot.editorial_budget() runs unchanged for each article kind
against a temporary copy of the exact ledger and one cached all-status inventory.
Its ordinary marker recovery is diagnostic only: the canonical file is not
modified, and this command never opens a publishing gate. Top-level readiness is
for standard drafts; quota-exempt kinds have separate advisory results. Only GET
/posts is allowed at the transport boundary (OAuth token refresh may POST to
Google's token endpoint). Artifacts contain metadata, not post bodies, titles,
OAuth values, or remote exception text. Exempt remaining quota is JSON null, never
Infinity; quota_exempt distinguishes it from a finite standard budget.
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
    """Observe real pagination once; replay detached responses for other kinds.

    Failed requests are cached too: category diagnostics never retry real network
    requests or reinterpret a later response as a successful initial inventory.
    """

    def __init__(self, transport):
        self.transport = transport
        self.posts = {}
        self.statuses = {status: {"pages": 0, "items": 0, "complete": False} for status in STATUSES}
        self._pages = {}
        self._errors = {}

    def request(self, path, method="GET", data=None, **params):
        if path != "/posts" or method.upper() != "GET" or data is not None:
            raise ep.PolicyError("Readiness permits only GET /posts; mutation refused")
        status = params.get("status")
        if status not in STATUSES or params.get("view") != "ADMIN":
            raise ep.PolicyError("Readiness requires authenticated all-status ADMIN inventory")
        key = json.dumps(params, sort_keys=True, allow_nan=False)
        if key in self._errors:
            raise self._errors[key]
        if key in self._pages:
            return copy.deepcopy(self._pages[key])
        try:
            page = self.transport(path, method="GET", **params)
        except Exception as error:
            self._errors[key] = error
            raise
        self._pages[key] = copy.deepcopy(page)
        record = self.statuses[status]
        record["pages"] += 1
        if isinstance(page, dict) and "error" not in page and isinstance(page.get("items", []), list):
            items = page.get("items", [])
            record["items"] += len(items)
            for post in items:
                if not isinstance(post, dict) or not post.get("id"):
                    return page  # The central guard rejects this response.
                detached = copy.deepcopy(post)
                detached.setdefault("status", status.upper())
                self.posts[str(post["id"])] = detached
            record["complete"] = not bool(page.get("nextPageToken"))
        return page

    @property
    def complete(self):
        return all(record["complete"] for record in self.statuses.values())


def _timestamp_metadata(value):
    """Do not echo arbitrary invalid timestamp fields from remote metadata."""
    try:
        return ep._stamp(value).isoformat()
    except (ValueError, TypeError):
        return None


def _describe(posts, ledger, instant):
    """Classify exact evidence only; updated, ID order and age guesses are ignored."""
    by_id = {str(e["post_id"]): e for e in ledger["entries"] if e.get("post_id")}
    result, known, unknown = [], [], []
    for post in sorted(posts, key=lambda item: str(item["id"])):
        post_id = str(post["id"])
        status = post.get("status")
        row = {"id": post_id, "status": status if status in ("LIVE", "DRAFT", "SCHEDULED") else None,
               "published": _timestamp_metadata(post.get("published")),
               "updated": _timestamp_metadata(post.get("updated")), "creation_evidence": None}
        try:
            marker = ep._marker(post)
        except ep.PolicyError:
            row["creation_evidence"] = "invalid_editorial_marker"
            result.append(row)
            known.append(post)  # _snapshot must still fail, never ignore a malformed marker.
            continue
        evidence = marker or by_id.get(post_id, {})
        row["article_kind"] = ep._record_kind(evidence)
        row["quota_exempt"] = row["article_kind"] in ep.QUOTA_EXEMPT_KINDS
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


def _category_report(article_kind):
    exempt = article_kind in ep.QUOTA_EXEMPT_KINDS
    return {"article_kind": article_kind, "quota_exempt": exempt,
            "status": "blocked_reconciliation", "ready": False,
            "used": None, "remaining": None if exempt else 0, "limit": None if exempt else 10,
            "quota_exempt_used": None, "blocking_reasons": [], "audit_reasons": [],
            "budget_error": None}


def inspect(*, source_root=ROOT):
    """Return advisory quota/reconciliation metadata, not article validation."""
    instant = ep._now()
    report = {
        "schema_version": 2, "checked_at": instant.isoformat(), "riyadh_day": ep.riyadh_day(instant),
        "blogger_read_only": True, "canonical_ledger_modified": False,
        "advisory_only": True, "ledger_view": "isolated_budget_snapshot",
        "new_post_status": "DRAFT", "readiness_scope": "quota_reconciliation_only",
        "ledger_path": LEDGER.as_posix(), "ledger_present": (Path(source_root) / LEDGER).is_file(),
        "known_used_lower_bound": None, "inventory_error": None,
        "inventory_complete": False, "statuses": {}, "post_count": 0,
        "unknown_creation_count": None, "unknown_creation_posts": [], "posts": [],
        "unresolved_reservations": [], "updated_used_as_creation": False,
        "categories": {kind: _category_report(kind) for kind in ep.ARTICLE_KINDS},
    }
    # Keep credentials out of reports and exception messages, even when invalid.
    inventory = Inventory(sb._blogger_request)
    with tempfile.TemporaryDirectory(prefix="editorial-readiness-") as temporary:
        isolated_root = Path(temporary)
        isolated_ledger = isolated_root / LEDGER
        isolated_ledger.parent.mkdir(parents=True)
        if report["ledger_present"]:
            shutil.copyfile(Path(source_root) / LEDGER, isolated_ledger)
        # Only relocate ledger I/O. POLICY_PATH and all guard rules are unchanged.
        with patch.object(ep, "ROOT", isolated_root), patch.object(sb, "_blogger_request", inventory.request):
            budgets = {}
            for kind, category in report["categories"].items():
                try:
                    # The legacy top-level result is still the canonical default.
                    budgets[kind] = (sb.editorial_budget() if kind == "standard"
                                     else sb.editorial_budget(article_kind=kind))
                except Exception as error:
                    category["budget_error"] = type(error).__name__
            # Corrupt ledger/early failure must not prevent a diagnostic inventory
            # attempt. Cached errors/responses avoid retries and inconsistent reads.
            if not inventory.complete:
                try:
                    ep._all_posts(lambda **params: inventory.request("/posts", **params))
                except Exception as error:
                    report["inventory_error"] = type(error).__name__
            report["statuses"] = inventory.statuses
            report["inventory_complete"] = inventory.complete and report["inventory_error"] is None
            report["post_count"] = len(inventory.posts)
            evidence_valid = False
            try:
                ledger = ep._read_ledger(isolated_ledger, sb.env("BLOGGER_BLOG_ID"))
                rows, known, unknown = _describe(list(inventory.posts.values()), ledger, instant)
                report["posts"] = rows
                report["unknown_creation_posts"] = unknown
                if report["inventory_complete"]:
                    report["unknown_creation_count"] = len(unknown)
                    # A lower bound is information, NOT permission for standard
                    # drafts. Never derive their positive remaining from this.
                    try:
                        lower = ep._snapshot(copy.deepcopy(ledger), known, instant)
                        report["known_used_lower_bound"] = lower["used"]
                    except ep.PolicyError:
                        pass
                report["unresolved_reservations"] = [
                    {"reservation_id": str(entry["reservation_id"]), "state": entry["state"],
                     "reserved_at": _timestamp_metadata(entry["reserved_at"]),
                     "post_id": str(entry["post_id"]) if entry.get("post_id") else None,
                     "article_kind": ep._record_kind(entry)}
                    for entry in ledger["entries"] if entry["state"] in {"reserved", "ambiguous"}
                ]
                evidence_valid = True
            except Exception:
                pass  # Never print malformed ledger content or raw remote responses.
            for kind, category in report["categories"].items():
                budget = budgets.get(kind)
                exempt = category["quota_exempt"]
                reasons = category["blocking_reasons"]
                if not evidence_valid:
                    reasons.append("ledger_or_evidence_invalid")
                if budget is not None and report["inventory_complete"] and evidence_valid:
                    category.update(used=budget["used"],
                                    remaining=None if exempt else budget["remaining"],
                                    limit=budget["limit"], quota_exempt_used=budget["quota_exempt_used"])
                    category["ready"] = budget["remaining"] > 0
                    category["status"] = "ready" if category["ready"] else "cap_used"
                else:
                    if not report["inventory_complete"]:
                        reasons.append("incomplete_inventory")
                    if report["unknown_creation_count"] and not exempt:
                        category["status"] = "blocked_unknown_creation_dates"
                        reasons.append("unknown_creation_dates")
                    else:
                        reasons.append("reconciliation_failed")
                if report["unknown_creation_count"] and exempt:
                    category["audit_reasons"].append("unknown_creation_dates")
                if not exempt and any(value is not None and value >= category["limit"] for value in
                                      (category["used"], report["known_used_lower_bound"])):
                    reasons.append("daily_cap_used")
    # Backward-compatible standard view; important readiness is never conflated
    # with the standard cap/unknown-date hold.
    report.update(copy.deepcopy(report["categories"]["standard"]))
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("artifacts/editorial-readiness/readiness.json"))
    args = parser.parse_args(argv)
    try:
        report = inspect()
        encoded = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
    except Exception as error:
        report = {"schema_version": 2, "status": "diagnostic_error", "ready": False,
                  "blogger_read_only": True, "used": None, "remaining": 0,
                  "blocking_reasons": ["diagnostic_failed"], "error_type": type(error).__name__}
        encoded = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(encoded + "\n", encoding="utf-8")
    summary = {key: report.get(key) for key in ("status", "ready", "used", "remaining", "limit",
                                               "quota_exempt", "known_used_lower_bound",
                                               "unknown_creation_count", "inventory_complete", "blocking_reasons")}
    summary["categories"] = report.get("categories", {})
    print(json.dumps(summary, ensure_ascii=False, allow_nan=False))
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as handle:
            handle.write("## Editorial readiness (Blogger GET only)\n\n```json\n" +
                         json.dumps(summary, indent=2, allow_nan=False) +
                         "\n```\n\nNo Posts were written. Unknown dates require manual evidence for standard drafts; "
                         "important categories audit them without a quota hold. All results are advisory; "
                         "article validation and insert-time safeguards still apply.\n")
    # Holds are a successful diagnostic, not authorisation to create. Operational
    # failures remain nonzero; the workflow always uploads the JSON either way.
    return 1 if report["status"] in {"diagnostic_error", "blocked_reconciliation"} else 0


if __name__ == "__main__":
    raise SystemExit(main())
