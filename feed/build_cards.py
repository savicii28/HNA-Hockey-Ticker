#!/usr/bin/env python3
import re, json, os, urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

BASE = "https://www.esportsdesk.com/webcalSched.cfm?clientID=2296&leagueID=5761&monthID=0&selectedTeamID=%s&selectedOfficialID=0&gameType=&yearID="
SOURCES = [
    {"url": BASE % "div_135370",
     "teams": ["Cruisers", "N. Pizza", "Hatricks", "Fireblades", "Jackhawks", "Styx"]},
    {"url": BASE % "div_135372", "teams": ["Glaciers"]},
    {"url": BASE % "div_135376", "teams": ["Renegades", "Berea Bombers"]},
    {"url": BASE % "div_135369", "teams": ["Fighting Walleye"]},
]
TZ = ZoneInfo("America/New_York")
OUT = "/home/stevesavan/hna-feed/cards.json"
CONFIG_PATH = "/home/stevesavan/LEDMatrix/config/config.json"

def schedule_window_days():
    """(days_back, days_ahead): how far to look for a team's last completed
    game and next upcoming game. Configurable from the plugin's config UI
    (Schedule section -> Days Back / Days Ahead); falls back to the
    historical fixed 10-day window if the config can't be read or doesn't
    set them yet."""
    try:
        with open(CONFIG_PATH) as cf:
            cfg = json.load(cf)
        sched = (cfg.get("hna-hockey-ticker") or {}).get("schedule") or {}
        days_back = float(sched.get("days_back", 10))
        days_ahead = float(sched.get("days_ahead", 10))
        return days_back, days_ahead
    except Exception:
        return 10.0, 10.0
SCORE = re.compile(r"^(.*?)\s*\((\d+)\)\s+at\s+(.*?)\s*\((\d+)\)\s*$")
PLAIN = re.compile(r"^(.*?)\s+at\s+(.*?)\s*$")

def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "ledmatrix-ticker/1.0 (personal use)"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read().decode("utf-8", "replace")

def parse(text):
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"\n[ \t]", "", text)
    events, cur = {}, None
    for line in text.split("\n"):
        if line == "BEGIN:VEVENT":
            cur = {}
        elif line == "END:VEVENT":
            if cur and "UID" in cur and "DTSTART" in cur:
                events[cur["UID"]] = cur
            cur = None
        elif cur is not None and ":" in line:
            k, v = line.split(":", 1)
            cur[k.split(";")[0]] = v
    return list(events.values())

def slug(name):
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")

def load(url):
    games = []
    for e in parse(fetch(url)):
        try:
            start = datetime.strptime(e["DTSTART"], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        except (KeyError, ValueError):
            continue
        s = re.sub(r"^GAME\s*-\s*", "", e.get("SUMMARY", ""))
        s = re.sub(r"\s*-\s*Cleveland\s*$", "", s).replace("\\,", ",").strip()
        m = SCORE.match(s)
        if m:
            away, a, home, h = m.group(1), int(m.group(2)), m.group(3), int(m.group(4))
        else:
            p = PLAIN.match(s)
            if not p:
                continue
            away, home, a, h = p.group(1), p.group(2), None, None
        loc = e.get("LOCATION", "").replace("\\,", ",").strip()
        games.append({"uid": e["UID"], "start": start, "away": away, "home": home, "a": a, "h": h, "loc": loc})
    games.sort(key=lambda g: g["start"])
    return games

ALL_URL = BASE % ""

def standings_lookup():
    try:
        d = json.load(open(STAND_OUT))
    except Exception:
        return {}
    out = {}
    for div in d.get("divisions", []):
        for t in div.get("teams", []):
            # Straight passthrough of HNA's own W/L/T/OTL columns -- no math.
            # A team with no ties and no OT losses reads as plain "W-L". The
            # moment either one is non-zero, show all four numbers (W-L-T-OTL)
            # explicitly rather than a bare 3rd number, which would be
            # ambiguous about whether it's a tie or an OT loss.
            w = int(t.get("w", 0))
            l = int(t.get("l", 0))
            ties = int(t.get("t", 0))
            otl = int(t.get("otl", 0))
            if ties or otl:
                out[t["team"].lower()] = "%d-%d-%d-%d" % (w, l, ties, otl)
            else:
                out[t["team"].lower()] = "%d-%d" % (w, l)
    return out

def add_other_games(chosen, tracked, now, games):
    today_iso = now.astimezone(TZ).strftime("%Y-%m-%d")
    yesterday_iso = (now.astimezone(TZ) - timedelta(days=1)).strftime("%Y-%m-%d")
    recs = records_for(games)
    recs.update(standings_lookup())
    for g in games:
        if g["uid"] in chosen:
            continue
        if g["away"].lower() in tracked or g["home"].lower() in tracked:
            continue
        iso = g["start"].astimezone(TZ).strftime("%Y-%m-%d")
        if iso not in (today_iso, yesterday_iso):
            continue
        g["status"] = status_of(g, now)
        g["recs"] = recs
        chosen[g["uid"]] = g

def records_for(games):
    rec = {}
    for g in games:
        rec.setdefault(g["away"].lower(), [0, 0, 0])
        rec.setdefault(g["home"].lower(), [0, 0, 0])
    for g in games:
        if g["a"] is None:
            continue
        for name, mine, theirs in ((g["away"], g["a"], g["h"]), (g["home"], g["h"], g["a"])):
            r = rec[name.lower()]
            if mine > theirs:
                r[0] += 1
            elif mine < theirs:
                r[1] += 1
            else:
                r[2] += 1
    return {k: "%d-%d-%d" % tuple(v) for k, v in rec.items()}

def is_past(g, now):
    return g["a"] is not None or g["start"] < now - timedelta(hours=3)

def status_of(g, now):
    if g["a"] is not None:
        return "final"
    if g["start"] < now - timedelta(hours=3):
        return "pending"
    return "upcoming"

DIV_KEYS = {"div_135370": "2A", "div_135372": "3A", "div_135376": "4A", "div_135369": "4B"}
STAND_OUT = OUT.replace("cards.json", "standings.json")
OT_FILE = OUT.replace("cards.json", "ot_losses.json")

ROSTERS = {
    "1": {"Mighty Drunks", "Meatballs", "Chiefs", "Lumberjacks"},
    "2A": {"Jackhawks", "N. Pizza", "Fireblades", "Cruisers", "Hatricks", "Styx"},
    "3A": {"Glaciers", "Kraken", "Ice Dogs", "Shamrocks", "Pond Scum", "Rebels"},
    "3B": {"Martians", "Piranhas 1", "Grizzlies", "Hatricks 2", "Blast"},
    "4A": {"Stampede", "Renegades", "Berea Bombers", "Hazard", "Hurricanes", "Piranhas 2"},
    "4B": {"Cuyahoga County Club Hockey", "Jabs", "Crusaders", "Pucking Platypus", "Buzzards", "Jets", "Fighting Walleye", "Piranhas 3"},
    "5A": {"Wolves", "Trash Pandas", "Spiders", "Alers", "Bombers", "Mad Hatters", "Shoremen"},
    "5B": {"Crooked River Otters", "Storm", "Snow Dragons", "Lake Effect", "Mistakes on the Lake", "Honkers"},
}

TEAM_DIVISIONS_FILE = "/home/stevesavan/hna-feed/team_divisions.json"


def _load_live_divisions():
    try:
        with open(TEAM_DIVISIONS_FILE) as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return {}


LIVE_TEAM_DIVISIONS = _load_live_divisions()


def division_of(name):
    live = LIVE_TEAM_DIVISIONS.get(name)
    if live:
        return live
    for k, roster in ROSTERS.items():
        if name in roster:
            return k
    return ""

def standings_for(games, ot, roster=None):
    t = {}
    for g in games:
        for n in (g["away"], g["home"]):
            t.setdefault(n, {"team": n, "gp": 0, "w": 0, "l": 0, "t": 0, "otl": 0, "gf": 0, "ga": 0})
    for g in games:
        if g["a"] is None:
            continue
        for n, mine, theirs in ((g["away"], g["a"], g["h"]), (g["home"], g["h"], g["a"])):
            r = t[n]
            r["gp"] += 1
            r["gf"] += mine
            r["ga"] += theirs
            if mine > theirs:
                r["w"] += 1
            elif mine < theirs:
                r["l"] += 1
            else:
                r["t"] += 1
    for n, r in t.items():
        k = min(int(ot.get(n, 0) or 0), r["l"])
        r["l"] -= k
        r["otl"] = k
        r["pts"] = 2 * r["w"] + r["t"] + r["otl"]
    rows = t.values()
    if roster:
        rows = [r for r in rows if r["team"] in roster]
    return sorted(rows, key=lambda r: (-r["pts"], -r["w"], -(r["gf"] - r["ga"]), -r["gf"], r["team"]))

def write_standings(div_games, now):
    try:
        ot = json.load(open(OT_FILE))
    except Exception:
        ot = {}
    local = now.astimezone(TZ)
    merged = {k: {"key": k, "teams": standings_for(div_games[k], ot, ROSTERS.get(k))} for k in div_games if div_games.get(k)}
    try:
        existing = json.load(open(STAND_OUT)).get("divisions", [])
    except Exception:
        existing = []
    for d in existing:
        k = d.get("key")
        if k not in merged:
            merged[k] = d
    order = ["1", "2A", "3A", "3B", "4A", "4B", "5A", "5B"]
    keys = [k for k in order if k in merged] + [k for k in merged if k not in order]
    divs = [merged[k] for k in keys]
    tmp = STAND_OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"as_of": local.strftime("%-m/%-d"), "as_of_time": local.strftime("%-I:%M%p"), "divisions": divs}, f, indent=1)
    os.replace(tmp, STAND_OUT)
    print("standings written: %d divisions" % len(divs))

TRACKED_TEAMS = ["Cruisers", "N. Pizza", "Hatricks", "Fireblades", "Jackhawks", "Styx",
                 "Glaciers", "Renegades", "Berea Bombers", "Fighting Walleye"]

def main():
    now = datetime.now(timezone.utc)
    tracked = {t.lower() for t in TRACKED_TEAMS}
    try:
        all_games = load(ALL_URL)
    except Exception as ex:
        print("Feed fetch failed (%s); keeping the existing cards.json" % ex)
        return
    if not all_games:
        print("No games found; keeping the old cards.json")
        return
    recs = records_for(all_games)
    recs.update(standings_lookup())
    chosen = {}
    ALL_TEAMS = sorted({t for roster in ROSTERS.values() for t in roster})
    days_back, days_ahead = schedule_window_days()
    WINDOW_BACK = timedelta(days=days_back)
    WINDOW_AHEAD = timedelta(days=days_ahead)
    for team in ALL_TEAMS:
        mine = [g for g in all_games if team.lower() in (g["away"].lower(), g["home"].lower())]
        past = [g for g in mine if is_past(g, now)]
        nxt = [g for g in mine if not is_past(g, now)]
        if past and now - past[-1]["start"] <= WINDOW_BACK:
            g = past[-1]
            g["status"] = status_of(g, now)
            g["recs"] = recs
            chosen[g["uid"]] = g
        if nxt and nxt[0]["start"] - now <= WINDOW_AHEAD:
            g = nxt[0]
            g["status"] = status_of(g, now)
            g["recs"] = recs
            chosen[g["uid"]] = g

    if not chosen:
        print("No games found within the 10-day window; keeping the old cards.json")
        return
    order = {"final": 0, "pending": 1, "upcoming": 2}
    cards = []
    for g in sorted(chosen.values(), key=lambda g: (order[g["status"]], g["start"])):
        local = g["start"].astimezone(TZ)
        recs2 = g["recs"]
        cards.append({
            "uid": g["uid"], "status": g["status"],
            "away": g["away"], "home": g["home"],
            "away_logo": slug(g["away"]), "home_logo": slug(g["home"]),
            "away_score": g["a"], "home_score": g["h"],
            "away_record": recs2.get(g["away"].lower()), "home_record": recs2.get(g["home"].lower()),
            "away_tracked": g["away"].lower() in tracked, "home_tracked": g["home"].lower() in tracked,
            "division": division_of(g["away"]) or division_of(g["home"]),
            "divisions": sorted({d for d in (division_of(g["away"]), division_of(g["home"])) if d}),
            "time": local.strftime("%-I:%M%p"), "date": local.strftime("%b %-d"),
            "iso": local.strftime("%Y-%m-%d"), "date_short": local.strftime("%-m/%-d"), "location": g["loc"],
        })
    tmp = OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"updated": now.isoformat(), "cards": cards}, f, indent=2)
    os.replace(tmp, OUT)

    # Full past+future schedule per team (not just nearest past/next game),
    # for the "Team Schedule" display section. Reuses the same already-fetched
    # all_games/recs -- no extra network calls.
    FULL_OUT = OUT.replace("cards.json", "full_schedule.json")
    full_teams = {}
    for team in ALL_TEAMS:
        mine = [g for g in all_games if team.lower() in (g["away"].lower(), g["home"].lower())]
        team_cards = []
        for g in sorted(mine, key=lambda g: g["start"]):
            st = status_of(g, now)
            local = g["start"].astimezone(TZ)
            team_cards.append({
                "uid": g["uid"], "status": st,
                "away": g["away"], "home": g["home"],
                "away_logo": slug(g["away"]), "home_logo": slug(g["home"]),
                "away_score": g["a"], "home_score": g["h"],
                "away_record": recs.get(g["away"].lower()), "home_record": recs.get(g["home"].lower()),
                "away_tracked": True, "home_tracked": True,
                "division": division_of(g["away"]) or division_of(g["home"]),
                "divisions": sorted({d for d in (division_of(g["away"]), division_of(g["home"])) if d}),
                "time": local.strftime("%-I:%M%p"), "date": local.strftime("%b %-d"),
                "iso": local.strftime("%Y-%m-%d"), "date_short": local.strftime("%-m/%-d"), "location": g["loc"],
            })
        full_teams[slug(team)] = team_cards
    tmp2 = FULL_OUT + ".tmp"
    with open(tmp2, "w", encoding="utf-8") as f:
        json.dump({"updated": now.isoformat(), "teams": full_teams}, f, indent=1)
    os.replace(tmp2, FULL_OUT)
    print("full_schedule written: %d teams" % len(full_teams))

    try:
        full_div_games = {k: [g for g in all_games if g["away"] in roster or g["home"] in roster] for k, roster in ROSTERS.items()}
        # standings.json is now owned by build_standings_live.py (scraped straight
    # from HNA's own standings page). Local computation here is disabled so it
    # doesn't clobber that file.
    # write_standings(full_div_games, now)
    except Exception as ex:
        print("Standings skipped (%s)" % ex)
    for c in cards:
        ar, hr = c["away_record"] or "-", c["home_record"] or "-"
        if c["status"] == "final":
            print("FINAL    %s (%s) %s - %s %s (%s)  %s" % (c["away"], ar, c["away_score"], c["home_score"], c["home"], hr, c["date_short"]))
        else:
            print("%-8s %s (%s) at %s (%s)  %s %s  %s" % (c["status"].upper(), c["away"], ar, c["home"], hr, c["date_short"], c["time"], c["location"]))

main()
