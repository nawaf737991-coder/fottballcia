#!/usr/bin/env python3
"""photo-v1: one photo-first gateway for articles, drafts and fixture pages.

A factual subject -> verified Commons photo -> known club logos -> navy fallback.
Rendering never uses cover.py (the legacy green/TikTok helpers). Each URL carries
its own metadata; no mutable 'last credit' is shared between articles.
"""
import copy
import html
import io
import json
import os
import re
import tempfile
import warnings

from PIL import Image, ImageOps
import photos
from photo_context import person_context, photo_matches_context

POLICY_VERSION = "photo-v1"
SIZE = (1200, 675)


class ArticleImage(str):
    def __new__(cls, url, metadata, credit_html=""):
        value = super().__new__(cls, url)
        value.photo_metadata = copy.deepcopy(metadata)
        value.photo_credit = credit_html
        return value


def _strings(value, limit=2):
    if not isinstance(value, (list, tuple)):
        return []
    return list(dict.fromkeys(t for x in value if (t := photos._title(x))))[:limit]


def candidates(data, fixture=None):
    """Do not infer clubs, venues or a famous player who is absent from the source."""
    out = []
    def eligible(name):
        return bool(photos._title(name) and not re.search(
            r"\b(?:women|woman|female|girls|ladies)\b|نسائ|سيدات", name, re.I))
    def add(kind, name, reason):
        name = photos._title(name)
        if eligible(name) and not any(kind == k and photos._norm(name) == photos._norm(n) for k, n, _ in out):
            out.append((kind, name, reason))
    teams = []
    if fixture:
        events = fixture.get("events") or []
        people = []
        for e in events:
            if e.get("type") == "Goal":
                people.append((e.get("player") or {}).get("name"))
        for e in events:
            if e.get("type") != "Goal":
                people.append((e.get("player") or {}).get("name"))
        people = _strings(people, limit=8)
        source_people = list(people)
        for lineup in fixture.get("lineups") or []:
            source_people += [(p.get("player") or {}).get("name") for p in lineup.get("startXI") or []]
            source_people += [(lineup.get("coach") or {}).get("name")]
        for key in ("star_en", "photo_subject_en"):
            requested = photos._title(data.get(key))
            if requested and any(photos._norm(requested) == photos._norm(p) for p in source_people if p):
                add("person", requested, "fixture-person")
        for person in people[:4]:
            add("person", person, "fixture-event")
        for side in ("home", "away"):
            team = (fixture.get("teams") or {}).get(side) or {}
            if eligible(team.get("name")):
                teams.append({"name": team["name"], "logo": team.get("logo")})
                add("club", team["name"], "fixture-team")
        add("venue", ((fixture.get("fixture") or {}).get("venue") or {}).get("name"), "fixture-venue")
        add("competition", (fixture.get("league") or {}).get("name"), "fixture-league")
    else:
        add("person", data.get("photo_subject_en"), "article-person")
        for name in _strings(data.get("teams_en")):
            if eligible(name):
                teams.append({"name": name})
            add("club", name, "article-team")
        add("venue", data.get("venue_en"), "article-explicit-venue")
        add("competition", data.get("competition_en"), "article-explicit-competition")
    return out, teams


def _open(data):
    if not isinstance(data, bytes) or len(data) > photos.MAX_BYTES:
        raise ValueError("Invalid photo bytes")
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        with Image.open(io.BytesIO(data)) as source:
            if source.format not in ("JPEG", "PNG", "WEBP") or source.width * source.height > 24_000_000:
                raise ValueError("Unsupported/oversized raster")
            if source.width < 80 or source.height < 80:
                raise ValueError("Image too small")
            source.load()
            return ImageOps.exif_transpose(source).convert("RGBA")


def render_plain(path, photo_bytes):
    """Preserve the complete photo and faces; no title, brand, AI, crop or overlays."""
    source = _open(photo_bytes)
    if source.width < 300 or source.height < 200:
        raise ValueError("Photo too small")
    photo = ImageOps.contain(source, SIZE, Image.Resampling.LANCZOS)
    canvas = Image.new("RGB", SIZE, "#10253d")
    canvas.paste(photo, ((SIZE[0] - photo.width) // 2, (SIZE[1] - photo.height) // 2), photo)
    _save(canvas, path)


def render_logos(path, items):
    """Actual source logos only, on neutral navy; not the legacy green template."""
    canvas = Image.new("RGB", SIZE, "#10253d")
    count = len(items)
    if count not in (1, 2):
        raise ValueError("One or two verified logos required")
    for i, item in enumerate(items):
        logo = ImageOps.contain(_open(item["bytes"]), (390, 390), Image.Resampling.LANCZOS)
        center = SIZE[0] // 2 if count == 1 else (SIZE[0] * (3 if i == 0 else 1)) // 4
        canvas.paste(logo, (center - logo.width // 2, (SIZE[1] - logo.height) // 2), logo)
    _save(canvas, path)


def _save(image, path):
    image.save(path, "JPEG", quality=82, optimize=True, progressive=True)


def _render_atomic(path, renderer, payload):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".photo-v1-", dir=os.path.dirname(path)) as tmp:
        rendered = os.path.join(tmp, "cover.jpg")
        renderer(rendered, payload)
        with Image.open(rendered) as result:
            if result.format != "JPEG" or result.size != SIZE:
                raise ValueError("Article photo must be 1200x675 JPEG")
            result.verify()
        with Image.open(rendered) as result:
            result.load()
        if os.path.getsize(rendered) > 600_000:
            raise ValueError("Article photo exceeds lightweight size limit")
        os.replace(rendered, path)


def _credit(photo):
    esc = html.escape
    return (f'صورة توضيحية للموضوع، وليست توثيقًا للحدث الحالي. الصورة: {esc(photo["credit"])} · <a href="{esc(photo["page"])}" '
            f'rel="nofollow noopener" target="_blank">ويكيميديا كومنز — {esc(photo["subject"])}</a> · '
            f'<a href="{esc(photo["license_url"])}" rel="license noopener" target="_blank">'
            f'{esc(photo["license"])}</a> · أعيد تحجيم الصورة ضمن إطار دون قص أو كتابة فوقها.')


def _verified(photo, kind):
    if not isinstance(photo, dict) or photo.get("verified") is not True or photo.get("kind") != kind:
        return False
    return bool(photos.source_url_allowed(photo.get("page"))
                and photos.image_url_allowed(photo.get("image_url"))
                and photos._title(photo.get("subject")) and photo.get("credit")
                and photos.free_license({"LicenseShortName": {"value": photo.get("license")},
                                         "LicenseUrl": {"value": photo.get("license_url")},
                                         "License": {"value": "pd" if photo.get("license") == "Public domain" else ""},
                                         "Copyrighted": {"value": "false" if photo.get("license") == "Public domain" else ""}}))


def _record_sidecar(path, metadata):
    """Best effort only: an audit disk error must not cancel an available cover."""
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=os.path.dirname(path),
                                         prefix=".photo-audit-", delete=False) as out:
            tmp = out.name
            json.dump(metadata, out, ensure_ascii=False, indent=2)
            out.write("\n")
        os.replace(tmp, os.path.splitext(path)[0] + ".photo.json")
    except OSError as error:
        if "tmp" in locals() and os.path.exists(tmp):
            os.unlink(tmp)
        print("تعذر حفظ سجل الصورة:", type(error).__name__, flush=True)


def select_image(data, name, *, root, image_base, navy_fallback, fixture=None):
    """Return (URL-with-private-metadata, matching credit), never mixed global state.

    `name` MUST carry photo-v1. `navy_fallback()` uses its own navy filename.
    Attempts are available on the result, in HTML, stdout and a .photo.json sidecar.
    No match/teams/standings request is made here, and no existing post is changed.
    """
    if POLICY_VERSION not in os.path.basename(name) or os.path.isabs(name) or ".." in name.split(os.sep):
        raise ValueError("A safe versioned photo-v1 filename is required")
    attempts = []
    topics, teams = candidates(data or {}, fixture=fixture)
    path = os.path.join(root, "img", name)
    for kind, subject, reason in topics:
        attempt = {"provider": "wikipedia-commons", "kind": kind, "subject": subject, "basis": reason}
        attempts.append(attempt)
        detail = []
        try:
            context = person_context(data or {}, fixture, subject) if kind == "person" else None
            if kind == "person" and not context:
                attempt.update(status="miss", reason="unknown-person-kit-context")
                continue
            kwargs = {"context": context} if kind == "person" else {}
            photo = photos.wiki_photo(subject, expected_kind=kind, audit=detail, **kwargs)
            if detail:
                attempt["verification"] = detail
            if not _verified(photo, kind):
                attempt.update(status="miss", reason=(detail[-1].get("reason") if detail else "no-verified-photo"))
                continue
            if kind == "person" and not photo_matches_context(photo, context):
                attempt.update(status="miss", reason="unverified-or-conflicting-kit-context")
                continue
            _render_atomic(path, render_plain, photo["bytes"])
            attempt["status"] = "selected"
            metadata = {"policy": POLICY_VERSION, "kind": "photo", "subject_kind": kind,
                        "subject": photo["subject"], "source": photo["page"], "credit": photo["credit"],
                        "license": photo["license"], "license_url": photo["license_url"],
                        "image_url": photo["image_url"], "attempts": attempts,
                        "file_title": photo.get("file_title", ""),
                        "source_description": photo.get("source_description", ""),
                        "kit_context": sorted(context) if context else []}
            _record_sidecar(path, metadata)
            credit = _credit(photo)
            return ArticleImage(image_base + name, metadata, credit), credit
        except Exception as error:
            attempt.update(status="miss", reason="lookup-or-render-failed:" + type(error).__name__)
    logos = []
    for team in teams:
        attempt = {"provider": "api-football-known-logo", "kind": "logo", "subject": team["name"]}
        attempts.append(attempt)
        try:
            url = team.get("logo")
            if not photos.image_url_allowed(url, logos=True):
                url = photos.team_logo(team["name"])  # local exact-name only; zero added API calls
            raw = photos.logo_bytes(url) if url else None
            if raw:
                _open(raw)  # Reject a corrupt first logo and continue to the other team.
                logos.append({"bytes": raw, "source": url, "subject": team["name"]})
                attempt.update(status="available", source=url)
            else:
                attempt.update(status="miss", reason="no-known-or-downloadable-logo")
        except Exception as error:
            attempt.update(status="miss", reason="logo-failed:" + type(error).__name__)
    if logos:
        try:
            _render_atomic(path, render_logos, logos)
            sources = [{k: v for k, v in logo.items() if k != "bytes"} for logo in logos]
            metadata = {"policy": POLICY_VERSION, "kind": "teams", "subjects": sources,
                        "license": "club-trademarks-not-cc", "attempts": attempts}
            esc = html.escape
            credit = "الشعارات: " + "، ".join(
                f'<a href="{esc(x["source"])}" rel="nofollow noopener" target="_blank">{esc(x["subject"])}</a>'
                for x in sources) + " عبر بيانات API-Football؛ علامات الأندية مملوكة لأصحابها وليست صورًا برخصة المشاع الإبداعي."
            _record_sidecar(path, metadata)
            return ArticleImage(image_base + name, metadata, credit), credit
        except Exception as error:
            attempts.append({"provider": "logo-render", "status": "miss", "reason": type(error).__name__})
    if not attempts:
        attempts.append({"provider": "subject-check", "status": "miss", "reason": "no-explicit-grounded-subject"})
    metadata = {"policy": POLICY_VERSION, "kind": "navy", "attempts": attempts,
                "fallback_reason": "no-suitable-verified-photo-or-known-logo"}
    print("photo-v1 fallback:", json.dumps(metadata, ensure_ascii=False), flush=True)
    image = navy_fallback()
    if not image:
        raise RuntimeError("تعذر إنشاء الغلاف الكحلي البديل؛ أُلغي النشر")
    metadata["selected_url"] = str(image)
    _record_sidecar(path, metadata)
    return ArticleImage(image, metadata), ""
