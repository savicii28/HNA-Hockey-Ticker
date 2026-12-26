#!/usr/bin/env python3
"""Mirror HNA's own live standings page into standings.json, and write
team_divisions.json (team name -> current division key).

No local win/loss math, no hardcoded roster list: each division's table is
found by its own id="standingsNNNNNN" attribute, where NNNNNN is the same
divID already used by build_leaders.py/build_goalies.py. If HNA moves a team
to a different division mid-season, this follows automatically next run,
since team names are read straight from whichever table they appear under.
"""
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_leaders import make_driver  # reuse proven stealth Selenium setup

URL = "https://www.hna.com/leagues/standings.cfm?leagueID=5761&clientID=2296"
OUT_STANDINGS = Path("/home/stevesavan/hna-feed/standings.json")
OUT_DIVISIONS = Path("/home/stevesavan/hna-feed/team_divisions.json")
TZ = ZoneInfo("America/New_York")

DIVID_TO_KEY = {
    "135368": "1",
    "135370": "2A",
    "135372": "3A",
    "135377": "3B",
    "135376": "4A",
    "135369": "4B",
    "135374": "5A",
    "135379": "5B",
}
DIVISION_KEY_ORDER = ["1", "2A", "3A", "3B", "4A", "4B", "5A", "5B"]
REQUIRED_COLUMNS = ["W", "L", "T", "OTL", "PTS"]
TABLE_ID_RE = re.compile(r"^standings(\d+)$")


def log(msg):
    print("%s %s" % (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg))


def _header_index(table):
    thead = table.find("thead")
    ths = thead.find_all("th") if thead else table.find_all("th")
    col_index = {}
    for i, th in enumerate(ths):
        label = th.get_text(strip=True).upper()
        if label:
            col_index[label] = i
    if not all(k in col_index for k in REQUIRED_COLUMNS):
        return None
    return col_index


def wait_for_page(driver, timeout=40):
    end = time.time() + timeout
    while time.time() < end:
        html = driver.page_source
        if "challenge-container" in html:
            time.sleep(1)
            continue
        if 'id="standings' in html:
            return html
        time.sleep(1)
    return None


def parse_standings(html):
    soup = BeautifulSoup(html, "html.parser")
    divisions = {}
    team_divisions = {}
    tables_seen = 0
    tables_matched = 0

    for table in soup.find_all("table"):
        tid = table.get("id", "")
        m = TABLE_ID_RE.match(tid)
        if not m:
            continue
        tables_seen += 1
        classes = table.get("class") or []
        if "DTFC_Cloned" in classes:
            continue
        key = DIVID_TO_KEY.get(m.group(1))
        if key is None:
            continue
        col_index = _header_index(table)
        if col_index is None:
            continue
        tables_matched += 1
        name_idx = col_index.get("TEAM", 0)
        need_idx = max(col_index.values())
        tbody = table.find("tbody")
        trs = tbody.find_all("tr") if tbody else table.find_all("tr")
        rows = []
        for tr in trs:
            tds = tr.find_all("td")
            if len(tds) <= need_idx:
                continue
            try:
                name_cell = tds[name_idx]
                name_span = name_cell.find("span", class_="d-sm-inline")
                name = (name_span.get_text(strip=True) if name_span
                        else name_cell.get_text(strip=True))
                if not name:
                    continue
                gp = None
                if "GP" in col_index:
                    gp_text = tds[col_index["GP"]].get_text(strip=True)
                    gp = int(gp_text) if gp_text else None
                w = int(tds[col_index["W"]].get_text(strip=True) or 0)
                l = int(tds[col_index["L"]].get_text(strip=True) or 0)
                t = int(tds[col_index["T"]].get_text(strip=True) or 0)
                otl = int(tds[col_index["OTL"]].get_text(strip=True) or 0)
                pts = int(tds[col_index["PTS"]].get_text(strip=True) or 0)
            except (ValueError, IndexError):
                continue
            rows.append({"team": name, "gp": gp, "w": w, "l": l, "t": t, "otl": otl, "pts": pts})
            team_divisions[name] = key
        if rows:
            divisions.setdefault(key, [])
            divisions[key].extend(rows)

    log("Diagnostics: saw %d candidate tables, %d matched required columns, %d divisions parsed" % (
        tables_seen, tables_matched, len(divisions)))
    return divisions, team_divisions


def main():
    log("=== build_standings_live.py starting ===")
    driver = make_driver()
    try:
        driver.get(URL)
        html = wait_for_page(driver)
        if html is None:
            log("ERROR: standings page never loaded a usable table")
            Path("/home/stevesavan/hna-feed/debug_standings_dump.html").write_text(
                driver.page_source, encoding="utf-8")
            return 1
        divisions, team_divisions = parse_standings(html)
        if not divisions:
            Path("/home/stevesavan/hna-feed/debug_standings_dump.html").write_text(
                html, encoding="utf-8")
    finally:
        driver.quit()

    if not divisions:
        log("ERROR: parsed 0 divisions -- aborting, not overwriting standings.json. "
            "See debug_standings_dump.html")
        return 1

    now = datetime.now(TZ)
    out_divisions = []
    seen_keys = set()
    for key in DIVISION_KEY_ORDER:
        teams = divisions.get(key)
        if teams:
            out_divisions.append({"key": key, "title": key, "teams": teams})
            seen_keys.add(key)
    for key, teams in divisions.items():
        if key not in seen_keys and teams:
            out_divisions.append({"key": key, "title": key, "teams": teams})

    OUT_STANDINGS.parent.mkdir(parents=True, exist_ok=True)
    with open(OUT_STANDINGS, "w", encoding="utf-8") as f:
        json.dump({
            "as_of": now.strftime("%-m/%-d"),
            "as_of_time": now.strftime("%-I:%M%p"),
            "divisions": out_divisions,
        }, f, indent=1)

    with open(OUT_DIVISIONS, "w", encoding="utf-8") as f:
        json.dump(team_divisions, f, indent=1, sort_keys=True)

    total_teams = sum(len(d["teams"]) for d in out_divisions)
    log("Wrote standings.json (%d divisions, %d teams) and team_divisions.json (%d teams)" % (
        len(out_divisions), total_teams, len(team_divisions)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
