"""Fact-only Saudi round summaries; no invented events, rankings or next fixtures."""
from datetime import datetime
from html import escape
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Riyadh")


def _count(n, singular, dual, few, many):
    if n == 1:
        return singular
    if n == 2:
        return dual
    return f"{n} {few if 3 <= n % 100 <= 10 else many}"


def render_round_summary(fixtures, season, round_label, team_name):
    fixtures = sorted(fixtures, key=lambda f: f["fixture"]["date"])
    total_goals = sum(f["goals"]["home"] + f["goals"]["away"] for f in fixtures)
    draws = sum(f["goals"]["home"] == f["goals"]["away"] for f in fixtures)
    home_wins = sum(f["goals"]["home"] > f["goals"]["away"] for f in fixtures)
    away_wins = sum(f["goals"]["home"] < f["goals"]["away"] for f in fixtures)
    label = escape(str(round_label))
    matches_text = _count(len(fixtures), 'مباراة واحدة', 'مباراتين', 'مباريات', 'مباراة')
    goals_text = _count(total_goals, 'هدف واحد', 'هدفان', 'أهداف', 'هدفًا')
    out = [f'<p>اكتملت مباريات {label} في دوري روشن السعودي لموسم {season}-{season + 1}. '
           f'وشهدت الجولة إقامة {matches_text}، وسُجل خلالها {goals_text}. '
           'فيما يلي نتائج المواجهات بعد التأكد من نهايتها رسميًا، مع توقيت كل لقاء في السعودية '
           'والملعب عندما تتوفر بياناته، دون اعتبار أي نتيجة مباشرة نتيجة نهائية.</p>',
           '<h2>نتائج مباريات الجولة كاملة</h2>']
    for f in fixtures:
        home, away = team_name(f["teams"]["home"]), team_name(f["teams"]["away"])
        gh, ga = f["goals"]["home"], f["goals"]["away"]
        kickoff = datetime.fromisoformat(f["fixture"]["date"].replace("Z", "+00:00")).astimezone(TZ)
        venue = (f["fixture"].get("venue") or {}).get("name")
        if gh == ga:
            result = f'تعادل {home} و{away} بنتيجة {gh}–{ga}'
        else:
            winner, loser = (home, away) if gh > ga else (away, home)
            result = f'فاز {winner} على {loser} بنتيجة {max(gh, ga)}–{min(gh, ga)}'
        timing = f'{kickoff:%Y-%m-%d}، عند الساعة {kickoff:%H:%M} بتوقيت السعودية'
        end = 'بعد وقت إضافي' if f["fixture"]["status"]["short"] == 'AET' else 'بعد نهاية المباراة رسميًا'
        if f["fixture"]["status"]["short"] == 'PEN':
            p = f["score"]["penalty"]
            end += f'، وانتهت ركلات الترجيح {p["home"]} — {p["away"]} بترتيب المضيف والضيف'
        out += [f'<h3>{home} {gh} — {ga} {away}</h3>', f'<p>{result} {end}. '
                f'وأقيمت هذه المواجهة ضمن الجولة يوم {timing}'
                + (f'، على ملعب {escape(venue)}' if venue else '')
                + f'. <a href="https://www.fottballcia.com/p/match.html?id={int(f["fixture"]["id"])}">تفاصيل المباراة والنتيجة والأحداث المتاحة</a>.</p>']
    out += ['<h2>الجولة في أرقام</h2>',
            f'<ul><li>مجموع الأهداف: {total_goals}.</li><li>انتصارات أصحاب الأرض: {home_wins}.</li>'
            f'<li>انتصارات الفرق الضيفة: {away_wins}.</li><li>التعادلات في النتيجة المسجلة قبل أي ركلات ترجيح: {draws}.</li></ul>',
            '<p>حُسبت هذه الحصيلة من النتائج النهائية للمباريات المدرجة في الجولة. '
            'ولا تشمل أهداف ركلات الترجيح مجموع أهداف اللعب، وتُعرض نتيجتها منفصلة عند وجودها. '
            'أما أسماء المسجلين ودقائق الأهداف والإحصاءات التفصيلية فتتوفر في مركز كل مباراة بحسب بياناتها المتاحة.</p>',
            '<h2>الترتيب والهدافون بعد مباريات الدوري</h2>',
            '<p>لمعرفة رصيد كل فريق وموقعه بين المنافسين، راجع '
            '<a href="https://www.fottballcia.com/p/saudi-league-table.html">ترتيب دوري روشن السعودي</a>. '
            'وتعرض الصفحة نفسها <a href="https://www.fottballcia.com/p/saudi-league-table.html#top-scorers">قائمة الهدافين</a> '
            'بحسب آخر بيانات متاحة. لا نستنتج ترتيبًا أو اسم هداف من نتيجة مباراة وحدها، '
            'وتبقى المواعيد القادمة والنتائج المباشرة في '
            '<a href="https://www.fottballcia.com/p/matches-today.html">صفحة مباريات اليوم</a>.</p>']
    return ''.join(out)
