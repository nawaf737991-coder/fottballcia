"""بيانات منظمة SportsEvent واحدة فقط لكل مقال مباراة (29 نوفمبر 2026).
- الدوري داخل organizer من نوع SportsOrganization (لا SportsEvent منفصل ولا superEvent).
- الوقت بتوقيت مكان المباراة مع فرق التوقيت الصحيح، و endDate = البداية + ساعتان.
- eventStatus من حالة المباراة الرسمية (مؤجلة/ملغاة/موعد جديد).
- لا offers. وإذا لم يتوفر اسم الملعب أو الموعد من API-Football فلا Schema أصلًا.
"""
import json
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import sports_bot as sb

ORGANIZER_URL = {
    307: "https://www.spl.com.sa/", 39: "https://www.premierleague.com/", 140: "https://www.laliga.com/",
    135: "https://www.legaseriea.it/", 78: "https://www.bundesliga.com/", 61: "https://www.ligue1.com/",
    2: "https://www.uefa.com/uefachampionsleague/", 3: "https://www.uefa.com/uefaeuropaleague/",
    848: "https://www.uefa.com/uefaconferenceleague/", 17: "https://www.the-afc.com/", 12: "https://www.cafonline.com/",
    1: "https://www.fifa.com/", 32: "https://www.fifa.com/", 30: "https://www.fifa.com/", 29: "https://www.fifa.com/",
}
# اسم الدولة في API-Football -> (رمز ISO، المنطقة الزمنية)
COUNTRY = {
    "Saudi-Arabia": ("SA", "Asia/Riyadh"), "England": ("GB", "Europe/London"), "Scotland": ("GB", "Europe/London"),
    "Wales": ("GB", "Europe/London"), "Northern-Ireland": ("GB", "Europe/London"), "Ireland": ("IE", "Europe/Dublin"),
    "Spain": ("ES", "Europe/Madrid"), "Italy": ("IT", "Europe/Rome"), "Germany": ("DE", "Europe/Berlin"),
    "France": ("FR", "Europe/Paris"), "Portugal": ("PT", "Europe/Lisbon"), "Netherlands": ("NL", "Europe/Amsterdam"),
    "Belgium": ("BE", "Europe/Brussels"), "Turkey": ("TR", "Europe/Istanbul"), "Austria": ("AT", "Europe/Vienna"),
    "Switzerland": ("CH", "Europe/Zurich"), "Greece": ("GR", "Europe/Athens"), "Czech-Republic": ("CZ", "Europe/Prague"),
    "Croatia": ("HR", "Europe/Zagreb"), "Serbia": ("RS", "Europe/Belgrade"), "Ukraine": ("UA", "Europe/Kyiv"),
    "Denmark": ("DK", "Europe/Copenhagen"), "Norway": ("NO", "Europe/Oslo"), "Sweden": ("SE", "Europe/Stockholm"),
    "Poland": ("PL", "Europe/Warsaw"), "Russia": ("RU", "Europe/Moscow"), "Bulgaria": ("BG", "Europe/Sofia"),
    "Romania": ("RO", "Europe/Bucharest"), "Hungary": ("HU", "Europe/Budapest"), "Slovakia": ("SK", "Europe/Bratislava"),
    "Slovenia": ("SI", "Europe/Ljubljana"), "Cyprus": ("CY", "Asia/Nicosia"), "Israel": ("IL", "Asia/Jerusalem"),
    "Azerbaijan": ("AZ", "Asia/Baku"), "Kazakhstan": ("KZ", "Asia/Almaty"), "Finland": ("FI", "Europe/Helsinki"),
    "Iceland": ("IS", "Atlantic/Reykjavik"), "Bosnia": ("BA", "Europe/Sarajevo"), "Albania": ("AL", "Europe/Tirane"),
    "Moldova": ("MD", "Europe/Chisinau"), "Belarus": ("BY", "Europe/Minsk"), "Georgia": ("GE", "Asia/Tbilisi"),
    "Armenia": ("AM", "Asia/Yerevan"), "Montenegro": ("ME", "Europe/Podgorica"), "Macedonia": ("MK", "Europe/Skopje"),
    "Lithuania": ("LT", "Europe/Vilnius"), "Latvia": ("LV", "Europe/Riga"), "Estonia": ("EE", "Europe/Tallinn"),
    "Luxembourg": ("LU", "Europe/Luxembourg"), "Malta": ("MT", "Europe/Malta"), "Kosovo": ("XK", "Europe/Belgrade"),
    "United-Arab-Emirates": ("AE", "Asia/Dubai"), "Qatar": ("QA", "Asia/Qatar"), "Kuwait": ("KW", "Asia/Kuwait"),
    "Bahrain": ("BH", "Asia/Bahrain"), "Oman": ("OM", "Asia/Muscat"), "Jordan": ("JO", "Asia/Amman"),
    "Iraq": ("IQ", "Asia/Baghdad"), "Iran": ("IR", "Asia/Tehran"), "Syria": ("SY", "Asia/Damascus"),
    "Lebanon": ("LB", "Asia/Beirut"), "Palestine": ("PS", "Asia/Gaza"), "Yemen": ("YE", "Asia/Aden"),
    "Uzbekistan": ("UZ", "Asia/Tashkent"), "Tajikistan": ("TJ", "Asia/Dushanbe"), "Turkmenistan": ("TM", "Asia/Ashgabat"),
    "Kyrgyzstan": ("KG", "Asia/Bishkek"), "India": ("IN", "Asia/Kolkata"), "Japan": ("JP", "Asia/Tokyo"),
    "South-Korea": ("KR", "Asia/Seoul"), "China": ("CN", "Asia/Shanghai"), "Thailand": ("TH", "Asia/Bangkok"),
    "Vietnam": ("VN", "Asia/Ho_Chi_Minh"), "Malaysia": ("MY", "Asia/Kuala_Lumpur"), "Indonesia": ("ID", "Asia/Jakarta"),
    "Singapore": ("SG", "Asia/Singapore"), "Hong-Kong": ("HK", "Asia/Hong_Kong"), "Philippines": ("PH", "Asia/Manila"),
    "Egypt": ("EG", "Africa/Cairo"), "Morocco": ("MA", "Africa/Casablanca"), "Tunisia": ("TN", "Africa/Tunis"),
    "Algeria": ("DZ", "Africa/Algiers"), "Libya": ("LY", "Africa/Tripoli"), "Sudan": ("SD", "Africa/Khartoum"),
    "South-Africa": ("ZA", "Africa/Johannesburg"), "Nigeria": ("NG", "Africa/Lagos"), "Ghana": ("GH", "Africa/Accra"),
    "Senegal": ("SN", "Africa/Dakar"), "Ivory-Coast": ("CI", "Africa/Abidjan"), "Cameroon": ("CM", "Africa/Douala"),
    "Mali": ("ML", "Africa/Bamako"), "DR-Congo": ("CD", "Africa/Kinshasa"), "Congo": ("CG", "Africa/Brazzaville"),
    "Angola": ("AO", "Africa/Luanda"), "Tanzania": ("TZ", "Africa/Dar_es_Salaam"), "Kenya": ("KE", "Africa/Nairobi"),
    "Uganda": ("UG", "Africa/Kampala"), "Zambia": ("ZM", "Africa/Lusaka"), "Zimbabwe": ("ZW", "Africa/Harare"),
    "Ethiopia": ("ET", "Africa/Addis_Ababa"), "Mauritania": ("MR", "Africa/Nouakchott"), "Guinea": ("GN", "Africa/Conakry"),
    "Burkina-Faso": ("BF", "Africa/Ouagadougou"), "Benin": ("BJ", "Africa/Porto-Novo"), "Gabon": ("GA", "Africa/Libreville"),
    "Mozambique": ("MZ", "Africa/Maputo"), "Botswana": ("BW", "Africa/Gaborone"), "Namibia": ("NA", "Africa/Windhoek"),
    "Rwanda": ("RW", "Africa/Kigali"), "Cape-Verde-Islands": ("CV", "Atlantic/Cape_Verde"), "Togo": ("TG", "Africa/Lome"),
    "Niger": ("NE", "Africa/Niamey"), "Madagascar": ("MG", "Indian/Antananarivo"), "Comoros": ("KM", "Indian/Comoro"),
    "Djibouti": ("DJ", "Africa/Djibouti"), "Somalia": ("SO", "Africa/Mogadishu"),
}
STATUS = {"PST": "https://schema.org/EventPostponed", "CANC": "https://schema.org/EventCancelled",
          "ABD": "https://schema.org/EventCancelled", "AWD": "https://schema.org/EventCancelled",
          "WO": "https://schema.org/EventCancelled"}
_team_country = {}
CITY_FIX = {"Daman": "Dammam", "Dammām": "Dammam", "Riyadh, Saudi Arabia": "Riyadh"}  # أخطاء إملائية معروفة في API-Football


def venue_country(fx):
    """دولة الملعب: دولة الدوري للدوريات المحلية، ودولة الفريق المضيف للبطولات القارية والمنتخبات"""
    c = (fx.get("league") or {}).get("country")
    if c and c != "World":
        return c
    tid = fx["teams"]["home"]["id"]
    if tid not in _team_country:
        try:
            _team_country[tid] = sb.football("teams", id=tid)[0]["team"].get("country")
        except Exception:
            _team_country[tid] = None
    return _team_country[tid]


def event_ld(fx, home_ar, away_ar, league_ar, image="", stored_kickoff=None):
    """كتلة SportsEvent واحدة للمباراة، أو "" إذا نقص اسم الملعب أو الموعد"""
    fix = fx.get("fixture") or {}
    venue = (fix.get("venue") or {})
    if not venue.get("name") or not fix.get("date"):
        return ""
    cc, tzname = COUNTRY.get(venue_country(fx) or "", (None, None))
    start = datetime.fromisoformat(fix["date"])
    start = start.astimezone(ZoneInfo(tzname)) if tzname else start.astimezone(sb.TZ)
    st = (fix.get("status") or {}).get("short")
    status = STATUS.get(st, "https://schema.org/EventScheduled")
    if status.endswith("Scheduled") and stored_kickoff:
        try:
            if abs((datetime.fromisoformat(stored_kickoff) - start).total_seconds()) > 60:
                status = "https://schema.org/EventRescheduled"
        except Exception:
            pass
    fmt = lambda d: d.replace(second=0, microsecond=0).isoformat(timespec="seconds")
    addr = {"@type": "PostalAddress"}
    if venue.get("city"):
        addr["addressLocality"] = CITY_FIX.get(venue["city"], venue["city"])
    if cc:
        addr["addressCountry"] = cc
    loc = {"@type": "Place", "name": venue["name"]}
    if len(addr) > 1:
        loc["address"] = addr
    lid = (fx.get("league") or {}).get("id")
    org = {"@type": "SportsOrganization", "name": league_ar}
    if ORGANIZER_URL.get(lid):
        org["url"] = ORGANIZER_URL[lid]
    ld = {
        "@context": "https://schema.org",
        "@type": "SportsEvent",
        "name": f"{home_ar} ضد {away_ar} - {league_ar}",
        "description": f"النتيجة المباشرة وأحداث مباراة {home_ar} و{away_ar} في {league_ar}",
    }
    if image:
        ld["image"] = image
    ld.update({
        "sport": "Soccer",
        "startDate": fmt(start),
        "endDate": fmt(start + timedelta(hours=2)),
        "eventStatus": status,
        "eventAttendanceMode": "https://schema.org/OfflineEventAttendanceMode",
        "location": loc,
        "homeTeam": {"@type": "SportsTeam", "name": home_ar},
        "awayTeam": {"@type": "SportsTeam", "name": away_ar},
        "performer": [{"@type": "SportsTeam", "name": home_ar}, {"@type": "SportsTeam", "name": away_ar}],
        "organizer": org,
    })
    return ('<script type="application/ld+json">' + json.dumps(ld, ensure_ascii=False).replace("</", "<\\/")
            + "</script>")


LD_RE = re.compile(r'<script type=["\']application/ld\+json["\']>(.*?)</script>', re.S)


def strip_events(body):
    """حذف أي كتلة JSON-LD فيها SportsEvent من محتوى المقال"""
    return LD_RE.sub(lambda m: "" if "SportsEvent" in m.group(1) else m.group(0), body)
