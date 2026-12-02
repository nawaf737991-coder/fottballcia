/* مركز المباراة - Footballcia. يُحمَّل داخل صفحة /p/match.html?id=FIXTURE_ID */
(function () {
  "use strict";
  var SERVER = "https://178-62-45-69.sslip.io";
  var SITE = "https://www.fottballcia.com";
  var NAMES_URL = "https://nawaf737991-coder.github.io/fottballcia/data/names_cache.json";
  var TW_URL = "https://nawaf737991-coder.github.io/fottballcia/data/embed_tweets.json";
  var tweets = [], videos = [], lastKey = "";
  var VID_URL = "https://nawaf737991-coder.github.io/fottballcia/data/embed_videos.json";
  var TW_RE = /^https:\/\/(x|twitter)\.com\/[A-Za-z0-9_]{1,15}\/status\/\d+$/;
  function twBlock(t) {
    return "<div class='mc-tw'><blockquote class='twitter-tweet' data-lang='ar' data-dnt='true'><a href='" + esc(t.u) + "'></a></blockquote></div>";
  }
  var DISQUS = ""; // ضع اسم موقعك في Disqus هنا لتفعيل قسم النقاش، مثال: "fottballcia"
  var TABLES = {307: "saudi-league-table", 39: "premier-league-table", 140: "laliga-table", 135: "serie-table",
    78: "bundesliga-table", 61: "ligue1-table", 2: "champions-league-table", 12: "caf-champions-league-table",
    17: "afc-champions-league-table"};
  var LG = {307: "الدوري السعودي للمحترفين", 39: "الدوري الإنجليزي الممتاز", 140: "الدوري الإسباني", 135: "الدوري الإيطالي", 78: "الدوري الألماني", 61: "الدوري الفرنسي", 2: "دوري أبطال أوروبا", 3: "الدوري الأوروبي", 848: "دوري المؤتمر الأوروبي", 17: "دوري أبطال آسيا للنخبة", 12: "دوري أبطال أفريقيا", 20: "كأس الكونفدرالية الأفريقية", 233: "الدوري المصري الممتاز", 6: "كأس أمم أفريقيا", 19: "بطولة أمم أفريقيا للمحليين", 36: "تصفيات كأس أمم أفريقيا", 533: "كأس السوبر الأفريقي", 1043: "الدوري الأفريقي لكرة القدم", 1163: "تصفيات بطولة أمم أفريقيا للمحليين", 1: "كأس العالم", 32: "تصفيات كأس العالم - أوروبا", 30: "تصفيات كأس العالم - آسيا", 29: "تصفيات كأس العالم - أفريقيا", 143: "كأس ملك إسبانيا", 45: "كأس الاتحاد الإنجليزي", 48: "كأس الرابطة الإنجليزية", 556: "كأس السوبر الإسباني", 480: "الدوري المغربي"};
  // Exact senior competition names also work before a provider ID is verified.
  var LG_NAMES = {"CAF Champions League": "دوري أبطال أفريقيا", "CAF Confederation Cup": "كأس الكونفدرالية الأفريقية", "CAF Super Cup": "كأس السوبر الأفريقي", "Africa Cup of Nations": "كأس أمم أفريقيا", "Africa Cup of Nations Qualification": "تصفيات كأس أمم أفريقيا", "African Nations Championship": "بطولة أمم أفريقيا للمحليين", "World Cup - Qualification Africa": "تصفيات كأس العالم - أفريقيا", "Africa Cup of Nations - Qualification": "تصفيات كأس أمم أفريقيا", "African Football League": "الدوري الأفريقي لكرة القدم", "African Nations Championship - Qualification": "تصفيات بطولة أمم أفريقيا للمحليين"};
  var REASON = [[/Knee/i, "الركبة"], [/Ankle/i, "الكاحل"], [/Hamstring/i, "أوتار الركبة"], [/Muscle/i, "عضلية"], [/Calf/i, "السمانة"], [/Thigh/i, "الفخذ"], [/Groin/i, "الأربية"], [/Foot/i, "القدم"], [/Back/i, "الظهر"], [/Shoulder/i, "الكتف"], [/Achilles/i, "وتر أخيل"], [/Illness/i, "مرض"], [/Suspended/i, "إيقاف"], [/Red Card/i, "طرد"], [/Yellow Card/i, "إنذارات"], [/Off the roster|Not in squad/i, "خارج القائمة"], [/Injury|Injured/i, "إصابة"]];
  function reasonAr(r) { if (!r) return ""; var out = []; REASON.forEach(function (x) { if (x[0].test(r) && out.indexOf(x[1]) < 0) out.push(x[1]); }); return out.length ? out.join(" · ") : ""; }
  function lgName(d) { return LG[d.league.id] || LG_NAMES[d.league.name] || names[d.league.name] || d.league.name; }
  var root = document.getElementById("mc-root");
  if (!root) return;
  var embedded = !!root.getAttribute("data-id");
  var id = (root.getAttribute("data-id") || new URLSearchParams(location.search).get("id") || "").replace(/\D/g, "");
  var names = {}, data = null, tab = "sum", timer = null, lastOk = 0;
  var centerGoalTracker = createGoalTracker({durationMs: 20000, maxGapMs: 120000});
  var centerPenaltyTracker = createCenterPenaltyTracker();
  var goalTimer = null, goalSeenExpiry = "", goalAnnounced = "", goalTeamText = "", goalKindText = "", pendingGoal = null, goalAnnouncer = null;
  var clockAnchor = null, inFlight = null, lastAttempt = 0;

  var css = "" +
    "#mc-root{direction:rtl;font-family:inherit;color:#142a43;max-width:820px;margin:0 auto;line-height:1.6}" +
    "#mc-root *{box-sizing:border-box}" +
    ".mc-head{background:linear-gradient(160deg,#153a5b,#0d2740);color:#fff;border-radius:16px;padding:16px 12px 12px;text-align:center}" +
    ".mc-lg{display:flex;align-items:center;justify-content:center;gap:8px;font-size:14px;opacity:.92}" +
    ".mc-lg img{width:22px;height:22px;background:#fff;border-radius:50%;padding:2px}" +
    ".mc-date{font-size:12.5px;opacity:.75;margin-top:2px}" +
    ".mc-row{display:grid;grid-template-columns:1fr auto 1fr;align-items:start;gap:6px;margin:14px 0 6px}" +
    ".mc-team img{width:60px;height:60px;object-fit:contain;background:#fff;border-radius:50%;padding:6px}" +
    ".mc-team b{display:block;font-size:15px;margin-top:6px}" +
    ".mc-score{display:grid;grid-template-columns:1fr auto 1fr;gap:8px;font-size:38px;font-weight:900;direction:rtl;padding-top:10px;white-space:nowrap}" +
    ".mc-score>span,.mc-pen-score>span{direction:ltr;unicode-bidi:isolate}.mc-score .mc-vs{grid-column:1/-1}" +
    ".mc-pen-score{display:inline-grid;grid-template-columns:1fr auto 1fr;gap:5px;direction:rtl}" +
    ".mc-history-score{display:inline-flex;direction:rtl;gap:5px}.mc-history-score>span{direction:ltr;unicode-bidi:isolate}" +
    ".mc-st{display:inline-block;font-size:12.5px;font-weight:800;border-radius:20px;padding:2px 12px;background:rgba(255,255,255,.16)}" +
    ".mc-st.live{background:#e5253b;animation:mcp 1.4s infinite}" +
    "@keyframes mcp{50%{opacity:.55}}" +
    ".mc-head.mc-new-goal{box-shadow:inset 0 0 0 3px #58d99b}.mc-goal-alert{max-width:100%;margin:12px auto 0;border:2px solid #9cffca;border-radius:14px;padding:9px 14px;background:#08643b;color:#fff;font-size:19px;line-height:1.5;font-weight:900;box-shadow:0 3px 14px rgba(0,0,0,.25);white-space:normal;overflow-wrap:anywhere;animation:mcg .55s ease-in-out 3}" +
    ".mc-goal-alert[hidden],.mc-pending-goal[hidden]{display:none!important}.mc-pending-goal{font-size:11px;line-height:1.5;color:#d5fce6;margin-top:8px;overflow-wrap:anywhere}" +
    ".mc-sr-only{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap}@keyframes mcg{50%{transform:scale(1.06)}}@media(prefers-reduced-motion:reduce){.mc-goal-alert{animation:none}}" +
    ".mc-sc{font-size:12.5px;opacity:.9;margin-top:6px;text-align:center}" +
    ".mc-sc div{margin:1px 0}" +
    "#mc-root .mc-row{grid-template-columns:minmax(0,1fr) auto minmax(0,1fr)}" +
    "#mc-root .mc-team{min-width:0}#mc-root .mc-team b{overflow-wrap:anywhere}" +
    "#mc-root .mc-team-events{margin-top:8px;font-size:12px;text-align:right}" +
    "#mc-root .mc-team-event{display:flex;align-items:baseline;justify-content:center;gap:4px;line-height:1.5;margin-top:5px}" +
    "#mc-root .mc-event-icon{flex:none}#mc-root .mc-event-player{min-width:0;overflow-wrap:anywhere}" +
    "#mc-root .mc-event-minute{flex:none;font-size:11px;opacity:.85}#mc-root .mc-event-player small{display:block;font-size:10px;opacity:.9}" +
    "#mc-root .mc-events-teams{display:grid;grid-template-columns:minmax(0,1fr) 46px minmax(0,1fr);gap:4px;padding:5px 0 9px;border-bottom:1px solid #e6ebf1;font-size:12px;font-weight:800;color:#153a5b}" +
    "#mc-root .mc-events-teams .h{text-align:right}#mc-root .mc-events-teams .a{text-align:left}" +
    "#mc-root .mc-ev>*{min-width:0;overflow-wrap:anywhere}#mc-root .mc-ev-neutral .mc-unknown-event{grid-column:1/-1;text-align:center}" +
    ".mc-tabs{display:flex;gap:6px;overflow-x:auto;position:sticky;top:0;z-index:5;background:#f4f7fb;padding:10px 2px;margin:10px 0;-webkit-overflow-scrolling:touch}" +
    ".mc-tabs button{flex:0 0 auto;border:0;background:#fff;color:#153a5b;font:inherit;font-weight:800;font-size:14px;padding:8px 16px;border-radius:20px;box-shadow:0 1px 3px rgba(0,0,0,.12);cursor:pointer}" +
    ".mc-tabs button.on{background:#153a5b;color:#fff}" +
    ".mc-card{background:#fff;border:1px solid #e6ebf1;border-radius:14px;padding:12px 14px;margin:0 0 12px}" +
    ".mc-card h2{font-size:17px;margin:0 0 8px;color:#153a5b}" +
    ".mc-yt{position:relative;padding-bottom:56.25%;height:0;overflow:hidden;border-radius:10px;margin:6px 0;background:#000}.mc-yt iframe{position:absolute;top:0;left:0;width:100%;height:100%;border:0}" +
    ".mc-tw{margin:8px auto;max-width:550px;min-height:60px}.mc-tw .twitter-tweet{margin:0 auto!important}" +
    ".mc-ev{display:grid;grid-template-columns:1fr 46px 1fr;gap:4px;align-items:center;padding:6px 0;border-bottom:1px dashed #e6ebf1;font-size:14px}" +
    ".mc-ev:last-child{border:0}.mc-ev .m{text-align:center;font-weight:800;color:#5b6b7c;font-size:13px}" +
    ".mc-ev .h{text-align:right}.mc-ev .a{text-align:left}.mc-ev small{display:block;color:#7a8a99;font-size:12px}" +
    ".mc-pitch{position:relative;background:repeating-linear-gradient(0deg,#2e8b4e 0,#2e8b4e 10%,#2a8148 10%,#2a8148 20%);border-radius:12px;height:430px;border:2px solid #fff;outline:1px solid #cfe3d5;margin:6px 0}" +
    ".mc-pitch:before{content:'';position:absolute;left:8%;right:8%;top:50%;border-top:2px solid rgba(255,255,255,.55)}" +
    ".mc-pl{position:absolute;transform:translate(-50%,-50%);text-align:center;width:64px}" +
    ".mc-pl i{display:block;margin:0 auto;width:30px;height:30px;line-height:30px;border-radius:50%;background:#fff;color:#153a5b;font-style:normal;font-weight:900;font-size:13px;border:2px solid #153a5b}" +
    ".mc-pl span{display:block;color:#fff;font-size:10.5px;font-weight:700;text-shadow:0 1px 2px #000;line-height:1.15;margin-top:2px}" +
    ".mc-list{display:grid;grid-template-columns:1fr 1fr;gap:4px 16px;font-size:13.5px}" +
    ".mc-list div{padding:3px 0;border-bottom:1px solid #f0f3f7}.mc-list b{color:#153a5b;display:inline-block;min-width:24px}" +
    ".mc-bar{margin:10px 0}.mc-bar .t{display:flex;justify-content:space-between;font-size:13.5px;font-weight:700}" +
    ".mc-bar .b{display:flex;height:8px;border-radius:5px;overflow:hidden;background:#e6ebf1;margin-top:3px;direction:rtl}" +
    ".mc-bar .b i{display:block;height:100%}" +
    ".mc-tb{width:100%;border-collapse:collapse;font-size:13.5px}.mc-tb td,.mc-tb th{padding:6px 3px;text-align:center;border-bottom:1px solid #eef1f5}" +
    ".mc-tb th{background:#153a5b;color:#fff}.mc-tb td:nth-child(2){text-align:right;font-weight:700}.mc-tb img{width:18px;height:18px;vertical-align:middle;margin-left:5px}" +
    ".mc-tb tr.me{background:#fff4cc}" +
    ".mc-pr{display:flex;height:26px;border-radius:8px;overflow:hidden;direction:ltr;font-size:12.5px;font-weight:800;color:#fff}" +
    ".mc-pr div{display:flex;align-items:center;justify-content:center;min-width:8%}" +
    ".mc-mini{font-size:13.5px;padding:5px 0;border-bottom:1px dashed #e6ebf1}" +
    ".mc-lk{display:flex;flex-wrap:wrap;gap:8px;margin-top:6px}.mc-lk a{background:#153a5b;color:#fff;text-decoration:none;padding:7px 14px;border-radius:18px;font-size:13.5px;font-weight:700}" +
    ".mc-note{font-size:12.5px;color:#6b7a89;margin:6px 0}.mc-err{text-align:center;padding:40px 10px;color:#5b6b7c}" +
    "@media(max-width:520px){.mc-score{font-size:32px}.mc-list{grid-template-columns:1fr}.mc-pitch{height:400px}}";
  var st = document.createElement("style"); st.textContent = css; document.head.appendChild(st);

  function esc(s) { return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) { return {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]; }); }
  function ar(n) { return esc(names[n] || n || ""); }
  function fmtDate(iso) {
    try { return new Intl.DateTimeFormat("ar-SA-u-nu-latn", {calendar: "gregory", timeZone: "Asia/Riyadh", weekday: "long", day: "numeric", month: "long", year: "numeric", hour: "2-digit", minute: "2-digit"}).format(new Date(iso)) + " بتوقيت السعودية"; } catch (e) { return ""; }
  }
  function statusOf(d) {
    var s = d.status, m = d.elapsed ? d.elapsed + (d.extra ? "+" + d.extra : "") + "'" : "";
    if (s === "NS" || s === "TBD") return ["لم تبدأ", ""];
    if (s === "HT") return ["استراحة", "live"];
    if (s === "1H" || s === "2H" || s === "ET" || s === "LIVE" || s === "BT") return ["مباشر " + m, "live"];
    if (s === "P") return ["ركلات الترجيح", "live"];
    if (s === "FT") return ["انتهت", ""]; if (s === "AET") return ["انتهت بعد وقت إضافي", ""]; if (s === "PEN") return ["انتهت بركلات الترجيح", ""];
    if (s === "PST") return ["تأجلت", ""]; if (s === "CANC") return ["أُلغيت", ""]; if (s === "SUSP" || s === "INT") return ["متوقفة", "live"];
    return [d.label || s, ""];
  }
  function isLive(d) { return ["1H", "2H", "HT", "ET", "BT", "P", "LIVE", "INT"].indexOf(d.status) >= 0; }
  function min(e) {
    var m = Number(e.m), x = Number(e.x);
    if (e.m == null || e.m === "" || !isFinite(m) || m < 0) return "—";
    return String(m) + (isFinite(x) && x > 0 ? "+" + x : "") + "′";
  }
  function isShootoutEvent(e) { return !!e && /penalty shootout/i.test(e.comments || ""); }
  function icon(e) {
    var t = e.type, dt = e.detail || "";
    if (t === "Goal") return dt === "Own Goal" ? "⚽🔴" : dt === "Missed Penalty" ? "❌" : dt === "Penalty" ? (isShootoutEvent(e) ? "⚽(ت)" : "⚽(ج)") : "⚽";
    if (t === "Card") return dt.indexOf("Red") >= 0 || dt === "Second Yellow card" ? "🟥" : "🟨";
    if (t === "subst") return "🔁";
    if (t === "Var") return "📺";
    return "•";
  }
  function evText(e) {
    var t = e.type, dt = e.detail || "", p = e.p && String(e.p).trim() ? ar(e.p) : (t === "Goal" ? "بانتظار تأكيد اسم المسجل" : "بانتظار تأكيد اسم اللاعب"), a = e.a ? ar(e.a) : "";
    if (t === "Goal" && isShootoutEvent(e)) return "<b>" + p + "</b><small>" + (dt === "Missed Penalty" ? "ركلة ترجيح ضائعة" : dt === "Penalty" ? "ركلة ترجيح مسجلة" : "ركلة ترجيح") + "</small>";
    if (t === "Goal") return "<b>" + p + "</b>" + (dt === "Own Goal" ? " <small>(هدف عكسي)</small>" : dt === "Penalty" ? " <small>(ركلة جزاء)</small>" : dt === "Missed Penalty" ? " <small>(ركلة جزاء ضائعة)</small>" : (a ? "<small>تمريرة: " + a + "</small>" : ""));
    if (t === "Card") return "<b>" + p + "</b><small>" + (dt.indexOf("Red") >= 0 ? "بطاقة حمراء" : dt === "Second Yellow card" ? "إنذار ثانٍ وطرد" : "بطاقة صفراء") + "</small>";
    if (t === "subst") return "<b>" + a + "</b> <small>يدخل بدلًا من " + p + "</small>";
    if (t === "Var") return "<b>" + p + "</b><small>حكم الفيديو: " + (dt === "Goal cancelled" ? "إلغاء هدف" : dt === "Penalty confirmed" ? "تأكيد ركلة جزاء" : esc(dt)) + "</small>";
    return esc(dt);
  }
  function eventSide(d, e) {
    if (!e || e.team == null || String(e.team).trim() === "") return "";
    var id = String(e.team);
    if (d.home && d.home.id != null && String(d.home.id).trim() && id === String(d.home.id)) return "home";
    if (d.away && d.away.id != null && String(d.away.id).trim() && id === String(d.away.id)) return "away";
    return "";
  }
  function teamEvents(d, side) {
    var events = (d.events || []).filter(function (e) {
      return eventSide(d, e) === side && (e.type === "Card" || (e.type === "Goal" && e.detail !== "Missed Penalty" && !isShootoutEvent(e)));
    }).slice().sort(function (a, b) { return (Number(a.m) || 0) - (Number(b.m) || 0) || (Number(a.x) || 0) - (Number(b.x) || 0); });
    if (!events.length) return "";
    return "<div class='mc-team-events'>" + events.map(function (e) {
      var note = e.detail === "Own Goal" ? "هدف عكسي" : e.detail === "Penalty" ? "ركلة جزاء" : "";
      var label = e.type === "Card" ? (icon(e) === "🟥" ? "بطاقة حمراء" : "بطاقة صفراء") : (note || "هدف");
      return "<div class='mc-team-event' title='" + esc(label) + "'><span class='mc-event-icon' role='img' aria-label='" + esc(label) + "'>" + icon(e) + "</span>" +
        "<span class='mc-event-player'>" + (e.p && String(e.p).trim() ? ar(e.p) : (e.type === "Goal" ? "بانتظار تأكيد اسم المسجل" : "بانتظار تأكيد اسم اللاعب")) + (note ? "<small>" + note + "</small>" : "") + "</span><bdi class='mc-event-minute'>" + esc(min(e)) + "</bdi></div>";
    }).join("") + "</div>";
  }

  function head(d) {
    var s = statusOf(d), g = d.goals || {}, show = d.status !== "NS" && d.status !== "TBD" && g.home != null && g.away != null;
    var p = d.score && d.score.penalty;
    var pen = p && p.home != null && p.away != null ? "<div class='mc-date'>ركلات الترجيح: <span class='mc-pen-score' dir='rtl'><span data-penalty-side='home'>" + esc(p.home) + "</span><span>-</span><span data-penalty-side='away'>" + esc(p.away) + "</span></span></div>" : "";
    return "<div class='mc-head'><div class='mc-lg'><img src='" + esc(d.league.logo) + "' alt=''><span>" + esc(lgName(d)) + (d.league.round ? " · " + esc(String(d.league.round).replace("Regular Season - ", "الجولة ")) : "") + "</span></div>" +
      "<div class='mc-date'>" + esc(fmtDate(d.kickoff)) + "</div>" +
      "<div class='mc-row'><div class='mc-team' data-team-side='home'><img src='" + esc(d.home.logo) + "' alt=''><b>" + ar(d.home.name) + "</b>" + teamEvents(d, "home") + "<div class='mc-pending-goal' data-pending-side='home' hidden>⚽ هدف؛ بانتظار اسم المسجل والدقيقة</div></div>" +
      "<div><div class='mc-score' dir='rtl'>" + (show ? "<span data-score-side='home'>" + esc(g.home) + "</span><span>-</span><span data-score-side='away'>" + esc(g.away) + "</span>" : "<span class='mc-vs'>VS</span>") + "</div><span class='mc-st " + s[1] + "' data-match-status>" + esc(s[0]) + "</span></div>" +
      "<div class='mc-team' data-team-side='away'><img src='" + esc(d.away.logo) + "' alt=''><b>" + ar(d.away.name) + "</b>" + teamEvents(d, "away") + "<div class='mc-pending-goal' data-pending-side='away' hidden>⚽ هدف؛ بانتظار اسم المسجل والدقيقة</div></div></div>" + pen + "<div class='mc-goal-alert' aria-hidden='true' hidden></div></div>";
  }

  function summary(d) {
    var h = "";
    var ev = (d.events || []).slice().sort(function (a, b) { return (a.m + (a.x || 0) / 100) - (b.m + (b.x || 0) / 100); });
    if (ev.length) {
      h += "<div class='mc-card'><h2>أحداث المباراة</h2><div class='mc-events-teams'><span class='h'>" + ar(d.home.name) + "</span><span></span><span class='a'>" + ar(d.away.name) + "</span></div>";
      ev.forEach(function (e) {
        var side = eventSide(d, e), cell = "<span>" + icon(e) + "</span> " + evText(e);
        if (!side) h += "<div class='mc-ev mc-ev-neutral'><div class='mc-unknown-event'>" + cell + " <bdi>" + esc(min(e)) + "</bdi></div></div>";
        else h += "<div class='mc-ev'><div class='h'>" + (side === "home" ? cell : "") + "</div><div class='m'>" + esc(min(e)) + "</div><div class='a'>" + (side === "away" ? cell : "") + "</div></div>";
        tweets.forEach(function (t) { if (!t.used && t.m != null && Number(t.m) === Number(e.m)) { t.used = 1; h += twBlock(t); } });
      });
      h += "</div>";
    } else if (d.status === "NS" || d.status === "TBD") {
      h += "<div class='mc-card'><h2>معلومات المباراة</h2><div class='mc-mini'>الموعد: " + esc(fmtDate(d.kickoff)) + "</div>" +
        (d.venue ? "<div class='mc-mini'>الملعب: " + esc(d.venue) + (d.city ? " - " + esc(d.city) : "") + "</div>" : "") +
        (d.referee ? "<div class='mc-mini'>الحكم: " + esc(d.referee) + "</div>" : "") + "</div>";
    } else h += "<div class='mc-card'><div class='mc-note'>لا توجد أحداث مسجلة حتى الآن.</div></div>";
    if (videos.length && (d.status === "FT" || d.status === "AET" || d.status === "PEN")) {
      h += "<div class='mc-card'><h2>ملخص المباراة بالفيديو</h2>" + videos.map(function (v) {
        return "<div class='mc-yt'><iframe src='https://www.youtube.com/embed/" + v.v + "' allowfullscreen loading='lazy' title='ملخص المباراة'></iframe></div><div class='mc-note'>المصدر: قناة " + esc(v.c) + " الرسمية على يوتيوب.</div>";
      }).join("") + "</div>";
    }
    var rest = tweets.filter(function (t) { return !t.used; });
    if (rest.length) h += "<div class='mc-card'><h2>مقاطع المباراة</h2>" + rest.map(twBlock).join("") + "<div class='mc-note'>مقاطع مضمّنة من حسابات رسمية على X.</div></div>";
    if (d.prediction && d.prediction.home) {
      var p = d.prediction, n = function (x) { return parseFloat(x) || 0; };
      h += "<div class='mc-card'><h2>توقع الفائز</h2><div class='mc-pr'><div style='background:#153a5b;flex:" + Math.max(n(p.home), 8) + "'>" + esc(p.home) + "</div><div style='background:#8a97a6;flex:" + Math.max(n(p.draw), 8) + "'>" + esc(p.draw) + "</div><div style='background:#c9902b;flex:" + Math.max(n(p.away), 8) + "'>" + esc(p.away) + "</div></div>" +
        "<div class='mc-note'>" + ar(d.home.name) + " · تعادل · " + ar(d.away.name) + " — توقع إحصائي من API-Football وليس نتيجة مضمونة.</div></div>";
    }
    [["form_h", d.home], ["form_a", d.away]].forEach(function (x) {
      var arr = d[x[0]]; if (!arr || !arr.length) return;
      h += "<div class='mc-card'><h2>آخر 5 مباريات: " + ar(x[1].name) + "</h2>" + arr.map(function (m) { return "<div class='mc-mini'><bdi>" + ar(m.home) + "</bdi> <b class='mc-history-score' dir='rtl'><span>" + esc(m.gh) + "</span><span>-</span><span>" + esc(m.ga) + "</span></b> <bdi>" + ar(m.away) + "</bdi></div>"; }).join("") + "</div>";
    });
    if (d.h2h && d.h2h.length) h += "<div class='mc-card'><h2>المواجهات السابقة</h2>" + d.h2h.map(function (m) { return "<div class='mc-mini'>" + esc(m.date.slice(0, 10)) + " · <bdi>" + ar(m.home) + "</bdi> <b class='mc-history-score' dir='rtl'><span>" + esc(m.gh) + "</span><span>-</span><span>" + esc(m.ga) + "</span></b> <bdi>" + ar(m.away) + "</bdi></div>"; }).join("") + "</div>";
    var inj = d.injuries || [];
    h += "<div class='mc-card'><h2>الإصابات والإيقافات</h2>";
    [d.home, d.away].forEach(function (t) {
      var l = inj.filter(function (i) { return i.team === t.id; });
      h += "<div class='mc-mini'><b>" + ar(t.name) + ":</b> " + (l.length ? l.map(function (i) { return ar(i.n) + " (" + esc(i.type === "Missing Fixture" ? "غائب" : i.type === "Questionable" ? "مشكوك" : i.type || "") + (reasonAr(i.reason) ? " - " + esc(reasonAr(i.reason)) : "") + ")"; }).join("، ") : "لا توجد حالات مسجلة") + "</div>";
    });
    h += "</div>";
    return h;
  }

  function marks(d, name) {
    var s = "";
    (d.events || []).forEach(function (e) {
      if (e.p === name || (e.type === "subst" && e.a === name)) {
        if (e.type === "Goal" && e.p === name && e.detail !== "Own Goal" && e.detail !== "Missed Penalty" && !isShootoutEvent(e)) s += "⚽";
        if (e.type === "Card" && e.p === name) s += e.detail.indexOf("Red") >= 0 ? "🟥" : "🟨";
        if (e.type === "subst") s += e.p === name ? " <span dir='ltr'>⬇" + e.m + "′</span>" : " <span dir='ltr'>⬆" + e.m + "′</span>";
      }
    });
    return s;
  }
  function pitch(d, l, team) {
    var rows = {}, R = 0, unplaced = [], occupied = {};
    (l.xi || []).forEach(function (p) {
      var a = typeof p.grid === "string" && /^\d+:\d+$/.test(p.grid) ? p.grid.split(":") : [], r = +a[0], c = +a[1];
      if (!(r > 0 && r <= 11 && c > 0 && c <= 11) || occupied[r + ":" + c]) { unplaced.push(p); return; }
      occupied[r + ":" + c] = true;
      (rows[r] = rows[r] || []).push([c, p]); R = Math.max(R, r);
    });
    var h = R ? "<div class='mc-pitch'>" : "";
    Object.keys(rows).forEach(function (r) {
      var arr = rows[r].sort(function (a, b) { return a[0] - b[0]; }), n = arr.length;
      arr.forEach(function (x, i) {
        var y = R > 1 ? 93 - (r - 1) / (R - 1) * 82 : 50, xx = (i + 1) / (n + 1) * 100, p = x[1];
        h += "<div class='mc-pl' style='left:" + xx + "%;top:" + y + "%'><i>" + esc(p.num) + "</i><span>" + ar(p.n) + "</span></div>";
      });
    });
    if (R) h += "</div>";
    if (unplaced.length) h += "<div class='mc-lineup-unplaced'><div class='mc-note'>أساسيون دون مواقع مؤكدة من المصدر</div><div class='mc-list'>" + unplaced.map(function (p) { return "<div><b>" + esc(p.num) + "</b>" + ar(p.n) + "</div>"; }).join("") + "</div></div>";
    return h;
  }
  function lineups(d) {
    if (!d.lineups || !d.lineups.length) return "<div class='mc-card'><div class='mc-note'>التشكيلة غير متاحة بعد. تُنشر عادةً قبل المباراة بنحو ساعة.</div></div>";
    var h = "";
    d.lineups.forEach(function (l) {
      var t = l.team === d.home.id ? d.home : d.away;
      h += "<div class='mc-card'><h2>" + ar(t.name) + (l.formation ? " · " + esc(l.formation) : "") + "</h2><div class='mc-note'>التشكيلة الأساسية حسب المصدر</div>" + pitch(d, l, t) +
        (l.subs && l.subs.length ? "<h2 style='margin-top:12px'>البدلاء</h2><div class='mc-list'>" + l.subs.map(function (p) { return "<div><b>" + esc(p.num) + "</b>" + ar(p.n) + " " + marks(d, p.n) + "</div>"; }).join("") + "</div>" : "") +
        (l.coach ? "<div class='mc-mini'>المدرب: <b>" + ar(l.coach) + "</b></div>" : "") + "</div>";
    });
    return h;
  }
  var STAT = {"Ball Possession": "الاستحواذ", "Total Shots": "التسديدات", "Shots on Goal": "تسديدات على المرمى", "Corner Kicks": "الركنيات", "Fouls": "الأخطاء", "Offsides": "التسلل", "Yellow Cards": "بطاقات صفراء", "Red Cards": "بطاقات حمراء", "Goalkeeper Saves": "تصديات الحارس", "Passes %": "دقة التمرير %", "Total passes": "التمريرات", "Shots off Goal": "تسديدات خارج المرمى", "Blocked Shots": "تسديدات مصدودة", "expected_goals": "الأهداف المتوقعة (xG)"};
  function stats(d) {
    if (!d.stats || !d.stats.length) return "<div class='mc-card'><div class='mc-note'>الإحصائيات تظهر بعد انطلاق المباراة.</div></div>";
    var order = ["Ball Possession", "Total Shots", "Shots on Goal", "Corner Kicks", "Fouls", "Offsides"];
    var list = d.stats.filter(function (s) { return STAT[s.t]; }).sort(function (a, b) { var i = order.indexOf(a.t), j = order.indexOf(b.t); return (i < 0 ? 99 : i) - (j < 0 ? 99 : j); });
    return "<div class='mc-card'><h2>إحصائيات المباراة</h2>" + list.map(function (s) {
      var tot = (s.h + s.a) || 1, pct = s.t === "Ball Possession" || s.t === "Passes %", fh = Math.round(s.h / tot * 100);
      return "<div class='mc-bar'><div class='t'><span>" + (pct ? s.h + "%" : s.h) + "</span><span>" + STAT[s.t] + "</span><span>" + (pct ? s.a + "%" : s.a) + "</span></div><div class='b'><i style='width:" + fh + "%;background:#153a5b'></i><i style='width:" + (100 - fh) + "%;background:#c9902b'></i></div></div>";
    }).join("") + "<div class='mc-note'>الأزرق: " + ar(d.home.name) + " · الذهبي: " + ar(d.away.name) + "</div></div>";
  }
  function table(d) {
    if (!d.table || !d.table.length) return "<div class='mc-card'><div class='mc-note'>الترتيب غير متاح لهذه البطولة.</div></div>";
    var rows = "", g = null;
    d.table.forEach(function (r) {
      if (r.g && r.g !== g) { rows += "<tr><td colspan='6' style='background:#e6ebf1;font-weight:800'>" + esc(r.g) + "</td></tr>"; g = r.g; }
      var me = r.id === d.home.id || r.id === d.away.id;
      rows += "<tr class='" + (me ? "me" : "") + "'><td>" + r.r + "</td><td><img src='" + esc(r.l) + "' alt=''>" + ar(r.t) + "</td><td>" + r.p + "</td><td dir='ltr'>" + (r.gd > 0 ? "+" : "") + r.gd + "</td><td><b>" + r.pts + "</b></td></tr>";
    });
    var tp = TABLES[d.league.id];
    return "<div class='mc-card'><h2>ترتيب " + esc(lgName(d)) + "</h2><div style='overflow-x:auto'><table class='mc-tb'><thead><tr><th>#</th><th>الفريق</th><th>لعب</th><th>+/-</th><th>نقاط</th></tr></thead><tbody>" + rows + "</tbody></table></div>" +
      (tp ? "<div class='mc-lk'><a href='" + SITE + "/p/" + tp + ".html'>الترتيب الكامل والهدافون</a></div>" : "") + "</div>";
  }
  function links(d) {
    var q = encodeURIComponent((names[d.home.name] || d.home.name) + " " + (names[d.away.name] || d.away.name));
    return "<div class='mc-card'><h2>روابط مفيدة</h2><div class='mc-lk'><a href='" + SITE + "/p/matches-today.html'>مباريات اليوم</a>" +
      (TABLES[d.league.id] ? "<a href='" + SITE + "/p/" + TABLES[d.league.id] + ".html'>جدول الترتيب</a>" : "") +
      "<a href='" + SITE + "/search?q=" + q + "'>تقرير المباراة</a></div></div>";
  }
  function discuss() {
    if (!DISQUS) return "";
    return "<div class='mc-card'><h2>النقاش</h2><div id='disqus_thread'></div></div>";
  }

  function render() {
    tweets.forEach(function (t) { t.used = 0; });
    var d = data, body = tab === "sum" ? summary(d) : tab === "lu" ? lineups(d) : tab === "st" ? stats(d) : table(d);
    var tabs = [["sum", "الملخص"], ["lu", "التشكيلة"], ["st", "الإحصائيات"], ["tb", "الترتيب"]];
    root.innerHTML = head(d) + "<div class='mc-tabs'>" + tabs.map(function (t) { return "<button data-t='" + t[0] + "' class='" + (t[0] === tab ? "on" : "") + "'>" + t[1] + "</button>"; }).join("") + "</div>" + body + links(d) +
      discuss();
    root.querySelectorAll(".mc-tabs button").forEach(function (b) { b.onclick = function () { tab = b.getAttribute("data-t"); render(); }; });
    syncGoalAlert(); updateMatchClock();
    if (tab === "sum" && tweets.length) {
      if (window.twttr && window.twttr.widgets) window.twttr.widgets.load(root);
      else if (!window.TW_LOADING) { window.TW_LOADING = 1; var ws = document.createElement("script"); ws.async = true; ws.src = "https://platform.twitter.com/widgets.js"; document.body.appendChild(ws); }
    }
    if (!embedded) document.title = (names[d.home.name] || d.home.name) + " × " + (names[d.away.name] || d.away.name) + " | مركز المباراة | Footballcia";
    if (DISQUS && !window.DISQUS_LOADED) {
      window.DISQUS_LOADED = 1; window.disqus_config = function () { this.page.identifier = "match-" + id; this.page.url = location.href; };
      var s = document.createElement("script"); s.src = "https://" + DISQUS + ".disqus.com/embed.js"; s.setAttribute("data-timestamp", +new Date()); document.body.appendChild(s);
    }
  }

  // BEGIN SHARED GOAL TRACKER — tools/goal_alert_tracker.js
  /* Pure score-change state for the homepage's existing polling batches. */
  function createGoalTracker(options) {
      "use strict";

      options = options || {};
      var durationMs = validDelay(options.durationMs, 20000);
      var maxGapMs = validDelay(options.maxGapMs, 120000);
      var retentionMs = 6 * 60 * 60 * 1000;
      var entries = Object.create(null);
      var liveStates = { "1H": true, "2H": true, "HT": true, "ET": true,
          "BT": true, "LIVE": true, "INT": true };
      var own = Object.prototype.hasOwnProperty;

      function validDelay(value, fallback) {
          return typeof value === "number" && isFinite(value) && value >= 0 ? value : fallback;
      }

      function timestamp(value) {
          return typeof value === "number" && isFinite(value) ? value : Date.now();
      }

      function fixtureKey(id) {
          if (typeof id === "number" && isFinite(id)) {
              return String(id);
          }
          if (typeof id === "string" && id.replace(/^\s+|\s+$/g, "") !== "") {
              return id;
          }
          return null;
      }

      function validGoal(value) {
          return typeof value === "number" && isFinite(value) && value >= 0 &&
              Math.floor(value) === value;
      }

      function isLive(status) {
          return typeof status === "string" && own.call(liveStates, status);
      }

      function observe(matches, nowMillis) {
          var now = timestamp(nowMillis);
          var seen = Object.create(null);
          var id, i, match, previous, valid, continuous, decreased, increased;

          /* Reads never prune or consume an alert; only authoritative batches write. */
          for (id in entries) {
              if (own.call(entries, id) && now - entries[id].lastSeen > retentionMs) {
                  delete entries[id];
              }
          }
          if (!Array.isArray(matches)) {
              return;
          }
          for (i = 0; i < matches.length; i += 1) {
              match = matches[i];
              if (!match || typeof match !== "object") {
                  continue;
              }
              id = fixtureKey(match.id);
              if (id === null || own.call(seen, id)) {
                  continue;
              }
              /* First occurrence wins even when its score is invalid. */
              seen[id] = true;
              previous = entries[id];
              valid = validGoal(match.gh) && validGoal(match.ga);
              continuous = previous && now >= previous.lastSeen &&
                  now - previous.lastSeen <= maxGapMs;

              if (!previous || !continuous || !previous.valid || !valid) {
                  entries[id] = {
                      gh: valid ? match.gh : null,
                      ga: valid ? match.ga : null,
                      status: match.status,
                      valid: valid,
                      lastSeen: now,
                      until: 0
                  };
                  continue;
              }

              decreased = match.gh < previous.gh || match.ga < previous.ga;
              increased = match.gh > previous.gh || match.ga > previous.ga;
              if (decreased) {
                  /* VAR/corrections, including redistribution, are never goals. */
                  previous.until = 0;
              } else if (increased && isLive(previous.status) &&
                      (isLive(match.status) || match.status === "FT" || match.status === "AET")) {
                  previous.until = now + durationMs;
              }
              /* An unchanged score (including a status change) never extends expiry. */
              previous.gh = match.gh;
              previous.ga = match.ga;
              previous.status = match.status;
              previous.valid = true;
              previous.lastSeen = now;
          }
      }

      function active(id, nowMillis) {
          var key = fixtureKey(id);
          var entry = key === null ? null : entries[key];
          return !!entry && entry.until > 0 && timestamp(nowMillis) < entry.until;
      }

      function expires(id) {
          var key = fixtureKey(id);
          var entry = key === null ? null : entries[key];
          /* The absolute deadline is stable even after expiry; absent/cancelled = 0. */
          return entry ? entry.until : 0;
      }

      return { observe: observe, active: active, expires: expires };
  }
  // END SHARED GOAL TRACKER

  // Center-only adapter: never feed shootout totals into the ordinary score tracker.
  function createCenterPenaltyTracker() {
    var tracker = createGoalTracker({durationMs: 20000, maxGapMs: 120000});
    var previous = null, firstUntil = 0, hadAttempts = false;
    function valid(n) { return typeof n === "number" && isFinite(n) && n >= 0 && Math.floor(n) === n; }
    return {
      observe: function (d, now) {
        var p = d.score && d.score.penalty || {};
        var continuous = previous && now >= previous.at && now - previous.at <= 120000;
        var scoreValid = valid(p.home) && valid(p.away), shooting = d.status === "P" || d.status === "PEN", firstSide = "";
        if (!continuous || !scoreValid || !shooting || p.home < previous.home || p.away < previous.away) firstUntil = 0;
        // A null score is not 0:0. The narrowly scoped first-kick exception uses
        // a new, explicitly marked source event against a prior P/no-attempt sample.
        if (continuous && previous.status === "P" && previous.noAttempts && shooting && scoreValid &&
            (p.home === 1 && p.away === 0 || p.home === 0 && p.away === 1) && Array.isArray(d.events)) {
          var kicks = d.events.filter(isShootoutEvent), side = p.home === 1 ? "home" : "away";
          if (kicks.length === 1 && kicks[0].type === "Goal" && kicks[0].detail === "Penalty" && eventSide(d, kicks[0]) === side) {
            firstUntil = now + 20000; firstSide = side;
          }
        }
        tracker.observe([{id: id, gh: p.home, ga: p.away, status: d.status === "P" ? "LIVE" : d.status === "PEN" ? "FT" : "NS"}], now);
        if (scoreValid && (p.home > 0 || p.away > 0) || Array.isArray(d.events) && d.events.some(isShootoutEvent)) hadAttempts = true;
        previous = {at: now, status: d.status, home: p.home, away: p.away,
          noAttempts: !!(!hadAttempts && d.score && d.score.penalty === null && Array.isArray(d.events) && !d.events.some(isShootoutEvent))};
        return firstSide;
      },
      active: function (key, now) { return String(key) === String(id) && (tracker.active(key, now) || now < firstUntil); },
      expires: function (key) { return String(key) === String(id) ? Math.max(tracker.expires(key), firstUntil) : 0; }
    };
  }
  function regularGoalEvents(d, side) {
    return ((d && d.events) || []).filter(function (e) {
      if (e.type !== "Goal" || e.detail === "Missed Penalty" || isShootoutEvent(e)) return false;
      var actor = eventSide(d, e), scorer = e.detail === "Own Goal" && actor ? (actor === "home" ? "away" : "home") : actor;
      return scorer === side;
    });
  }
  function confirmedPenaltyGoal(d, previous, side) {
    var before = regularGoalEvents(previous, side), after = regularGoalEvents(d, side);
    var delta = d.goals[side] - previous.goals[side];
    var penalties = function (events) { return events.filter(function (e) { return e.detail === "Penalty"; }).length; };
    // Require a score-aligned event delta; late historical metadata cannot invent the type.
    return before.length === previous.goals[side] && after.length === d.goals[side] && penalties(after) - penalties(before) === delta;
  }
  function completedGoalCount(d) {
    return ((d && d.events) || []).filter(function (e) { return e.type === "Goal" && e.detail !== "Missed Penalty" && !isShootoutEvent(e) && e.p && String(e.p).trim() && e.m != null; }).length;
  }
  function observeCenter(d, now) {
    if (document.hidden) { resetCenterGoalAlert(); syncClockAnchor(d, now); return; }
    var g = d.goals || {}, old = data && data.goals || {};
    centerGoalTracker.observe([{id: id, gh: g.home, ga: g.away, status: d.status}], now);
    var firstPenaltySide = centerPenaltyTracker.observe(d, now);
    var shootout = d.status === "P" || d.status === "PEN", tracker = shootout ? centerPenaltyTracker : centerGoalTracker;
    var score = shootout ? (d.score && d.score.penalty || {}) : g, previous = shootout ? (data && data.score && data.score.penalty || {}) : old;
    var allowed = data && (shootout ? data.status === "P" : isLive(data) && data.status !== "P" && (isLive(d) && d.status !== "P" || d.status === "FT" || d.status === "AET"));
    var h = firstPenaltySide ? firstPenaltySide === "home" : score.home > previous.home, a = firstPenaltySide ? firstPenaltySide === "away" : score.away > previous.away;
    if (allowed && tracker.active(id, now) && (h || a) && (firstPenaltySide || score.home >= previous.home && score.away >= previous.away)) {
      goalSeenExpiry = (shootout ? "P:" : "G:") + tracker.expires(id) + ":" + score.home + ":" + score.away;
      var sides = [h ? "home" : "", a ? "away" : ""].filter(Boolean);
      goalTeamText = sides.map(function (side) { return names[d[side].name] || d[side].name; }).join(" و ");
      goalKindText = shootout ? "ركلة ترجيح" : sides.every(function (side) { return confirmedPenaltyGoal(d, data, side); }) ? "ركلة جزاء" : "";
      if (!shootout) pendingGoal = {home: h || !!(pendingGoal && pendingGoal.home), away: a || !!(pendingGoal && pendingGoal.away), expected: Math.max(completedGoalCount(data), pendingGoal ? pendingGoal.expected : 0) + (g.home - old.home) + (g.away - old.away)};
    }
    if ((data && (g.home < old.home || g.away < old.away)) || now - lastOk > 120000 || ["NS", "TBD", "P", "PEN"].indexOf(d.status) >= 0) pendingGoal = null;
    if (pendingGoal && completedGoalCount(d) >= pendingGoal.expected) pendingGoal = null;
    syncClockAnchor(d, now);
  }
  function syncGoalAlert() {
    clearTimeout(goalTimer); goalTimer = null;
    var now = Date.now(), tracker = data && (data.status === "P" || data.status === "PEN") ? centerPenaltyTracker : centerGoalTracker;
    var active = !document.hidden && tracker.active(id, now);
    var badge = root.querySelector(".mc-goal-alert"), header = root.querySelector(".mc-head");
    var text = "⚽ GOAL!" + (goalTeamText ? " " + goalTeamText : "") + (goalKindText ? " · " + goalKindText : "");
    if (badge) { badge.hidden = !active; if (active && badge.textContent !== text) badge.textContent = text; }
    if (header) header.classList.toggle("mc-new-goal", active);
    root.querySelectorAll(".mc-pending-goal").forEach(function (node) { node.hidden = document.hidden || !pendingGoal || !pendingGoal[node.getAttribute("data-pending-side")]; });
    if (active) {
      var expiry = tracker.expires(id);
      if (goalAnnouncer && goalSeenExpiry !== goalAnnounced) { goalAnnounced = goalSeenExpiry; goalAnnouncer.textContent = text; }
      goalTimer = setTimeout(syncGoalAlert, Math.max(1, expiry - now));
    }
  }
  function resetCenterGoalAlert() {
    centerGoalTracker = createGoalTracker({durationMs: 20000, maxGapMs: 120000});
    centerPenaltyTracker = createCenterPenaltyTracker();
    goalSeenExpiry = ""; goalAnnounced = ""; goalTeamText = ""; goalKindText = ""; pendingGoal = null;
    if (goalAnnouncer) goalAnnouncer.textContent = "";
    syncGoalAlert();
  }
  function syncClockAnchor(d, now) {
    var key = [d.status, d.elapsed, d.extra].join("|");
    if (!clockAnchor || clockAnchor.key !== key) clockAnchor = {key: key, at: now, elapsed: d.elapsed, extra: d.extra, status: d.status};
  }
  function updateMatchClock() {
    if (document.hidden || !data || !clockAnchor) return;
    var node = root.querySelector("[data-match-status]"); if (!node) return;
    var shown = data, elapsed = Number(clockAnchor.elapsed), extra = Number(clockAnchor.extra) || 0, advanced = 0;
    if (["1H", "2H", "ET", "LIVE"].indexOf(data.status) >= 0 && clockAnchor.elapsed != null && isFinite(elapsed) && elapsed >= 0) {
      var step = Math.min(2, Math.floor(Math.max(0, Date.now() - clockAnchor.at) / 60000));
      var limit = data.status === "1H" ? 45 : data.status === "2H" ? 90 : elapsed <= 105 && data.status === "ET" ? 105 : data.status === "ET" ? 120 : elapsed < 45 ? 45 : elapsed < 90 ? 90 : elapsed < 105 ? 105 : 120;
      shown = Object.assign({}, data);
      if (extra > 0) { shown.extra = extra + step; advanced = step; }
      else { shown.elapsed = Math.max(elapsed, Math.min(limit, elapsed + step)); advanced = shown.elapsed - elapsed; }
    }
    node.textContent = statusOf(shown)[0];
    node.title = advanced ? "دقيقة تقديرية بين تحديثات المصدر" : "";
    node.setAttribute("data-clock-estimated", advanced ? "true" : "false");
  }
  function startCenterRetry() {
    if (!timer) timer = setInterval(function () { if (!document.hidden) load().catch(function () {}); }, 60000);
  }
  function resumeCenter() {
    if (document.hidden) return;
    updateMatchClock();
    var interval = data && data.status === "NS" ? 300000 : data && isLive(data) ? 30000 : 60000;
    if (Date.now() - Math.max(lastOk, lastAttempt) >= interval || (!lastOk && !lastAttempt)) load().catch(startCenterRetry);
  }

  function load() {
    if (inFlight) return inFlight;
    lastAttempt = Date.now();
    inFlight = fetch(SERVER + "/match.json?id=" + id, {cache: "no-store"}).then(function (r) {
      if (r.status === 404) throw new Error("nf");
      if (!r.ok) throw new Error("err");
      return r.json();
    }).then(function (d) {
      var k = JSON.stringify(d, function (kk, v) { return kk === "generated" ? 0 : v; });
      observeCenter(d, Date.now());
      data = d; lastOk = Date.now();
      if (k !== lastKey) { lastKey = k; render(); }
      else { syncGoalAlert(); updateMatchClock(); }
      clearInterval(timer);
      if (isLive(d)) timer = setInterval(function () { if (!document.hidden) load().catch(function () {}); }, 30000);
      else if (d.status === "NS") timer = setInterval(function () { if (!document.hidden) load().catch(function () {}); }, 300000);
      else timer = null;
    }).then(function () { inFlight = null; }, function (e) { inFlight = null; throw e; });
    return inFlight;
  }
  if (!id) { root.innerHTML = "<div class='mc-err'>اختر مباراة من <a href='" + SITE + "/p/matches-today.html'>صفحة مباريات اليوم</a> لعرض تفاصيلها.</div>"; return; }
  goalAnnouncer = document.createElement("div"); goalAnnouncer.className = "mc-sr-only";
  goalAnnouncer.setAttribute("role", "status"); goalAnnouncer.setAttribute("aria-live", "polite"); goalAnnouncer.setAttribute("aria-atomic", "true"); document.body.appendChild(goalAnnouncer);
  setInterval(updateMatchClock, 1000);
  document.addEventListener("visibilitychange", function () { if (document.hidden) resetCenterGoalAlert(); else resumeCenter(); });
  window.addEventListener("pageshow", function (e) { if (e.persisted) resetCenterGoalAlert(); resumeCenter(); });
  window.addEventListener("online", resumeCenter);
  root.innerHTML = "<div class='mc-err'>جاري تحميل تفاصيل المباراة...</div>";
  var J = function (u) { return fetch(u).then(function (r) { return r.ok ? r.json() : {}; }).catch(function () { return {}; }); };
  Promise.all([J(NAMES_URL), J("https://nawaf737991-coder.github.io/fottballcia/names_ar.json"), J(TW_URL + "?t=" + Math.floor(Date.now() / 60000)), J(VID_URL + "?t=" + Math.floor(Date.now() / 60000))]).then(function (a) {
    var vd = ((a[3] || {}).matches || {})[id] || []; videos = vd.filter(function (v) { return /^[\w-]{11}$/.test(v.v || ""); }).slice(0, 2);
    var tw = a[2] || {}; tw = tw.matches || tw;
    tweets = ((tw[id] || []).map(function (x) { return typeof x === "string" ? {u: x} : x; })).filter(function (t) { return t && TW_RE.test(t.u || ""); }).slice(0, 12);
    var st2 = (a[1] && a[1].teams) || {}, ct = (a[1] && a[1].countries) || {};
    names = Object.assign({}, ct, st2, a[0] || {}); return load(); })
    .catch(function (e) { root.innerHTML = "<div class='mc-err'>" + (e.message === "nf" ? "هذه المباراة غير متاحة." : "تعذر تحميل المباراة الآن، ستتم إعادة المحاولة تلقائيًا.") + "<br><a href='" + SITE + "/p/matches-today.html'>العودة لمباريات اليوم</a></div>"; if (e.message !== "nf") startCenterRetry(); });
})();
