"""Fact-only report headlines; no model calls or assumptions about performance."""

FINISHED = {"FT", "AET", "PEN"}


def _valid_goals(goals):
    return all(isinstance(goals.get(side), int) and not isinstance(goals[side], bool)
               and goals[side] >= 0 for side in ("home", "away"))


def report_title(fixture, home_ar, away_ar, league_ar, state=None):
    """Rotate factual, score-free headlines by fixture ID/status and saved state.

    A shootout winner is named only when official penalty scores establish it.
    Extra time alone never implies qualification, a comeback, or dominance.
    """
    fix = fixture.get("fixture") or {}
    status = (fix.get("status") or {}).get("short")
    goals = fixture.get("goals") or {}
    if status not in FINISHED or not _valid_goals(goals):
        raise ValueError("لا عنوان لتقرير قبل النهاية الرسمية واكتمال الأهداف")
    home, away = home_ar.strip(), away_ar.strip()
    league = league_ar.strip()
    if not all((home, away, league)):
        raise ValueError("أسماء الفريقين والبطولة مطلوبة للعنوان")

    gh, ga = goals["home"], goals["away"]
    after = " بعد وقت إضافي" if status == "AET" else ""
    if status == "PEN":
        penalties = (fixture.get("score") or {}).get("penalty") or {}
        if _valid_goals(penalties) and penalties["home"] != penalties["away"]:
            winner, loser = ((home, away) if penalties["home"] > penalties["away"] else (away, home))
            titles = [
                f"{winner} يتفوق على {loser} بركلات الترجيح في {league}",
                f"ركلات الترجيح تمنح {winner} الفوز على {loser} في {league}",
                f"{winner} يحسم مواجهة {loser} بركلات الترجيح في {league}",
                f"مواجهة {home} و{away} تنتهي بفوز {winner} بركلات الترجيح في {league}",
            ]
        else:
            titles = [
                f"ركلات الترجيح في ختام مواجهة {home} و{away} في {league}",
                f"{home} و{away} يخوضان ركلات الترجيح في {league}",
                f"مواجهة {home} و{away} تصل إلى ركلات الترجيح في {league}",
            ]
    elif gh == ga:
        titles = [
            f"{home} و{away} يتعادلان في {league}{after}",
            f"التعادل ينهي مواجهة {home} و{away} في {league}{after}",
            f"مواجهة {home} و{away} تنتهي بالتعادل في {league}{after}",
            f"لا فائز بين {home} و{away} في {league}{after}",
        ]
        if gh == 0:
            titles += [
                f"تعادل بلا أهداف بين {home} و{away} في {league}{after}",
                f"{home} و{away} ينهيان المواجهة دون أهداف في {league}{after}",
            ]
    else:
        winner, loser = (home, away) if gh > ga else (away, home)
        titles = [
            f"{winner} يفوز على {loser} في {league}{after}",
            f"{winner} يتغلب على {loser} في {league}{after}",
            f"فوز {winner} أمام {loser} في {league}{after}",
            f"{winner} ينهي مواجهة {loser} بالفوز في {league}{after}",
            f"مواجهة {home} و{away} تنتهي بفوز {winner} في {league}{after}",
        ]
        if min(gh, ga) == 0:
            titles.append(f"{winner} يفوز بشباك نظيفة أمام {loser} في {league}{after}")

    # Integer IDs make adjacent fixtures rotate; state adds variety across runs.
    fid = str(fix.get("id") or "")
    seed = int(fid) if fid.isdigit() else sum(map(ord, fid))
    seed += sum(map(ord, status)) + len((state or {}).get("reports") or [])
    concise = [title for title in titles if len(title) <= 60]
    if not concise:
        # Omit secondary competition wording, never truncate a team name or fact.
        if status == "PEN":
            fallback = f"{home} و{away}: حسم بركلات الترجيح"
        elif gh == ga:
            fallback = f"تعادل {home} و{away}"
        else:
            fallback = f"{winner} يفوز على {loser}"
        if len(fallback) > 60:
            raise ValueError("تحتاج أسماء الفريقين إلى عنوان مختصر معتمد دون بترها")
        concise = [fallback]
    return concise[seed % len(concise)]
