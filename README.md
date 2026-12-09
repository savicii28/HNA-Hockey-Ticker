# HNA Hockey Ticker

A combined LEDMatrix (https://github.com/ChuckBuilds/LEDMatrix) plugin that scrolls Hockey North America (HNA) hockey data across five display modes on a single plugin instance:

- hna_recent / hna_upcoming -- scrolling game cards (scores, schedule)
- hna_leaders -- league-wide top scorers by division
- hna_standings -- division standings
- team_leaders -- top scorers per team
- hna_goalies -- league-wide top goalies by division (SV pct, then wins, then GAA)

This is tailored to one specific HNA league (8 divisions: 1, 2A, 3A, 3B, 4A, 4B, 5A, 5B) and one specific set of team names/logos. It's built to be reused directly by anyone else in the same HNA league, or as a reference for adapting to a different one (see "Adapting to another league" below).

## Requirements

- A working LEDMatrix install (this plugin targets LEDMatrix core 2.0.0+)
- Python 3 with:
  - selenium
  - beautifulsoup4
- Chromium + a matching chromedriver, installed at:
  - /usr/bin/chromium
  - /usr/bin/chromedriver
  (the scrapers use headless Chromium to get past HNA's bot protection; if your system has them elsewhere, edit CHROME_BIN / CHROMEDRIVER_BIN near the top of scrapers/build_leaders.py and scrapers/build_goalies.py)
- A folder of team logo PNGs, named by a lowercase-hyphen "slug" of the team name (e.g. mighty-drunks.png, n-pizza.png) -- not included in this repo

## Installing the display plugin

Via the LEDMatrix web UI (recommended): Settings -> Plugins -> Add Custom Repository, paste this repo's URL:

https://github.com/savicii28/HNA-Hockey-Ticker

The installer expects manifest.json at the repo root, which is where it lives.

Manually: clone this repo directly into your LEDMatrix plugin-repos folder:

git clone https://github.com/savicii28/HNA-Hockey-Ticker.git /path/to/LEDMatrix/plugin-repos/hna-hockey-ticker

Either way, this only installs the display plugin. It reads from five JSON files it does not generate itself -- the scrapers below produce those.

## Setting up the data feed

1. Copy the scrapers/ folder somewhere on your Pi, e.g. ~/hna-feed/.
2. Install the Python dependencies:

   pip3 install --break-system-packages selenium beautifulsoup4

3. Run each script once by hand to confirm it works and to seed the initial JSON files:

   python3 ~/hna-feed/build_leaders.py     # writes leaders.json and team-leaders.json
   python3 ~/hna-feed/build_goalies.py     # writes goalies.json
   ~/hna-feed/run_cards.sh                 # writes cards.json and standings.json

4. Schedule them with cron -- see scrapers/crontab.example for the exact schedule this was built and tested against (Monday-Friday, clustered in the 11am hour, each offset a few minutes apart to avoid hammering HNA's site at once). Edit the paths in it to match where you put the scrapers/ folder, then:

   crontab -e
   (paste in the edited lines)

## Configuring the plugin

In your LEDMatrix config/config.json, the plugin's settings live under the "hna-hockey-ticker" key, matching config_schema.json. Point each *_data_file setting at wherever your scrapers write their JSON, and *_logo_dir at your logo folder. Each display mode has its own <mode>_enabled toggle, and each division/team has its own <mode>_show_<key> toggle so you can hide ones you don't care about.

Notable settings:
- leaders_count / teamleaders_count / goalies_count (1-10): how many players/goalies to list per division or team
- goalies_only_divisions_playing_today / leaders_only_divisions_playing_today / standings_only_divisions_playing_today: hide a division's data unless it has a game on today's schedule
- *_show_as_of: append a trailing "AS OF [date]" card whenever the underlying data is more than a day old (automatic staleness indicator if a scrape fails)

## Adapting to another HNA league

The scrapers are hardcoded to this league's clientid/leagueID and division IDs (see the DIVISIONS list near the top of build_leaders.py and build_goalies.py), and to this league's team names (ABBR_TO_TEAM and the cards_show_team_* / teamleaders_show_team_* toggles in config_schema.json). To point this at a different HNA league:

1. Find your league's clientid, leagueID, and each division's divID from your league's own stats pages on hna.com.
2. Update the DIVISIONS list and base URLs in build_leaders.py and build_goalies.py (and build_cards.py for schedules/standings).
3. Update ABBR_TO_TEAM and your team logo folder to match your own league's teams.
4. Add/remove the per-team and per-division toggle entries in config_schema.json to match.

## Credits

Built for a custom 512x32 LED matrix ticker running LEDMatrix, reading from Hockey North America (hna.com) public stats pages.
