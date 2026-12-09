#!/usr/bin/env python3
"""
Incrementally detects overtime-loss (OTL) games from the HNA schedules page
and adds them to ot_losses.json, so OT losses no longer need to be tracked
by hand.

schedules.cfm only shows a rolling window of recent + upcoming games (not
the full season), so this script is meant to run regularly (e.g. daily)
and ADD newly-seen OT losses on top of whatever is already in
ot_losses.json -- it never recomputes/overwrites the file from scratch.
A sidecar file (ot_losses_seen_games.json) tracks which gameIDs have
already been counted, so re-running never double-counts the same game.
"""
import json
import re
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, "/home/stevesavan/hna-feed")
from build_leaders import make_driver  # reuse proven stealth Selenium setup

from bs4 import BeautifulSoup

URL = "https://www.hna.com/leagues/schedules.cfm?leagueID=5761&clientID=2296"
FEED_DIR = Path("/home/stevesavan/hna-feed")
OT_FILE = FEED_DIR / "ot_losses.json"
SEEN_FILE = FEED_DIR / "ot_losses_seen_games.json"
LOG = FEED_DIR / "refresh_ot_losses.log"

GAME_ID_RE = re.compile(r"gameID=(\d+)")


def log(msg: str) -> None:
    from datetime import datetime
    from zoneinfo import ZoneInfo
    line = "%s %s" % (
        datetime.now(ZoneInfo("America/New_York")).strftime("%Y-%m-%d %H:%M:%S"),
        msg,
    )
    print(line)
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def _team_name(td) -> str:
    span = td.find("span", class_="d-sm-inline")
    if span:
        a = span.find("a")
        if a:
            txt = a.get_text(strip=True)
            if txt:
                return txt
    a = td.find("a")
    return a.get_text(strip=True) if a else ""


def parse_games(html: str):
    soup = BeautifulSoup(html, "html.parser")
    games = []
    for tr in soup.find_all("tr"):
        tds = tr.find_all("td")
        if len(tds) < 6:
            continue
        link = tds[0].find("a", href=True)
        badge = tds[0].find("span", class_="badge-primary")
        if link is None or badge is None:
            continue
        m = GAME_ID_RE.search(link["href"])
        if not m:
            continue
        game_id = m.group(1)
        result_text = re.sub(r"\s+", "", badge.get_text())
        if not result_text.startswith("Final"):
            continue  # not a completed game
        away = _team_name(tds[2])
        home = _team_name(tds[4])
        try:
            away_score = int(tds[3].get_text(strip=True))
            home_score = int(tds[5].get_text(strip=True))
        except (ValueError, IndexError):
            continue
        if not away or not home:
            continue
        games.append({
            "game_id": game_id,
            "away": away,
            "home": home,
            "away_score": away_score,
            "home_score": home_score,
            "suffix": result_text[len("Final"):],  # "" or "/OT" etc.
        })
    return games


def main() -> int:
    log("=== build_ot_losses.py starting ===")
    driver = make_driver()
    try:
        driver.get(URL)
        time.sleep(6)
        html = driver.page_source
    finally:
        driver.quit()

    games = parse_games(html)
    log("parsed %d completed games from current schedule window" % len(games))
    if not games:
        log("ERROR: zero completed games parsed -- aborting without touching ot_losses.json")
        return 1

    try:
        with open(SEEN_FILE, encoding="utf-8") as f:
            seen = set(json.load(f))
    except Exception:
        seen = set()

    try:
        with open(OT_FILE, encoding="utf-8") as f:
            counts = json.load(f)
    except Exception:
        counts = {}

    new_ot = 0
    for g in games:
        if g["game_id"] in seen:
            continue
        seen.add(g["game_id"])
        if not g["suffix"]:
            continue  # plain regulation result
        if g["away_score"] == g["home_score"]:
            log("skipping ambiguous tie-with-suffix game_id=%s (%s %s @ %s %s, suffix=%r)"
                % (g["game_id"], g["away"], g["away_score"], g["home"], g["home_score"], g["suffix"]))
            continue
        loser = g["away"] if g["away_score"] < g["home_score"] else g["home"]
        counts[loser] = counts.get(loser, 0) + 1
        new_ot += 1
        log("new OT/non-regulation loss: %s lost game_id=%s (%s %d @ %s %d, suffix=%r)"
            % (loser, g["game_id"], g["away"], g["away_score"], g["home"], g["home_score"], g["suffix"]))

    log("found %d new OT/non-regulation losses this run" % new_ot)

    if new_ot:
        if OT_FILE.exists():
            shutil.copy(OT_FILE, OT_FILE.with_name(OT_FILE.name + ".bak-autoupdate"))
        with open(OT_FILE, "w", encoding="utf-8") as f:
            json.dump(counts, f, indent=1, sort_keys=True)
        log("Updated %s: %s" % (OT_FILE, counts))
    else:
        log("No changes to %s" % OT_FILE)

    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump(sorted(seen), f, indent=1)

    log("=== build_ot_losses.py done ===")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
