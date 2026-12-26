#!/usr/bin/env python3
"""Scrape HNA player scoring stats from hna.com (AWS WAF-protected) via a
headless Chromium browser, and build leaders.json (top 5 per division) and
team-leaders.json (top 5 per team).
"""
import json
import re
import shutil
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
from selenium import webdriver
from selenium.common.exceptions import NoSuchElementException
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By

TZ = ZoneInfo("America/New_York")
BASE = ("https://www.hna.com/leagues/stats_hockey.cfm?clientid=2296"
        "&leagueID=5761&divID=%s&statType=Player&printPage=0")

DIVISIONS = [
    ("1", "135368"),
    ("2A", "135370"),
    ("3A", "135372"),
    ("3B", "135377"),
    ("4A", "135376"),
    ("4B", "135369"),
    ("5A", "135374"),
    ("5B", "135379"),
]

DIVISION_TITLE_OVERRIDES = {
    "2A": "2",
}

ABBR_TO_TEAM = {
    "CHFS": "Chiefs", "MTBL": "Meatballs", "MITY": "Mighty Drunks", "JKS": "Lumberjacks",
    "JCHK": "Jackhawks", "PZZA": "N. Pizza", "FBLD": "Fireblades", "CRUZ": "Cruisers",
    "HATS": "Hatricks", "STYX": "Styx",
    "GLAC": "Glaciers", "KRKN": "Kraken", "IDOG": "Ice Dogs", "SHAM": "Shamrocks",
    "SCUM": "Pond Scum", "REBL": "Rebels",
    "MRTN": "Martians", "PRAN": "Piranhas 1", "GRIZ": "Grizzlies",
    "HAT2": "Hatricks 2", "BLST": "Blast",
    "STMP": "Stampede", "GADE": "Renegades", "BERA": "Berea Bombers", "HZRD": "Hazard",
    "HURR": "Hurricanes", "PIR2": "Piranhas 2",
    "CCCH": "Cuyahoga County Club Hockey", "JABS": "Jabs", "CRUS": "Crusaders",
    "PLAT": "Pucking Platypus", "BUZZ": "Buzzards", "JETS": "Jets",
    "FWLY": "Fighting Walleye", "PIR": "Piranhas 3",
    "WLVE": "Wolves", "PNDA": "Trash Pandas", "SPID": "Spiders", "ALER": "Alers",
    "BOMB": "Bombers", "MAD": "Mad Hatters", "SMEN": "Shoremen",
    "OTTR": "Crooked River Otters", "STRM": "Storm", "DRGN": "Snow Dragons",
    "LAKE": "Lake Effect", "MOTL": "Mistakes on the Lake", "HONK": "Honkers",
}

FEED_DIR = Path("/home/stevesavan/hna-feed")
OUT_LEADERS = FEED_DIR / "leaders.json"
OUT_TEAM_LEADERS = FEED_DIR / "team-leaders.json"
LOG = FEED_DIR / "refresh_leaders.log"
CHROME_BIN = "/usr/bin/chromium"
CHROMEDRIVER_BIN = "/usr/bin/chromedriver"

def _normalize_name_case(name: str) -> str:
    if not name or not name.isupper():
        return name
    def cap_word(word: str) -> str:
        segs = re.split(r"([-'])", word)
        return "".join(s if s in ("-", "'") else (s[:1] + s[1:].lower()) for s in segs)
    return " ".join(cap_word(w) for w in name.split(" "))


def log(msg: str) -> None:
    line = "%s %s" % (datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S"), msg)
    print(line)
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def make_driver():
    opts = Options()
    opts.binary_location = CHROME_BIN
    opts.add_argument("--headless=new")
    opts.add_argument("--no-sandbox")
    opts.add_argument("--disable-dev-shm-usage")
    opts.add_argument("--disable-gpu")
    opts.add_argument("--window-size=1280,1200")
    opts.add_argument("--disable-blink-features=AutomationControlled")
    opts.add_experimental_option("excludeSwitches", ["enable-automation"])
    opts.add_experimental_option("useAutomationExtension", False)
    opts.add_argument(
        "--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
    )
    service = Service(CHROMEDRIVER_BIN)
    driver = webdriver.Chrome(service=service, options=opts)
    try:
        driver.execute_cdp_cmd("Page.addScriptToEvaluateOnNewDocument", {
            "source": "Object.defineProperty(navigator, 'webdriver', {get: () => undefined})"
        })
    except Exception:
        pass
    return driver


def wait_for_table(driver, timeout: int = 30) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if "challenge-container" not in driver.page_source:
            if parse_rows(driver.page_source):
                return True
        time.sleep(1)
    return False


def _cell_name(td) -> str:
    full = td.select_one("span.d-none.d-sm-block")
    if full:
        link = full.find("a")
        if link:
            txt = link.get_text(strip=True)
            if txt:
                return txt
        txt = full.get_text(strip=True)
        if txt:
            return txt
    order = td.get("data-order")
    if order and "," in order:
        last, _, first = order.partition(",")
        return (first.strip() + " " + last.strip()).strip()
    text = td.get_text(strip=True)
    n = len(text)
    if n and n % 2 == 0 and text[: n // 2] == text[n // 2 :]:
        return text[: n // 2]
    links = td.find_all("a")
    if links:
        return links[-1].get_text(strip=True)
    return text


def _cell_team(td) -> str:
    order = td.get("data-order")
    if order:
        return order.strip().upper()
    text = td.get_text(strip=True)
    n = len(text)
    if n and n % 2 == 0 and text[: n // 2] == text[n // 2 :]:
        text = text[: n // 2]
    return text.upper()


def parse_rows(html: str):
    soup = BeautifulSoup(html, "html.parser")
    target_table = soup.find("table", id="leaders")
    if target_table is None:
        best = None
        best_rows = 0
        for table in soup.find_all("table"):
            classes = table.get("class") or []
            if "DTFC_Cloned" in classes:
                continue
            headers = [th.get_text(strip=True) for th in table.find_all("th")]
            if any("P/G" in h for h in headers):
                n = len(table.find_all("tr"))
                if n > best_rows:
                    best, best_rows = table, n
        target_table = best
    if target_table is None:
        return []
    rows = []
    for tr in target_table.find_all("tr"):
        tds = tr.find_all("td")
        if len(tds) < 9:
            continue
        try:
            name = _normalize_name_case(_cell_name(tds[1]).strip())
            num = tds[2].get_text(strip=True)
            team_abbr = _cell_team(tds[4])
            gp = int(tds[5].get_text(strip=True))
            g = int(tds[6].get_text(strip=True))
            a = int(tds[7].get_text(strip=True))
            pts = int(tds[8].get_text(strip=True))
            ppg_text = tds[9].get_text(strip=True) if len(tds) > 9 else ""
            ppg = float(ppg_text) if ppg_text not in ("", "-") else None
        except (ValueError, IndexError):
            continue
        if not name or not team_abbr:
            continue
        rows.append({
            "name": name, "num": num, "team_abbr": team_abbr,
            "gp": gp, "g": g, "a": a, "pts": pts, "ppg": ppg,
        })
    return rows


def click_next(driver) -> bool:
    try:
        li = driver.find_element(By.CSS_SELECTOR, "li.paginate_button.next")
    except NoSuchElementException:
        return False
    cls = li.get_attribute("class") or ""
    if "disabled" in cls:
        return False
    try:
        a = li.find_element(By.TAG_NAME, "a")
    except NoSuchElementException:
        return False
    driver.execute_script("arguments[0].click();", a)
    time.sleep(2)
    return True


def fetch_division(driver, div_id: str):
    url = BASE % div_id
    driver.get(url)
    if not wait_for_table(driver):
        log("WARNING: table did not render for divID=%s" % div_id)
        return []
    all_rows = []
    pages = 0
    while True:
        all_rows.extend(parse_rows(driver.page_source))
        pages += 1
        if pages > 20:
            log("WARNING: hit page-count safety cap for divID=%s" % div_id)
            break
        if not click_next(driver):
            break
    return all_rows


def main() -> int:
    log("=== build_leaders.py starting ===")
    driver = make_driver()
    by_division = {}
    by_team = {}
    unknown_abbrs = set()
    try:
        for key, div_id in DIVISIONS:
            log("Fetching division %s (divID=%s)" % (key, div_id))
            rows = fetch_division(driver, div_id)
            log("  got %d raw rows" % len(rows))
            players = []
            for r in rows:
                team_name = ABBR_TO_TEAM.get(r["team_abbr"])
                if not team_name:
                    unknown_abbrs.add(r["team_abbr"])
                    continue
                p = {
                    "name": r["name"], "num": r["num"], "gp": r["gp"],
                    "g": r["g"], "a": r["a"], "pts": r["pts"], "ppg": r["ppg"],
                    "team": team_name,
                }
                players.append(p)
                by_team.setdefault(team_name, []).append(p)
            players.sort(key=lambda p: (-p["pts"], -p["g"]))
            by_division[key] = players
    finally:
        driver.quit()

    if unknown_abbrs:
        log("WARNING: unrecognized team abbreviations seen: %s" % ", ".join(sorted(unknown_abbrs)))

    total_players = sum(len(v) for v in by_division.values())
    if total_players == 0:
        log("ERROR: zero players parsed across all divisions -- aborting without touching output files")
        return 1

    now = datetime.now(TZ)
    as_of = "%d/%d" % (now.month, now.day)
    as_of_time = now.strftime("%I:%M%p").lstrip("0")

    divisions_out = []
    for key, _div_id in DIVISIONS:
        players = by_division.get(key, [])[:5]
        title = DIVISION_TITLE_OVERRIDES.get(key, key)
        divisions_out.append({"key": key, "title": title, "players": players})
    leaders_doc = {"as_of": as_of, "as_of_time": as_of_time, "divisions": divisions_out}

    if OUT_LEADERS.exists():
        shutil.copy(OUT_LEADERS, OUT_LEADERS.with_name(OUT_LEADERS.name + ".bak-autoupdate"))
    with open(OUT_LEADERS, "w", encoding="utf-8") as f:
        json.dump(leaders_doc, f, indent=2)
    log("Wrote %s (%d players across %d divisions)" % (
        OUT_LEADERS, sum(len(d["players"]) for d in divisions_out), len(divisions_out)))

    teams_out = []
    for team_name in sorted(by_team.keys()):
        plist = sorted(by_team[team_name], key=lambda p: (-p["pts"], -p["g"]))[:5]
        teams_out.append({"team": team_name, "players": plist})
    team_leaders_doc = {"as_of": as_of, "as_of_time": as_of_time, "teams": teams_out}

    if OUT_TEAM_LEADERS.exists():
        shutil.copy(OUT_TEAM_LEADERS, OUT_TEAM_LEADERS.with_name(OUT_TEAM_LEADERS.name + ".bak-autoupdate"))
    with open(OUT_TEAM_LEADERS, "w", encoding="utf-8") as f:
        json.dump(team_leaders_doc, f, indent=2)
    log("Wrote %s (%d teams)" % (OUT_TEAM_LEADERS, len(teams_out)))

    log("=== build_leaders.py done ===")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
