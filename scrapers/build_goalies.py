#!/usr/bin/env python3
"""Scrape HNA goalie stats from hna.com (AWS WAF-protected) via a headless
Chromium browser, and build goalies.json (top 5 per division, ranked by
SV% desc, then wins desc, then GAA asc).

Column positions are read from the table's own <thead> labels (GP, W, L, T,
OTL, SO, GAA, SV%) rather than hardcoded indices, since HNA's page renders a
different number of columns depending on whether "Show More" detail columns
are expanded -- a fresh/headless browser session always starts collapsed.
"""
import json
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
        "&leagueID=5761&divID=%s&statType=Goalie&printPage=0")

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
OUT_GOALIES = FEED_DIR / "goalies.json"
LOG = FEED_DIR / "refresh_goalies.log"
CHROME_BIN = "/usr/bin/chromium"
CHROMEDRIVER_BIN = "/usr/bin/chromedriver"

REQUIRED_COLUMNS = ["GP", "W", "L", "T", "OTL", "SO", "GAA", "SV%"]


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
    return td.get_text(strip=True)


def _cell_team(td) -> str:
    order = td.get("data-order")
    if order:
        return order.strip().upper()
    return td.get_text(strip=True).upper()


def _header_index(table):
    """Map column label (upper-cased) -> td index, read straight from the
    table's own <thead>. Returns None if the header shape isn't recognized
    (missing a required stat column) so callers can bail out loudly instead
    of silently misreading columns.
    """
    thead = table.find("thead")
    if thead is None:
        return None
    ths = thead.find_all("th")
    col_index = {}
    for i, th in enumerate(ths):
        label = th.get_text(strip=True).upper()
        if label:
            col_index[label] = i
    if not all(k in col_index for k in REQUIRED_COLUMNS):
        return None
    return col_index


def parse_rows(html: str):
    soup = BeautifulSoup(html, "html.parser")
    target_table = soup.find("table", id="leaders")
    col_index = _header_index(target_table) if target_table is not None else None
    if col_index is None:
        # fallback: scan every table for one whose header row has our
        # required goalie columns, in case the id changes or there's more
        # than one "leaders" table on the page
        best_table, best_cols, best_rows = None, None, 0
        for table in soup.find_all("table"):
            if "DTFC_Cloned" in (table.get("class") or []):
                continue
            ci = _header_index(table)
            if ci is None:
                continue
            n = len(table.find_all("tr"))
            if n > best_rows:
                best_table, best_cols, best_rows = table, ci, n
        target_table, col_index = best_table, best_cols
    if target_table is None or col_index is None:
        return []

    name_idx = col_index.get("GOALIE", 1)
    team_idx = col_index.get("TEAM", name_idx + 1)
    need_idx = max(col_index.values())

    tbody = target_table.find("tbody")
    trs = tbody.find_all("tr") if tbody is not None else target_table.find_all("tr")

    rows = []
    for tr in trs:
        tds = tr.find_all("td")
        if len(tds) <= need_idx:
            continue
        try:
            name = _cell_name(tds[name_idx]).strip()
            team_abbr = _cell_team(tds[team_idx])
            gp = int(tds[col_index["GP"]].get_text(strip=True))
            w = int(tds[col_index["W"]].get_text(strip=True))
            l = int(tds[col_index["L"]].get_text(strip=True))
            t = int(tds[col_index["T"]].get_text(strip=True))
            otl = int(tds[col_index["OTL"]].get_text(strip=True))
            so = int(tds[col_index["SO"]].get_text(strip=True))
            gaa_text = tds[col_index["GAA"]].get_text(strip=True)
            gaa = float(gaa_text) if gaa_text not in ("", "-") else None
            svp_text = tds[col_index["SV%"]].get_text(strip=True)
            svp = float(svp_text) if svp_text not in ("", "-") else None
        except (ValueError, IndexError):
            continue
        if not name or not team_abbr:
            continue
        rows.append({
            "name": name, "team_abbr": team_abbr, "gp": gp, "w": w, "l": l,
            "t": t, "otl": otl, "so": so, "gaa": gaa, "svp": svp,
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


def _rank_key(g):
    svp = g["svp"] if g["svp"] is not None else -1.0
    gaa = g["gaa"] if g["gaa"] is not None else 999.0
    return (-svp, -g["w"], gaa)


def main() -> int:
    log("=== build_goalies.py starting ===")
    driver = make_driver()
    by_division = {}
    unknown_abbrs = set()
    try:
        for key, div_id in DIVISIONS:
            log("Fetching division %s (divID=%s)" % (key, div_id))
            rows = fetch_division(driver, div_id)
            log("  got %d raw rows" % len(rows))
            goalies = []
            for r in rows:
                team_name = ABBR_TO_TEAM.get(r["team_abbr"])
                if not team_name:
                    unknown_abbrs.add(r["team_abbr"])
                    continue
                g = {
                    "name": r["name"], "team": team_name, "gp": r["gp"],
                    "w": r["w"], "l": r["l"], "t": r["t"], "otl": r["otl"],
                    "so": r["so"], "gaa": r["gaa"], "svp": r["svp"],
                }
                goalies.append(g)
            goalies.sort(key=_rank_key)
            by_division[key] = goalies
    finally:
        driver.quit()

    if unknown_abbrs:
        log("WARNING: unrecognized team abbreviations seen: %s" % ", ".join(sorted(unknown_abbrs)))

    total_goalies = sum(len(v) for v in by_division.values())
    if total_goalies == 0:
        log("ERROR: zero goalies parsed across all divisions -- aborting without touching output files")
        return 1

    now = datetime.now(TZ)
    as_of = "%d/%d" % (now.month, now.day)
    as_of_time = now.strftime("%I:%M%p").lstrip("0")

    divisions_out = []
    for key, _div_id in DIVISIONS:
        goalies = by_division.get(key, [])[:10]
        title = DIVISION_TITLE_OVERRIDES.get(key, key)
        divisions_out.append({"key": key, "title": title, "goalies": goalies})
    goalies_doc = {"as_of": as_of, "as_of_time": as_of_time, "divisions": divisions_out}

    if OUT_GOALIES.exists():
        shutil.copy(OUT_GOALIES, OUT_GOALIES.with_name(OUT_GOALIES.name + ".bak-autoupdate"))
    with open(OUT_GOALIES, "w", encoding="utf-8") as f:
        json.dump(goalies_doc, f, indent=2)
    log("Wrote %s (%d goalies across %d divisions)" % (
        OUT_GOALIES, sum(len(d["goalies"]) for d in divisions_out), len(divisions_out)))

    log("=== build_goalies.py done ===")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
