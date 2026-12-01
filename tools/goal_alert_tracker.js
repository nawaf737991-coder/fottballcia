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

// GOAL_TRACKER_EXPORTS
if (typeof module !== "undefined" && module.exports) {
    module.exports = createGoalTracker;
    module.exports.createGoalTracker = createGoalTracker;
}
