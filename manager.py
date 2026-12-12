"""
HNA Hockey Ticker plugin for LEDMatrix.

Combines the HNA hockey displays into one installable plugin, each as its
own display_mode on the same manager:
  - hna_recent / hna_upcoming : scrolling game cards (cards.json)
  - hna_leaders               : league-wide top scorers by division (leaders.json)
  - hna_standings             : division standings (standings.json)
  - team_leaders              : top scorers per team (team-leaders.json)
  - hna_goalies               : league-wide top goalies by division (goalies.json)

Each mode keeps its own independent config (namespaced cards_*, leaders_*,
standings_*, teamleaders_*, goalies_*), its own ScrollHelper, and its own cached
scrolling image -- they do not share state with each other, so turning one
off or changing its settings has no effect on the others.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from PIL import Image, ImageDraw, ImageFont

from src.common.scroll_helper import ScrollHelper
from src.plugin_system.base_plugin import BasePlugin

WHITE = (255, 255, 255)
GOLD = (255, 200, 0)
GREY = (170, 170, 170)
DIM = (110, 110, 110)
GREEN = (0, 220, 0)
YELLOW = (255, 235, 0)
ORANGE = (255, 120, 0)
STANDINGS_ORANGE = (255, 140, 0)
LBLUE = (110, 200, 255)

TEAM_COLOR_HEX = {
    "alers": ("0000ff", "038753"),
    "berea-bombers": ("0000ff", "ffffff"),
    "blast": ("0000ff", "015ea7"),
    "bombers": ("0000ff", "ffffff"),
    "buzzards": ("3e399e", "fc0909"),
    "chiefs": ("0000ff", "fec526"),
    "crooked-river-otters": ("0000ff", "ff4c00"),
    "cruisers": ("009bac", "ffdd00"),
    "crusaders": ("9d00ff", "ffffff"),
    "cuyahoga-county-club-hockey": ("ff0000", "ffffff"),
    "fighting-walleye": ("ff0000", "ffffff"),
    "fireblades": ("ff0000", "ffde00"),
    "glaciers": ("0000ff", "93c6ed"),
    "grizzlies": ("bc955a", "ffffff"),
    "hatricks": ("ff671b", "bdbbbb"),
    "hatricks-2": ("ff671b", "bdbbbb"),
    "hazard": ("f49021", "567e00"),
    "honkers": ("e7551e", "ffffff"),
    "hurricanes": ("ce1126", "a4a9ad"),
    "ice-dogs": ("7f0700", "f20017"),
    "jabs": ("0000ff", "af1e2d"),
    "jackhawks": ("b4975a", "bdbbbb"),
    "jets": ("0000ff", "a2aaad"),
    "kraken": ("0000ff", "99d9d9"),
    "lake-effect": ("5a147e", "0a93af"),
    "lumberjacks": ("0093b2", "fdb827"),
    "mad-hatters": ("015629", "ffffff"),
    "martians": ("bc9d6e", "fe0003"),
    "meatballs": ("006b14", "d6362f"),
    "mighty-drunks": ("6101ab", "006b65"),
    "mistakes-on-the-lake": ("0000ff", "ec0000"),
    "n-pizza": ("c60f2d", "ffffff"),
    "piranhas-1": ("14b5eb", "b6b6b8"),
    "piranhas-2": ("14b5eb", "b6b6b8"),
    "piranhas-3": ("14b5eb", "b6b6b8"),
    "pond-scum": ("037748", "a5c198"),
    "pucking-platypus": ("0000ff", "c90000"),
    "rebels": ("0000ff", "f15d22"),
    "renegades": ("0000ff", "fec526"),
    "shamrocks": ("007640", "ffffff"),
    "shoremen": ("e55f35", "a7a59b"),
    "snow-dragons": ("2775aa", "68caf2"),
    "spiders": ("c60f2d", "ffffff"),
    "stampede": ("dc813a", "d0d2d4"),
    "storm": ("0000ff", "d20c1f"),
    "styx": ("0000ff", "038753"),
    "trash-pandas": ("89f336", "b4b4b4"),
    "wolves": ("028192", "b4b4b4"),
}


def _hex_to_rgb(h: str):
    h = h.strip().lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))

TEAL = (0, 200, 180)
FONT_FILE = Path(__file__).resolve().parents[2] / "assets" / "fonts" / "PressStart2P-Regular.ttf"
DEFAULT_LOGO_DIR = Path(__file__).resolve().parent / "assets" / "logos"
LOOP_HOLD_SECONDS = 1.0
LEADERS_DIV_ORDER = ["1", "2A", "3A", "3B", "4A", "4B", "5A", "5B"]
DIVISION_TITLE_OVERRIDES = {"2A": "2"}
STANDINGS_SHORT_NAMES = {
    "Cuyahoga County Club Hockey": "Cuyahoga",
    "Pucking Platypus": "Platypus",
    "Fighting Walleye": "Walleye",
    "Mistakes on the Lake": "Mistakes",
    "Crooked River Otters": "Otters",
}


class HnaHockeyTickerPlugin(BasePlugin):

    # ======================================================================
    # shared stateless helpers (identical in all original plugins)
    # ======================================================================
    @staticmethod
    def _width(text: str, font) -> int:
        try:
            return int(round(font.getlength(text)))
        except Exception:
            l, _t, r, _b = font.getbbox(text)
            return int(r - l)

    @staticmethod
    def _abbr(name: str) -> str:
        words = re.findall(r"[A-Za-z0-9]+", name or "")
        if not words:
            return "?"
        if len(words) == 1:
            return words[0][:3].upper()
        return "".join(w[0] for w in words)[:3].upper()

    @staticmethod
    def _slug(name: str) -> str:
        return re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")

    # ======================================================================
    # construction
    # ======================================================================
    def __init__(self, plugin_id, config, display_manager, cache_manager, plugin_manager):
        super().__init__(plugin_id, config, display_manager, cache_manager, plugin_manager)
        self.W = int(display_manager.width)
        self.H = int(display_manager.height)
        self._active_mode: Optional[str] = None
        self.config = self._flatten_config(self.config)
        self._read_config()

        # ---- cards (hna_recent / hna_upcoming) ----
        self.cards_scroll = ScrollHelper(self.W, self.H, logger=self.logger)
        self._cards_apply_scroll_speed()
        self._cards_list: List[Dict[str, Any]] = []
        self._cards_mtime: Optional[float] = None
        self._cards_logos: Dict[str, Path] = {}
        self._cards_fonts: Dict[Any, Any] = {}
        self._cards_cycle_complete = False
        self._cards_complete_at = 0.0
        self._cards_mode = None
        self._cards_dur_cache: Dict[Any, float] = {}
        self._cards_load_cards(force=True)

        # ---- leaders (hna_leaders) ----
        self.leaders_scroll = ScrollHelper(self.W, self.H, logger=self.logger)
        self._leaders_apply_scroll_speed()
        self._leaders_data: Dict[str, Any] = {}
        self._leaders_mtime: Optional[float] = None
        self._leaders_fonts: Dict[Any, Any] = {}
        self._leaders_logos: Dict[str, Path] = {}
        self._leaders_cycle_complete = False
        self._leaders_complete_at = 0.0
        self._leaders_dur_cache: Dict[Any, float] = {}
        self._leaders_load_data(force=True)

        # ---- standings (hna_standings) ----
        self.standings_scroll = ScrollHelper(self.W, self.H, logger=self.logger)
        self._standings_apply_scroll_speed()
        self._standings_cards: List[Dict[str, Any]] = []
        self._standings_mtime: Optional[float] = None
        self._standings_logos: Dict[str, Path] = {}
        self._standings_fonts: Dict[Any, Any] = {}
        self._standings_cycle_complete = False
        self._standings_complete_at = 0.0
        self._standings_dur_cache: Dict[Any, float] = {}
        self._standings_rf = None
        self._standings_bf = None
        self._standings_load_cards(force=True)

        # ---- team leaders (team_leaders) ----
        self.teamleaders_scroll = ScrollHelper(self.W, self.H, logger=self.logger)
        self._teamleaders_apply_scroll_speed()
        self._teamleaders_data: Dict[str, Any] = {}
        self._teamleaders_mtime: Optional[float] = None
        self._teamleaders_fonts: Dict[Any, Any] = {}
        self._teamleaders_logos: Dict[str, Path] = {}
        self._teamleaders_cycle_complete = False
        self._teamleaders_complete_at = 0.0
        self._teamleaders_dur_cache: Dict[Any, float] = {}
        self._teamleaders_load_data(force=True)

        # ---- goalies (hna_goalies) ----
        self.goalies_scroll = ScrollHelper(self.W, self.H, logger=self.logger)
        self._goalies_apply_scroll_speed()
        self._goalies_data: Dict[str, Any] = {}
        self._goalies_mtime: Optional[float] = None
        self._goalies_fonts: Dict[Any, Any] = {}
        self._goalies_logos: Dict[str, Path] = {}
        self._goalies_cycle_complete = False
        self._goalies_complete_at = 0.0
        self._goalies_dur_cache: Dict[Any, float] = {}
        self._goalies_load_data(force=True)

        # ---- team schedule (hna_team_schedule) ----
        # Full past+future schedule for whichever teams are toggled on, in
        # the same card style as Schedule -- reuses _cards_card_image and the
        # _cards_logos/_cards_fonts caches directly.
        self.tsched_scroll = ScrollHelper(self.W, self.H, logger=self.logger)
        self._tsched_apply_scroll_speed()
        self._tsched_teams: Dict[str, List[Dict[str, Any]]] = {}
        self._tsched_mtime: Optional[float] = None
        self._tsched_cycle_complete = False
        self._tsched_complete_at = 0.0
        self._tsched_dur_cache: Dict[Any, float] = {}
        self._tsched_load_data(force=True)

        self.enable_scrolling = True  # tells the display controller to run the fast scroll loop
        self.logger.info(
            "HNA Hockey Ticker ready: display %dx%d, %d cards, %d standings-divisions, %d team-leader-teams",
            self.W, self.H, len(self._cards_list),
            len(self._standings_shown_cards()), len(self._teamleaders_shown_teams()),
        )

    # ======================================================================
    # config (namespaced per mode)
    # ======================================================================
    _CONFIG_SECTION_PREFIX = {
        "schedule": "cards",
        "scoring_leaders": "leaders",
        "standings": "standings",
        "team_leaders": "teamleaders",
        "goalies": "goalies",
        "team_schedule": "tsched",
    }

    def _flatten_config(self, raw: Dict[str, Any]) -> Dict[str, Any]:
        """Translate the nested, UI-friendly config shape (schedule/leaders/
        standings/team_leaders/goalies sections, each its own drill-down
        card in the config UI) into the flat prefixed-key shape every method
        in this file already reads directly from self.config (e.g.
        "cards_show_team_x", "leaders_count"). A top-level key that isn't one
        of these section names passes through unchanged, so a config saved
        before this nesting existed keeps working.
        """
        if not isinstance(raw, dict):
            return raw
        flat: Dict[str, Any] = {}
        for k, v in raw.items():
            prefix = self._CONFIG_SECTION_PREFIX.get(k)
            if prefix and isinstance(v, dict):
                for sub_k, sub_v in v.items():
                    flat[f"{prefix}_{sub_k}"] = sub_v
            else:
                flat[k] = v
        return flat

    def _read_config(self) -> None:
        c = self.config

        # ---- cards ----
        self.cards_enabled = bool(c.get("cards_enabled", True))
        self.cards_data_file = Path(c.get("cards_data_file") or "/home/stevesavan/hna-feed/cards.json")
        self.cards_logo_dir = Path(c.get("cards_logo_dir") or str(DEFAULT_LOGO_DIR))
        self.logger.warning(f"[DEBUG] cards_logo_dir resolved to: {self.cards_logo_dir} (glaciers.png mtime: {(self.cards_logo_dir / 'glaciers.png').stat().st_mtime if (self.cards_logo_dir / 'glaciers.png').exists() else 'MISSING'})")
        self.cards_item_gap = int(c.get("cards_item_gap", 40))
        self.cards_element_gap = int(c.get("cards_element_gap", 16))
        self.cards_logo_trim = {str(x).lower() for x in (c.get("cards_logo_trim") or [])}
        self.cards_logo_sizes = {str(k).lower(): int(v) for k, v in (c.get("cards_logo_sizes") or {}).items()}
        self.cards_logo_max_w = int(c.get("cards_logo_max_width", 44))
        self.cards_pixels_per_frame = max(0.1, min(5.0, float(c.get("cards_pixels_per_frame", 1))))
        self.cards_frame_hold = max(1, min(10, int(c.get("cards_frame_hold", 2))))
        self.cards_show_records = bool(c.get("cards_show_records", True))
        self.cards_show_opp_records = bool(c.get("cards_show_opponent_records", True))
        self.cards_show_recent = bool(c.get("cards_show_recent", True))
        self.cards_show_upcoming = bool(c.get("cards_show_upcoming", True))
        self.cards_max_duration = float(c.get("cards_max_duration_seconds", 600))

        # ---- leaders ----
        self.leaders_enabled = bool(c.get("leaders_enabled", True))
        self.leaders_data_file = Path(c.get("leaders_data_file") or "/home/stevesavan/hna-feed/leaders.json")
        self.leaders_logo_dir = Path(c.get("leaders_logo_dir") or str(DEFAULT_LOGO_DIR))
        self.leaders_count = max(1, min(10, int(c.get("leaders_count", 5))))
        self.leaders_show_as_of = bool(c.get("leaders_show_as_of", True))
        self.leaders_show_extra = bool(c.get("leaders_show_extra_stats", True))
        self.leaders_item_gap = int(c.get("leaders_item_gap", 40))
        self.leaders_element_gap = int(c.get("leaders_element_gap", 16))
        self.leaders_frame_hold = max(1, min(10, int(c.get("leaders_frame_hold", 1))))
        self.leaders_pixels_per_frame = max(0.1, min(5.0, float(c.get("leaders_pixels_per_frame", 1.2))))
        self.leaders_max_duration = float(c.get("leaders_max_duration_seconds", 600))
        self.leaders_body_font = str(c.get("leaders_body_font", "") or "")
        self.leaders_rank_font = str(c.get("leaders_rank_font", "") or "")
        self.leaders_only_divisions_playing_today = bool(c.get("leaders_only_divisions_playing_today", True))
        self.leaders_schedule_file = Path(c.get("leaders_schedule_file") or "/home/stevesavan/hna-feed/cards.json")
        self.leaders_schedule_rollover_minutes = int(c.get("leaders_day_rollover_minutes", 90))

        # ---- standings ----
        self.standings_enabled = bool(c.get("standings_enabled", True))
        self.standings_data_file = Path(c.get("standings_data_file") or "/home/stevesavan/hna-feed/standings.json")
        self.standings_logo_dir = Path(c.get("standings_logo_dir") or str(DEFAULT_LOGO_DIR))
        self.standings_item_gap = int(c.get("standings_item_gap", 40))
        self.standings_element_gap = int(c.get("standings_element_gap", 16))
        self.standings_logo_trim = {str(x).lower() for x in (c.get("standings_logo_trim") or [])}
        self.standings_logo_sizes = {str(k).lower(): int(v) for k, v in (c.get("standings_logo_sizes") or {}).items()}
        self.standings_logo_max_w = int(c.get("standings_logo_max_width", 44))
        self.standings_pixels_per_frame = max(0.1, min(5.0, float(c.get("standings_pixels_per_frame", 1.2))))
        self.standings_frame_hold = max(1, min(10, int(c.get("standings_frame_hold", 1))))
        self.standings_show_records = bool(c.get("standings_show_records", True))
        self.standings_show_opp_records = bool(c.get("standings_show_opponent_records", True))
        self.standings_show_cfg = tuple(sorted(
            (str(k), bool(v)) for k, v in c.items() if str(k).startswith("standings_show_")
        ))
        self.standings_body_font_name = str(c.get("standings_body_font") or "8x13.bdf")
        self.standings_rank_font_name = str(c.get("standings_rank_font") or "texgyre-27.bdf")
        self.standings_short_names = dict(STANDINGS_SHORT_NAMES)
        self.standings_short_names.update({str(k): str(v) for k, v in (c.get("standings_short_names") or {}).items()})
        self.standings_show_asof = bool(c.get("standings_show_as_of", True))
        self.standings_only_divisions_playing_today = bool(c.get("standings_only_divisions_playing_today", True))
        self.standings_schedule_file = Path(c.get("standings_schedule_file") or "/home/stevesavan/hna-feed/cards.json")
        self.standings_schedule_rollover_minutes = int(c.get("standings_day_rollover_minutes", 90))
        self.standings_max_duration = float(c.get("standings_max_duration_seconds", 600))

        # ---- team leaders ----
        self.teamleaders_enabled = bool(c.get("teamleaders_enabled", True))
        self.teamleaders_data_file = Path(c.get("teamleaders_data_file") or "/home/stevesavan/hna-feed/team-leaders.json")
        self.teamleaders_logo_dir = Path(c.get("teamleaders_logo_dir") or str(DEFAULT_LOGO_DIR))
        self.teamleaders_count = max(1, min(10, int(c.get("teamleaders_count", 5))))
        self.teamleaders_show_as_of = bool(c.get("teamleaders_show_as_of", True))
        self.teamleaders_show_extra = bool(c.get("teamleaders_show_extra_stats", True))
        self.teamleaders_item_gap = int(c.get("teamleaders_item_gap", 40))
        self.teamleaders_element_gap = int(c.get("teamleaders_element_gap", 16))
        self.teamleaders_frame_hold = max(1, min(10, int(c.get("teamleaders_frame_hold", 1))))
        self.teamleaders_pixels_per_frame = max(0.1, min(5.0, float(c.get("teamleaders_pixels_per_frame", 1.2))))
        self.teamleaders_max_duration = float(c.get("teamleaders_max_duration_seconds", 600))
        self.teamleaders_body_font = str(c.get("teamleaders_body_font", "") or "")
        self.teamleaders_rank_font = str(c.get("teamleaders_rank_font", "") or "")
        self.teamleaders_only_teams_playing_today = bool(c.get("teamleaders_only_teams_playing_today", True))
        self.teamleaders_schedule_file = Path(c.get("teamleaders_schedule_file") or "/home/stevesavan/hna-feed/cards.json")
        self.teamleaders_schedule_rollover_minutes = int(c.get("teamleaders_day_rollover_minutes", 90))

        # ---- goalies ----
        self.goalies_enabled = bool(c.get("goalies_enabled", True))
        self.goalies_data_file = Path(c.get("goalies_data_file") or "/home/stevesavan/hna-feed/goalies.json")
        self.goalies_logo_dir = Path(c.get("goalies_logo_dir") or str(DEFAULT_LOGO_DIR))
        self.goalies_count = max(1, min(10, int(c.get("goalies_count", 5))))
        self.goalies_show_as_of = bool(c.get("goalies_show_as_of", True))
        self.goalies_item_gap = int(c.get("goalies_item_gap", 40))
        self.goalies_element_gap = int(c.get("goalies_element_gap", 16))
        self.goalies_frame_hold = max(1, min(10, int(c.get("goalies_frame_hold", 1))))
        self.goalies_pixels_per_frame = max(0.1, min(5.0, float(c.get("goalies_pixels_per_frame", 1.2))))
        self.goalies_max_duration = float(c.get("goalies_max_duration_seconds", 600))
        self.goalies_body_font = str(c.get("goalies_body_font", "") or "")
        self.goalies_rank_font = str(c.get("goalies_rank_font", "") or "")
        self.goalies_only_divisions_playing_today = bool(c.get("goalies_only_divisions_playing_today", True))
        self.goalies_schedule_file = Path(c.get("goalies_schedule_file") or "/home/stevesavan/hna-feed/cards.json")
        self.goalies_schedule_rollover_minutes = int(c.get("goalies_day_rollover_minutes", 90))

        # ---- team schedule ----
        self.tsched_enabled = bool(c.get("tsched_enabled", True))
        self.tsched_data_file = Path(c.get("tsched_data_file") or "/home/stevesavan/hna-feed/full_schedule.json")
        self.tsched_item_gap = int(c.get("tsched_item_gap", 40))
        self.tsched_element_gap = int(c.get("tsched_element_gap", 16))
        self.tsched_frame_hold = max(1, min(10, int(c.get("tsched_frame_hold", 1))))
        self.tsched_pixels_per_frame = max(0.1, min(5.0, float(c.get("tsched_pixels_per_frame", 1.2))))
        self.tsched_max_duration = float(c.get("tsched_max_duration_seconds", 600))
        self.tsched_days_enabled = tuple(
            bool(c.get(f"tsched_show_day_{d}", True))
            for d in ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
        )

        # Which display modes this plugin actually rotates through, based on
        # the per-section enabled toggles above. The core reads this
        # (`plugin.modes`) instead of manifest.json's static list when it's
        # non-empty, so a disabled section's mode is simply never scheduled
        # -- no "NO X DATA" flash, nothing to skip over. Recomputed here so
        # it's current both at startup and after a config change; it takes
        # effect the next time the plugin is (re)registered, i.e. after a
        # service restart.
        mode_enabled = {
            "hna_recent": self.cards_enabled,
            "hna_upcoming": self.cards_enabled,
            "hna_standings": self.standings_enabled,
            "hna_leaders": self.leaders_enabled,
            "team_leaders": self.teamleaders_enabled,
            "hna_goalies": self.goalies_enabled,
            "hna_team_schedule": self.tsched_enabled,
        }
        base_modes = ["hna_recent", "hna_upcoming", "hna_standings", "hna_leaders", "team_leaders", "hna_goalies", "hna_team_schedule"]
        self.modes = [m for m in base_modes if mode_enabled.get(m, True)]

    def update(self) -> None:
        self._cards_load_cards()
        self._leaders_load_data()
        self._standings_load_cards()
        self._teamleaders_load_data()
        self._goalies_load_data()

    # ======================================================================
    # CARDS (hna_recent / hna_upcoming)
    # ======================================================================
    def _cards_apply_scroll_speed(self) -> None:
        if float(self.cards_pixels_per_frame).is_integer():
            self.cards_scroll.set_frame_based_scrolling(False)
            self.cards_scroll.set_pixels_per_frame(int(self.cards_pixels_per_frame))
        else:
            self.cards_scroll.set_frame_based_scrolling(True)
            self.cards_scroll.set_scroll_speed(self.cards_pixels_per_frame)
            self.cards_scroll.set_scroll_delay(max(0.001, self.cards_frame_hold * 0.01))

    def _cards_load_cards(self, force: bool = False) -> bool:
        try:
            mtime = self.cards_data_file.stat().st_mtime
        except OSError:
            return False
        if not force and mtime == self._cards_mtime:
            return False
        try:
            with open(self.cards_data_file, encoding="utf-8") as f:
                cards = json.load(f).get("cards", [])
        except Exception as ex:
            self.logger.warning("Could not read %s: %s", self.cards_data_file, ex)
            return False
        cards = self._cards_filter_other_games(cards)
        self._cards_mtime = mtime
        if cards == self._cards_list and self.cards_scroll.cached_image:
            return False
        self._cards_list = cards
        self.cards_scroll.clear_cache()
        return True

    def _cards_filter_other_games(self, cards):
        from datetime import datetime, timedelta
        today_iso = datetime.now().strftime("%Y-%m-%d")
        yesterday_iso = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
        out = []
        for c in cards:
            away_on = self.config.get("cards_show_team_" + (c.get("away_logo") or ""), False)
            home_on = self.config.get("cards_show_team_" + (c.get("home_logo") or ""), False)
            if away_on or home_on:
                out.append(c)
                continue
            iso = c.get("iso")
            if iso == today_iso and self.config.get("cards_show_other_today", True):
                out.append(c)
                continue
            if iso == yesterday_iso and self.config.get("cards_show_other_yesterday", True):
                out.append(c)
                continue
        return out

    def _cards_index_logos(self) -> Dict[str, Path]:
        out: Dict[str, Path] = {}
        try:
            for p in self.cards_logo_dir.iterdir():
                if p.suffix.lower() == ".png":
                    out[p.stem.lower()] = p
        except OSError as ex:
            self.logger.warning("Could not read logo folder %s: %s", self.cards_logo_dir, ex)
        return out

    def _cards_font(self, size: int):
        f = self._cards_fonts.get(size)
        if f is None:
            try:
                f = ImageFont.truetype(str(FONT_FILE), size)
            except Exception as ex:
                self.logger.warning("Font load failed (%s); using default", ex)
                f = ImageFont.load_default()
            self._cards_fonts[size] = f
        return f

    def _cards_logo_tile(self, key: str, name: str, size: int, max_w: Optional[int] = None) -> Image.Image:
        max_w = max_w or size
        path = self._cards_logos.get((key or "").lower())
        if path:
            try:
                im = Image.open(path).convert("RGBA")
                bb = im.getchannel("A").getbbox()
                if bb:
                    im = im.crop(bb)
                scale = min(max_w / im.width, size / im.height)
                im = im.resize((max(1, round(im.width * scale)), max(1, round(im.height * scale))), Image.LANCZOS)
                tile = Image.new("RGB", (im.width, size), (0, 0, 0))
                tile.paste(im, (0, (size - im.height) // 2), im)
                return tile
            except Exception as ex:
                self.logger.warning("Bad logo %s: %s", path, ex)
        tile = Image.new("RGB", (size, size), (0, 0, 0))
        d = ImageDraw.Draw(tile)
        d.fontmode = "1"
        d.rectangle([0, 0, size - 1, size - 1], outline=DIM)
        ab = self._abbr(name)
        f = self._cards_font(8)
        d.text(((size - self._width(ab, f)) // 2, (size - 8) // 2), ab, font=f, fill=WHITE)
        return tile

    def _cards_center_block(self, lines) -> Image.Image:
        fonts = [self._cards_record_font() if s == 6 else self._cards_font(s) for _t, s, _c in lines]
        widths = [self._width(t, f) for (t, _s, _c), f in zip(lines, fonts)]
        bw = max(widths + [1])
        total = sum(s for _t, s, _c in lines) + (len(lines) - 1)
        img = Image.new("RGB", (bw, self.H), (0, 0, 0))
        d = ImageDraw.Draw(img)
        d.fontmode = "1"
        y = max(0, (self.H - total) // 2)
        for (t, s, c), f, w in zip(lines, fonts, widths):
            oy = (-f.getbbox(t)[1]) if (s == 6 and t) else 0
            d.text(((bw - w) // 2, y + oy), t, font=f, fill=c)
            y += s + 1
        return img

    def _cards_full_height(self, tile: Image.Image) -> Image.Image:
        img = Image.new("RGB", (tile.width, self.H), (0, 0, 0))
        img.paste(tile, (0, (self.H - tile.height) // 2))
        return img

    def _cards_record_font(self):
        f = self._cards_fonts.get("rec")
        if f is None:
            name = str(self.config.get("cards_record_font") or "6x12.bdf")
            for sz in (12, 13, 11, 10, 9, 8):
                try:
                    f = ImageFont.truetype(str(FONT_FILE.parent / name), sz)
                    break
                except Exception:
                    f = None
            if f is None:
                bdf = FONT_FILE.parent / "4x6.bdf"
                for sz in (7, 6):
                    try:
                        cand = ImageFont.truetype(str(bdf), sz)
                        if 12 <= self._width("1-0-0", cand) <= 28:
                            f = cand
                            break
                    except Exception:
                        pass
            if f is None:
                f = self._cards_font(8)
            self._cards_fonts["rec"] = f
        return f

    def _cards_team_column(self, key: str, name: str, record: Optional[str]) -> Image.Image:
        size = max(8, min(self.H, int(self.cards_logo_sizes.get((key or "").lower(), self.H - 4))))
        logo = self._cards_logo_tile(key, name, size, max_w=max(size, self.cards_logo_max_w))
        if not (self.cards_show_records and record):
            col = Image.new("RGB", (logo.width, self.H), (0, 0, 0))
            col.paste(logo, (0, (self.H - size) // 2))
            return col
        f = self._cards_record_font()
        tw = self._width(record, f)
        bb = f.getbbox(record)
        col = Image.new("RGB", (max(logo.width, tw + 2), self.H), (0, 0, 0))
        col.paste(logo, ((col.width - logo.width) // 2, (self.H - size) // 2))
        d = ImageDraw.Draw(col)
        d.fontmode = "1"
        x = (col.width - tw) // 2
        y = (self.H - 1) - bb[3]
        for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            d.text((x + dx, y + dy), record, font=f, fill=(0, 0, 0))
        d.text((x, y), record, font=f, fill=WHITE)
        return col

    def _cards_nick(self, name):
        names = {str(k).lower(): str(v) for k, v in (self.config.get("cards_location_names") or {}).items()}
        return names.get((name or "").lower(), name)

    def _cards_rec(self, c, side):
        rec = c.get(side + "_record")
        if rec and not c.get(side + "_tracked", True) and not self.cards_show_opp_records:
            return None
        return rec

    def _cards_day_label(self, c):
        short = c.get("date_short") or c.get("date", "")
        iso = c.get("iso")
        if not iso:
            return short
        try:
            from datetime import datetime, timedelta
            d = datetime.strptime(iso, "%Y-%m-%d").date()
            n = (d - (datetime.now() - timedelta(minutes=int(self.config.get("cards_day_rollover_minutes", 90)))).date()).days
            if n == 0:
                try:
                    tm = datetime.strptime(str(c.get("time", "")).strip().upper(), "%I:%M%p")
                    if tm.hour >= int(self.config.get("cards_tonight_after_hour", 18)):
                        return "Tonight"
                except Exception:
                    pass
                return "Today"
            if n == 1:
                return "Tomorrow"
            if n == -1:
                return "Yesterday"
            if -int(self.config.get("cards_day_label_max_days", 6)) <= n <= -2:
                return d.strftime("%A")
            if 2 <= n <= int(self.config.get("cards_day_label_max_days", 6)):
                return d.strftime("%A")
        except Exception:
            pass
        return short

    def _cards_card_image(self, c: Dict[str, Any]) -> Image.Image:
        away = self._cards_team_column(c.get("away_logo", ""), c.get("away", ""), self._cards_rec(c, "away"))
        home = self._cards_team_column(c.get("home_logo", ""), c.get("home", ""), self._cards_rec(c, "home"))
        status = c.get("status")
        if status == "final":
            dl = self._cards_day_label(c)
            lines = [("FINAL", 8, GOLD), ("%s-%s" % (c.get("away_score"), c.get("home_score")), 12, WHITE), (dl, 8, GREY)]
        elif status == "pending":
            dl = self._cards_day_label(c)
            lines = [("SCORE", 8, GOLD), ("PENDING", 8, WHITE), (dl, 8, GREY)]
        else:
            dl = self._cards_day_label(c)
            loc = (c.get("location") or "").strip()
            loc = self._cards_nick(loc)
            if loc:
                ls = 8 if self._width(loc, self._cards_font(8)) <= int(self.config.get("cards_location_max_width", 96)) else 6
                mid_line = (loc, ls, GOLD)
            else:
                mid_line = ("VS", 8, GOLD)
            lines = [(c.get("time", ""), 8, WHITE), mid_line, (dl, 8, GREY)]
        mid = self._cards_center_block(lines)
        pad = 6
        img = Image.new("RGB", (away.width + pad + mid.width + pad + home.width, self.H), (0, 0, 0))
        img.paste(away, (0, (self.H - away.height) // 2))
        img.paste(mid, (away.width + pad, 0))
        img.paste(home, (away.width + pad + mid.width + pad, (self.H - home.height) // 2))
        return img

    def _cards_shown_cards(self, mode=None):
        if not self.cards_enabled:
            return []
        mode = mode or self._cards_mode
        out = []
        for c in self._cards_list:
            upcoming = c.get("status") == "upcoming"
            if mode == "hna_recent" and upcoming:
                continue
            if mode == "hna_upcoming" and not upcoming:
                continue
            if (upcoming and self.cards_show_upcoming) or (not upcoming and self.cards_show_recent):
                out.append(c)
        return out

    def _cards_feed_blocked(self) -> bool:
        try:
            with open(self.cards_data_file.parent / "status.json", encoding="utf-8") as f:
                return bool(json.load(f).get("blocked"))
        except Exception:
            return False

    def _cards_blocked_word(self, last_ok):
        from datetime import datetime, timedelta
        try:
            lo = datetime.fromisoformat(str(last_ok)).astimezone().replace(tzinfo=None)
            today = (datetime.now() - timedelta(minutes=int(self.config.get("cards_day_rollover_minutes", 120)))).date()
            n = (today - lo.date()).days
            if n <= 0:
                return "TODAY", lo
            if n == 1:
                return "YESTERDAY", lo
            if n <= int(self.config.get("cards_asof_weekday_days", 6)):
                return lo.strftime("%A").upper(), lo
            return "%d/%d" % (lo.month, lo.day), lo
        except Exception:
            return "", None

    def _cards_blocked_card(self) -> Image.Image:
        last_ok = None
        try:
            with open(self.cards_data_file.parent / "status.json", encoding="utf-8") as f:
                last_ok = json.load(f).get("last_ok")
        except Exception:
            last_ok = None
        word, lo = self._cards_blocked_word(last_ok) if last_ok else ("", None)
        font = None
        try:
            name = str(self.config.get("cards_blocked_font") or "8x13.bdf")
            for sz in (13, 12, 14, 11, 10, 9, 8):
                try:
                    font = ImageFont.truetype(str(FONT_FILE.parent / name), sz)
                    break
                except Exception:
                    font = None
        except Exception:
            font = None
        if not word or font is None:
            text = str(self.config.get("cards_blocked_message") or "HNA FEED BLOCKED")
            font = self._cards_font(8)
            img = Image.new("RGB", (self._width(text, font) + 24, self.H), (0, 0, 0))
            d = ImageDraw.Draw(img)
            d.fontmode = "1"
            d.text((12, max(0, (self.H - 8) // 2)), text, font=font, fill=(255, 70, 70))
            return img
        lines = ["AS OF " + word, lo.strftime("%-I:%M%p")]
        bb = font.getbbox("Hg")
        lh = max(bb[3] - bb[1] + 1, 8)
        widths = [self._width(t, font) for t in lines]
        total = len(lines) * lh + 3 * (len(lines) - 1)
        img = Image.new("RGB", (max(widths) + 24, self.H), (0, 0, 0))
        d = ImageDraw.Draw(img)
        d.fontmode = "1"
        y = max(0, (self.H - total) // 2)
        for t, w in zip(lines, widths):
            d.text((12 + (max(widths) - w) // 2, y - bb[1]), t, font=font, fill=GREY)
            y += lh + 3
        return img

    def _cards_items_for(self, mode=None):
        self._cards_logos = self._cards_index_logos()
        items: List[Image.Image] = []
        if "hna" in self._cards_logos:
            items.append(self._cards_full_height(self._cards_logo_tile("hna", "HNA", round(self.H * 0.8), max_w=self.H * 3)))
        if self._cards_feed_blocked():
            try:
                items.append(self._cards_blocked_card())
            except Exception as ex:
                self.logger.warning("Blocked card failed: %s", ex)
        for c in self._cards_shown_cards(mode):
            try:
                items.append(self._cards_card_image(c))
            except Exception as ex:
                self.logger.warning("Skipping a card: %s", ex)
        return items

    def _cards_build_strip(self) -> bool:
        if not self._cards_shown_cards():
            return False
        items = self._cards_items_for()
        if not items:
            return False
        self._cards_apply_scroll_speed()
        self.cards_scroll.create_scrolling_image(
            items, item_gap=self.cards_item_gap, element_gap=self.cards_element_gap)
        self._cards_cycle_complete = False
        return True

    def _cards_estimate_seconds(self, mode) -> float:
        key = (mode, self._cards_mtime, self.cards_show_recent, self.cards_show_upcoming, self.cards_show_records,
               self.cards_frame_hold, self.cards_pixels_per_frame)
        if key in self._cards_dur_cache:
            return self._cards_dur_cache[key]
        if not self._cards_shown_cards(mode):
            secs = 1.0
        else:
            items = self._cards_items_for(mode)
            width = (self.W + sum(i.width for i in items)
                     + self.cards_item_gap * max(0, len(items) - 1) + self.cards_element_gap * len(items))
            pps = (100.0 / self.cards_frame_hold) * self.cards_pixels_per_frame
            secs = width / pps * 1.18 + LOOP_HOLD_SECONDS
        if len(self._cards_dur_cache) > 8:
            self._cards_dur_cache.clear()
        self._cards_dur_cache[key] = secs
        return secs

    def _cards_set_scrolling(self, on: bool) -> None:
        try:
            if on:
                try:
                    self.display_manager.set_scrolling_state(True, frame_hold=self.cards_frame_hold)
                except TypeError:
                    self.display_manager.set_scrolling_state(True)
            else:
                self.display_manager.set_scrolling_state(False)
        except AttributeError:
            pass

    def _cards_show_message(self, text: str) -> None:
        self._cards_set_scrolling(False)
        img = Image.new("RGB", (self.W, self.H), (0, 0, 0))
        d = ImageDraw.Draw(img)
        d.fontmode = "1"
        f = self._cards_font(8)
        d.text((max(0, (self.W - self._width(text, f)) // 2), (self.H - 8) // 2),
               text, font=f, fill=(220, 220, 220))
        self.display_manager.image = img
        try:
            self.display_manager.draw = ImageDraw.Draw(img)
        except Exception:
            pass
        self.display_manager.update_display()

    def _cards_display(self, display_mode=None, force_clear: bool = False) -> None:
        if display_mode in ("hna_recent", "hna_upcoming") and display_mode != self._cards_mode:
            self._cards_mode = display_mode
            self.cards_scroll.clear_cache()
            self._cards_cycle_complete = False
        self._cards_load_cards()
        if not self._cards_shown_cards():
            off = ((self._cards_mode == "hna_recent" and not self.cards_show_recent)
                   or (self._cards_mode == "hna_upcoming" and not self.cards_show_upcoming)
                   or not self.cards_enabled)
            if not off:
                self._cards_show_message("NO HNA GAMES")
            return
        if not self.cards_scroll.cached_image or force_clear:
            if not self._cards_build_strip():
                self._cards_show_message("HNA CARDS ERROR")
                return
        if force_clear:
            self.cards_scroll.reset_scroll()
            self._cards_cycle_complete = False

        self._cards_set_scrolling(True)
        pdu = getattr(self.display_manager, "process_deferred_updates", None)
        if callable(pdu):
            pdu()

        self.cards_scroll.update_scroll_position()
        if self.cards_scroll.is_scroll_complete():
            now = time.time()
            if not self._cards_cycle_complete:
                self._cards_cycle_complete = True
                self._cards_complete_at = now
            # Once complete, hold frozen on the final frame. Looping back into
            # a fresh pass here used to race the framework's own page-switch
            # timer (driven by the same single-pass duration estimate), so a
            # restarted scroll would get cut off partway through. Letting the
            # framework switch pages on its own schedule avoids that glitch.

        if self._cards_cycle_complete:
            # Held frame: force a clean blank instead of whatever pixel
            # column the scroll math lands on at the exact wrap boundary,
            # so the hold never shows a sliver of the last logo.
            blank = Image.new("RGB", (self.W, self.H), (0, 0, 0))
            self.display_manager.image.paste(blank, (0, 0))
            self.display_manager.update_display()
        else:
            visible = self.cards_scroll.get_visible_portion()
            if visible:
                self.display_manager.image.paste(visible, (0, 0))
                self.display_manager.update_display()
        self.cards_scroll.log_frame_rate()

    def _cards_get_display_duration(self) -> float:
        return float(self._cards_estimate_seconds(self._cards_mode))

    def _cards_get_cycle_duration(self, display_mode=None) -> float:
        return float(self._cards_estimate_seconds(display_mode or self._cards_mode))

    def _cards_is_cycle_complete(self) -> bool:
        if not self._cards_shown_cards():
            return True
        return self._cards_cycle_complete

    def _cards_reset_cycle_state(self) -> None:
        self._cards_cycle_complete = False
        try:
            self.cards_scroll.reset_scroll()
        except Exception:
            pass

    # ======================================================================
    # TEAM SCHEDULE (hna_team_schedule)
    # ======================================================================
    def _tsched_apply_scroll_speed(self) -> None:
        if float(self.tsched_pixels_per_frame).is_integer():
            self.tsched_scroll.set_frame_based_scrolling(False)
            self.tsched_scroll.set_pixels_per_frame(int(self.tsched_pixels_per_frame))
        else:
            self.tsched_scroll.set_frame_based_scrolling(True)
            self.tsched_scroll.set_scroll_speed(self.tsched_pixels_per_frame)
            self.tsched_scroll.set_scroll_delay(max(0.001, self.tsched_frame_hold * 0.01))

    def _tsched_load_data(self, force: bool = False) -> bool:
        try:
            mtime = self.tsched_data_file.stat().st_mtime
        except OSError:
            return False
        if not force and mtime == self._tsched_mtime:
            return False
        try:
            with open(self.tsched_data_file, encoding="utf-8") as f:
                teams = json.load(f).get("teams", {})
        except Exception as ex:
            self.logger.warning("Could not read %s: %s", self.tsched_data_file, ex)
            return False
        self._tsched_mtime = mtime
        if teams == self._tsched_teams and self.tsched_scroll.cached_image:
            return False
        self._tsched_teams = teams
        self.tsched_scroll.clear_cache()
        return True

    def _tsched_day_allowed(self) -> bool:
        return self.tsched_days_enabled[time.localtime().tm_wday]

    def _tsched_shown_teams(self):
        if not self.tsched_enabled or not self._tsched_day_allowed():
            return []
        return [s for s in self._tsched_teams if self.config.get("tsched_show_team_" + s, False)]

    def _tsched_shown_cards(self):
        out = []
        for s in self._tsched_shown_teams():
            out.extend(self._tsched_teams.get(s) or [])
        return out

    def _tsched_items(self):
        self._cards_logos = self._cards_index_logos()
        items: List[Image.Image] = []
        if "hna" in self._cards_logos:
            items.append(self._cards_full_height(self._cards_logo_tile("hna", "HNA", round(self.H * 0.8), max_w=self.H * 3)))
        for c in self._tsched_shown_cards():
            try:
                items.append(self._cards_card_image(c))
            except Exception as ex:
                self.logger.warning("Skipping a team-schedule card: %s", ex)
        return items

    def _tsched_build_strip(self) -> bool:
        if not self._tsched_shown_cards():
            return False
        items = self._tsched_items()
        if not items:
            return False
        self._tsched_apply_scroll_speed()
        self.tsched_scroll.create_scrolling_image(
            items, item_gap=self.tsched_item_gap, element_gap=self.tsched_element_gap)
        self._tsched_cycle_complete = False
        return True

    def _tsched_estimate_seconds(self) -> float:
        key = (self._tsched_mtime, tuple(self._tsched_shown_teams()), self.tsched_frame_hold, self.tsched_pixels_per_frame)
        if key in self._tsched_dur_cache:
            return self._tsched_dur_cache[key]
        if not self._tsched_shown_cards():
            secs = 1.0
        else:
            items = self._tsched_items()
            width = (self.W + sum(i.width for i in items)
                     + self.tsched_item_gap * max(0, len(items) - 1) + self.tsched_element_gap * len(items))
            pps = (100.0 / self.tsched_frame_hold) * self.tsched_pixels_per_frame
            secs = width / pps * 1.18 + LOOP_HOLD_SECONDS
        if len(self._tsched_dur_cache) > 8:
            self._tsched_dur_cache.clear()
        self._tsched_dur_cache[key] = secs
        return secs

    def _tsched_set_scrolling(self, on: bool) -> None:
        try:
            if on:
                try:
                    self.display_manager.set_scrolling_state(True, frame_hold=self.tsched_frame_hold)
                except TypeError:
                    self.display_manager.set_scrolling_state(True)
            else:
                self.display_manager.set_scrolling_state(False)
        except AttributeError:
            pass

    def _tsched_show_message(self, text: str) -> None:
        self._tsched_set_scrolling(False)
        img = Image.new("RGB", (self.W, self.H), (0, 0, 0))
        d = ImageDraw.Draw(img)
        d.fontmode = "1"
        f = self._cards_font(8)
        d.text((max(0, (self.W - self._width(text, f)) // 2), (self.H - 8) // 2),
               text, font=f, fill=(220, 220, 220))
        self.display_manager.image = img
        try:
            self.display_manager.draw = ImageDraw.Draw(img)
        except Exception:
            pass
        self.display_manager.update_display()

    def _tsched_display(self, force_clear: bool = False) -> None:
        self._tsched_load_data()
        if not self._tsched_shown_cards():
            return False
        if not self.tsched_scroll.cached_image or force_clear:
            if not self._tsched_build_strip():
                self._tsched_show_message("SCHEDULE ERROR")
                return
        if force_clear:
            self.tsched_scroll.reset_scroll()
            self._tsched_cycle_complete = False

        self._tsched_set_scrolling(True)
        pdu = getattr(self.display_manager, "process_deferred_updates", None)
        if callable(pdu):
            pdu()

        self.tsched_scroll.update_scroll_position()
        if self.tsched_scroll.is_scroll_complete():
            now = time.time()
            if not self._tsched_cycle_complete:
                self._tsched_cycle_complete = True
                self._tsched_complete_at = now

        visible = self.tsched_scroll.get_visible_portion()
        if visible:
            self.display_manager.image.paste(visible, (0, 0))
            self.display_manager.update_display()
        self.tsched_scroll.log_frame_rate()

    def _tsched_get_display_duration(self) -> float:
        return float(self._tsched_estimate_seconds())

    def _tsched_is_cycle_complete(self) -> bool:
        if not self._tsched_shown_cards():
            return True
        return self._tsched_cycle_complete

    def _tsched_reset_cycle_state(self) -> None:
        self._tsched_cycle_complete = False
        try:
            self.tsched_scroll.reset_scroll()
        except Exception:
            pass

    # ======================================================================
    # LEADERS (hna_leaders)
    # ======================================================================
    def _leaders_apply_scroll_speed(self) -> None:
        if float(self.leaders_pixels_per_frame).is_integer():
            self.leaders_scroll.set_frame_based_scrolling(False)
            self.leaders_scroll.set_pixels_per_frame(int(self.leaders_pixels_per_frame))
        else:
            self.leaders_scroll.set_frame_based_scrolling(True)
            self.leaders_scroll.set_scroll_speed(self.leaders_pixels_per_frame)
            self.leaders_scroll.set_scroll_delay(max(0.001, self.leaders_frame_hold * 0.01))

    def _leaders_load_data(self, force: bool = False) -> bool:
        try:
            mtime = self.leaders_data_file.stat().st_mtime
        except OSError:
            return False
        if not force and mtime == self._leaders_mtime:
            return False
        try:
            with open(self.leaders_data_file, encoding="utf-8") as f:
                data = json.load(f)
        except Exception as ex:
            self.logger.warning("Could not read %s: %s", self.leaders_data_file, ex)
            return False
        self._leaders_mtime = mtime
        self._leaders_data = data if isinstance(data, dict) else {}
        self.leaders_scroll.clear_cache()
        self._leaders_dur_cache.clear()
        return True

    def _leaders_divisions_playing_today(self) -> Optional[set]:
        if not self.leaders_only_divisions_playing_today:
            return None
        try:
            with open(self.leaders_schedule_file, encoding="utf-8") as f:
                sched = json.load(f)
        except Exception:
            self.logger.warning("Could not read schedule file %s for today's-divisions filter", self.leaders_schedule_file)
            return set()
        cards = sched.get("cards") or []
        from datetime import datetime, timedelta
        today = (datetime.now() - timedelta(minutes=self.leaders_schedule_rollover_minutes)).date().isoformat()
        divs = set()
        for c in cards:
            if not isinstance(c, dict):
                continue
            if str(c.get("iso", "")) != today:
                continue
            card_divs = c.get("divisions")
            if card_divs:
                for d in card_divs:
                    if d:
                        divs.add(str(d).upper())
            else:
                div = c.get("division")
                if div:
                    divs.add(str(div).upper())
        return divs

    def _leaders_shown_divisions(self) -> List[Dict[str, Any]]:
        if not self.leaders_enabled:
            return []
        rows = self._leaders_data.get("divisions") or []
        by_key = {str(d.get("key", "")).upper(): d for d in rows if isinstance(d, dict)}
        divs_today = self._leaders_divisions_playing_today()
        out = []
        for key in LEADERS_DIV_ORDER:
            d = by_key.pop(key, None)
            if not d or not self.config.get("leaders_show_" + key.lower(), True):
                continue
            if divs_today is not None and key not in divs_today:
                continue
            out.append(d)
        for key, d in by_key.items():
            if not self.config.get("leaders_show_" + key.lower(), True):
                continue
            if divs_today is not None and key not in divs_today:
                continue
            out.append(d)
        return out

    def _leaders_players_for(self, div: Dict[str, Any]) -> List[Dict[str, Any]]:
        rows = div.get("players") or []
        return [r for r in rows if isinstance(r, dict)][: self.leaders_count]

    def _leaders_any_players(self) -> bool:
        return any(self._leaders_players_for(d) for d in self._leaders_shown_divisions())

    def _leaders_font(self, size: int):
        if size == 8 and self.leaders_body_font:
            return self._leaders_body()
        if size == 16 and self.leaders_rank_font:
            return self._leaders_rank()
        f = self._leaders_fonts.get(size)
        if f is None:
            try:
                f = ImageFont.truetype(str(FONT_FILE), size)
            except Exception as ex:
                self.logger.warning("Font load failed (%s); using default", ex)
                f = ImageFont.load_default()
            self._leaders_fonts[size] = f
        return f

    def _leaders_index_logos(self) -> Dict[str, Path]:
        out: Dict[str, Path] = {}
        try:
            for p in self.leaders_logo_dir.iterdir():
                if p.suffix.lower() == ".png":
                    out[p.stem.lower()] = p
        except OSError as ex:
            self.logger.warning("Could not read logo folder %s: %s", self.leaders_logo_dir, ex)
        return out

    def _leaders_logo(self, key: str, name: str) -> Image.Image:
        size = max(8, self.H - 4)
        path = self._leaders_logos.get((key or "").lower())
        if path:
            try:
                im = Image.open(path).convert("RGBA")
                bb = im.getchannel("A").getbbox()
                if bb:
                    im = im.crop(bb)
                scale = min(44 / im.width, size / im.height)
                im = im.resize((max(1, round(im.width * scale)), max(1, round(im.height * scale))), Image.LANCZOS)
                tile = Image.new("RGB", (im.width, self.H), (0, 0, 0))
                tile.paste(im, (0, (self.H - im.height) // 2), im)
                return tile
            except Exception as ex:
                self.logger.warning("Bad logo %s: %s", path, ex)
        tile = Image.new("RGB", (size, self.H), (0, 0, 0))
        d = ImageDraw.Draw(tile)
        d.fontmode = "1"
        top = (self.H - size) // 2
        d.rectangle([0, top, size - 1, top + size - 1], outline=DIM)
        ab = self._abbr(name)
        f = self._leaders_font(8)
        d.text(((size - self._width(ab, f)) // 2, top + (size - 8) // 2), ab, font=f, fill=WHITE)
        return tile

    def _leaders_tw(self, text, font, size):
        if isinstance(text, list):
            return sum(self._leaders_tw(t, font, size) for t, _c in text)
        parts = text.split("\x01")
        return sum(self._width(p, font) for p in parts) + max(1, size // 2) * (len(parts) - 1)

    def _leaders_draw_text(self, d, x, y, text, font, fill, size):
        if isinstance(text, list):
            for t, c in text:
                self._leaders_draw_text(d, x, y, t, font, c or fill, size)
                x += self._leaders_tw(t, font, size)
            return
        for i, part in enumerate(text.split("\x01")):
            if i:
                x += max(1, size // 2)
            d.text((x, y), part, font=font, fill=fill)
            x += self._width(part, font)

    def _leaders_body(self):
        f = self._leaders_fonts.get("body")
        if f is None:
            path = FONT_FILE.parent / self.leaders_body_font
            for sz in [13] + list(range(4, 33)):
                try:
                    f = ImageFont.truetype(str(path), sz)
                    break
                except Exception:
                    continue
            if f is None:
                f = ImageFont.truetype(str(FONT_FILE), 8)
            self._leaders_fonts["body"] = f
        return f

    def _leaders_rank(self):
        f = self._leaders_fonts.get("rank")
        if f is None:
            path = FONT_FILE.parent / self.leaders_rank_font
            for sz in [27] + list(range(4, 41)):
                try:
                    f = ImageFont.truetype(str(path), sz)
                    break
                except Exception:
                    continue
            if f is None:
                f = ImageFont.truetype(str(FONT_FILE), 16)
            self._leaders_fonts["rank"] = f
        return f

    def _leaders_line_h(self, f, s):
        if f is self._leaders_fonts.get("body") or f is self._leaders_fonts.get("rank"):
            try:
                a, d = f.getmetrics()
                return a + d
            except Exception:
                return 13
        return s

    def _leaders_text_block(self, lines, align: str = "left") -> Image.Image:
        fonts = [self._leaders_font(s) for _t, s, _c in lines]
        widths = [self._leaders_tw(t, f, s) for (t, s, _c), f in zip(lines, fonts)]
        bw = max(widths + [1])
        hts = [self._leaders_line_h(f, s) for (_t, s, _c), f in zip(lines, fonts)]
        total = sum(hts) + 3 * (len(lines) - 1)
        img = Image.new("RGB", (bw, self.H), (0, 0, 0))
        d = ImageDraw.Draw(img)
        d.fontmode = "1"
        y = max(0, (self.H - total) // 2)
        for (t, s, c), f, w, hh in zip(lines, fonts, widths, hts):
            x = 0 if align == "left" else (bw - w) // 2
            self._leaders_draw_text(d, x, y, t, f, c, s)
            y += hh + 3
        return img

    def _leaders_row(self, parts, pad: int = 6) -> Image.Image:
        width = sum(p.width for p in parts) + pad * (len(parts) - 1)
        img = Image.new("RGB", (max(1, width), self.H), (0, 0, 0))
        x = 0
        for p in parts:
            img.paste(p, (x, 0))
            x += p.width + pad
        return img

    def _leaders_title_item(self, div: Dict[str, Any]) -> Image.Image:
        parts = []
        if "hna" in self._leaders_logos:
            parts.append(self._leaders_logo("hna", "HNA"))
        label = str(div.get("title") or div.get("key") or "")
        parts.append(self._leaders_text_block([("DIV " + label, 8, WHITE), ("LEADERS", 8, WHITE)]))
        return self._leaders_row(parts)

    def _leaders_team_colors(self, team: str):
        """Two accent colors for `team`, used to alternate the stat-label
        colors in the Scoring Leaders display. Colors come from the
        hand-picked TEAM_COLOR_HEX table (keyed by the same slug as the
        team's logo file); a team missing from that table falls back to
        white/white.
        """
        cache = self.__dict__.setdefault("_leaders_team_color_cache", {})
        slug = self._slug(team)
        if slug in cache:
            return cache[slug]
        hexes = TEAM_COLOR_HEX.get(slug)
        if hexes:
            colors = (_hex_to_rgb(hexes[0]), _hex_to_rgb(hexes[1]))
        else:
            colors = (WHITE, WHITE)
        cache[slug] = colors
        return colors

    def _leaders_player_item(self, p: Dict[str, Any], rank: int) -> Image.Image:
        team = str(p.get("team", ""))
        logo = self._leaders_logo(self._slug(team), team)
        rank_img = self._leaders_text_block([(str(rank), 16, WHITE)], align="center")
        num = p.get("num")
        player_name = str(p.get("name", "?"))
        stat_colors = self._leaders_team_colors(team)
        if num not in (None, ""):
            name = [("#%s " % num, stat_colors[0]), (player_name, WHITE)]
        else:
            name = player_name
        segs = []
        stat_idx = [0]

        def _add(val, label):
            if segs:
                segs.append((" ", None))
            color = stat_colors[stat_idx[0] % 2]
            stat_idx[0] += 1
            segs.append(("%s\x01%s" % (val, label), color))

        extra = self.leaders_show_extra
        if extra and p.get("gp") is not None:
            _add(p["gp"], "GP")
        _add(p.get("g", 0), "G")
        _add(p.get("a", 0), "A")
        _add(p.get("pts", 0), "PTS")
        if extra and p.get("ppg") is not None:
            _add(p["ppg"], "P/G")
        text = self._leaders_text_block([(name, 8, WHITE), (segs, 8, WHITE)])
        return self._leaders_row([rank_img, logo, text])

    def _leaders_asof_word(self):
        raw = str(self._leaders_data.get("as_of", "")).strip()
        try:
            from datetime import date, datetime, timedelta
            m, d = raw.split("/")[:2]
            today = (datetime.now() - timedelta(minutes=int(self.config.get("leaders_day_rollover_minutes", 90)))).date()
            x = date(today.year, int(m), int(d))
            if x > today:
                x = date(today.year - 1, int(m), int(d))
            n = (today - x).days
            if n == 0:
                return "TODAY"
            if n == 1:
                return "YESTERDAY"
            if 2 <= n <= int(self.config.get("leaders_asof_weekday_days", 6)):
                return x.strftime("%A").upper()
        except Exception:
            pass
        return raw

    def _leaders_asof_is_today(self) -> bool:
        raw = str(self._leaders_data.get("as_of", "")).strip()
        try:
            from datetime import date, datetime, timedelta
            m, d = raw.split("/")[:2]
            today = (datetime.now() - timedelta(minutes=int(self.config.get("leaders_day_rollover_minutes", 90)))).date()
            x = date(today.year, int(m), int(d))
            if x > today:
                x = date(today.year - 1, int(m), int(d))
            return (today - x).days == 0
        except Exception:
            return False

    def _leaders_asof_item(self) -> Image.Image:
        lines = [("AS OF " + self._leaders_asof_word(), 8, WHITE)]
        if self._leaders_data.get("as_of_time"):
            lines.append((str(self._leaders_data["as_of_time"]), 8, WHITE))
        return self._leaders_text_block(lines, align="center")

    def _leaders_items(self) -> List[Image.Image]:
        self._leaders_logos = self._leaders_index_logos()
        items = []
        for div in self._leaders_shown_divisions():
            items.append(self._leaders_title_item(div))
            for i, p in enumerate(self._leaders_players_for(div), 1):
                try:
                    items.append(self._leaders_player_item(p, i))
                except Exception as ex:
                    self.logger.warning("Skipping a player: %s", ex)
        if self.leaders_show_as_of and self._leaders_data.get("as_of") and not self._leaders_asof_is_today():
            items.append(self._leaders_asof_item())
        return items

    def _leaders_build_strip(self) -> bool:
        if not self._leaders_any_players():
            return False
        items = self._leaders_items()
        self._leaders_apply_scroll_speed()
        self.leaders_scroll.create_scrolling_image(
            items, item_gap=self.leaders_item_gap, element_gap=self.leaders_element_gap)
        self._leaders_cycle_complete = False
        return True

    def _leaders_estimate_seconds(self) -> float:
        key = (self._leaders_mtime, self.leaders_count, self.leaders_show_as_of,
               self.leaders_frame_hold, self.leaders_pixels_per_frame)
        if key in self._leaders_dur_cache:
            return self._leaders_dur_cache[key]
        if not self._leaders_any_players():
            secs = 1.0
        else:
            items = self._leaders_items()
            width = (self.W + sum(i.width for i in items)
                     + self.leaders_item_gap * max(0, len(items) - 1) + self.leaders_element_gap * len(items))
            pps = (100.0 / self.leaders_frame_hold) * self.leaders_pixels_per_frame
            secs = width / pps * 1.18 + LOOP_HOLD_SECONDS
        self._leaders_dur_cache[key] = secs
        return secs

    def _leaders_set_scrolling(self, on: bool) -> None:
        try:
            if on:
                try:
                    self.display_manager.set_scrolling_state(True, frame_hold=self.leaders_frame_hold)
                except TypeError:
                    self.display_manager.set_scrolling_state(True)
            else:
                self.display_manager.set_scrolling_state(False)
        except AttributeError:
            pass

    def _leaders_show_message(self, text: str) -> None:
        self._leaders_set_scrolling(False)
        img = Image.new("RGB", (self.W, self.H), (0, 0, 0))
        d = ImageDraw.Draw(img)
        d.fontmode = "1"
        f = self._leaders_font(8)
        d.text((max(0, (self.W - self._width(text, f)) // 2), (self.H - 8) // 2),
               text, font=f, fill=(220, 220, 220))
        self.display_manager.image = img
        try:
            self.display_manager.draw = ImageDraw.Draw(img)
        except Exception:
            pass
        self.display_manager.update_display()

    def _leaders_display(self, force_clear: bool = False) -> None:
        self._leaders_load_data()
        if not self._leaders_any_players():
            return False
        if not self.leaders_scroll.cached_image or force_clear:
            if not self._leaders_build_strip():
                self._leaders_show_message("LEADERS ERROR")
                return
        if force_clear:
            self.leaders_scroll.reset_scroll()
            self._leaders_cycle_complete = False
        self._leaders_set_scrolling(True)
        pdu = getattr(self.display_manager, "process_deferred_updates", None)
        if callable(pdu):
            pdu()
        self.leaders_scroll.update_scroll_position()
        if self.leaders_scroll.is_scroll_complete():
            now = time.time()
            if not self._leaders_cycle_complete:
                self._leaders_cycle_complete = True
                self._leaders_complete_at = now
            # Once complete, hold frozen on the final frame. Looping back into
            # a fresh pass here used to race the framework's own page-switch
            # timer (driven by the same single-pass duration estimate), so a
            # restarted scroll would get cut off partway through. Letting the
            # framework switch pages on its own schedule avoids that glitch.
        visible = self.leaders_scroll.get_visible_portion()
        if visible:
            self.display_manager.image.paste(visible, (0, 0))
            self.display_manager.update_display()
        self.leaders_scroll.log_frame_rate()

    def _leaders_get_display_duration(self) -> float:
        return float(self._leaders_estimate_seconds())

    def _leaders_is_cycle_complete(self) -> bool:
        if not self._leaders_any_players():
            return True
        return self._leaders_cycle_complete

    def _leaders_reset_cycle_state(self) -> None:
        self._leaders_cycle_complete = False
        try:
            self.leaders_scroll.reset_scroll()
        except Exception:
            pass

    # ======================================================================
    # GOALIES (hna_goalies)
    # ======================================================================
    def _goalies_apply_scroll_speed(self) -> None:
        if float(self.goalies_pixels_per_frame).is_integer():
            self.goalies_scroll.set_frame_based_scrolling(False)
            self.goalies_scroll.set_pixels_per_frame(int(self.goalies_pixels_per_frame))
        else:
            self.goalies_scroll.set_frame_based_scrolling(True)
            self.goalies_scroll.set_scroll_speed(self.goalies_pixels_per_frame)
            self.goalies_scroll.set_scroll_delay(max(0.001, self.goalies_frame_hold * 0.01))

    def _goalies_load_data(self, force: bool = False) -> bool:
        try:
            mtime = self.goalies_data_file.stat().st_mtime
        except OSError:
            return False
        if not force and mtime == self._goalies_mtime:
            return False
        try:
            with open(self.goalies_data_file, encoding="utf-8") as f:
                data = json.load(f)
        except Exception as ex:
            self.logger.warning("Could not read %s: %s", self.goalies_data_file, ex)
            return False
        self._goalies_mtime = mtime
        self._goalies_data = data if isinstance(data, dict) else {}
        self.goalies_scroll.clear_cache()
        self._goalies_dur_cache.clear()
        return True

    def _goalies_divisions_playing_today(self) -> Optional[set]:
        if not self.goalies_only_divisions_playing_today:
            return None
        try:
            with open(self.goalies_schedule_file, encoding="utf-8") as f:
                sched = json.load(f)
        except Exception:
            self.logger.warning("Could not read schedule file %s for today's-divisions filter", self.goalies_schedule_file)
            return set()
        cards = sched.get("cards") or []
        from datetime import datetime, timedelta
        today = (datetime.now() - timedelta(minutes=self.goalies_schedule_rollover_minutes)).date().isoformat()
        divs = set()
        for c in cards:
            if not isinstance(c, dict):
                continue
            if str(c.get("iso", "")) != today:
                continue
            card_divs = c.get("divisions")
            if card_divs:
                for d in card_divs:
                    if d:
                        divs.add(str(d).upper())
            else:
                div = c.get("division")
                if div:
                    divs.add(str(div).upper())
        return divs

    def _goalies_shown_divisions(self) -> List[Dict[str, Any]]:
        if not self.goalies_enabled:
            return []
        rows = self._goalies_data.get("divisions") or []
        by_key = {str(d.get("key", "")).upper(): d for d in rows if isinstance(d, dict)}
        divs_today = self._goalies_divisions_playing_today()
        out = []
        for key in LEADERS_DIV_ORDER:
            d = by_key.pop(key, None)
            if not d or not self.config.get("goalies_show_" + key.lower(), True):
                continue
            if divs_today is not None and key not in divs_today:
                continue
            out.append(d)
        for key, d in by_key.items():
            if not self.config.get("goalies_show_" + key.lower(), True):
                continue
            if divs_today is not None and key not in divs_today:
                continue
            out.append(d)
        return out

    def _goalies_for(self, div: Dict[str, Any]) -> List[Dict[str, Any]]:
        rows = div.get("goalies") or []
        return [r for r in rows if isinstance(r, dict)][: self.goalies_count]

    def _goalies_any(self) -> bool:
        return any(self._goalies_for(d) for d in self._goalies_shown_divisions())

    def _goalies_font(self, size: int):
        if size == 8 and self.goalies_body_font:
            return self._goalies_body()
        if size == 16 and self.goalies_rank_font:
            return self._goalies_rank()
        f = self._goalies_fonts.get(size)
        if f is None:
            try:
                f = ImageFont.truetype(str(FONT_FILE), size)
            except Exception as ex:
                self.logger.warning("Font load failed (%s); using default", ex)
                f = ImageFont.load_default()
            self._goalies_fonts[size] = f
        return f

    def _goalies_index_logos(self) -> Dict[str, Path]:
        out: Dict[str, Path] = {}
        try:
            for p in self.goalies_logo_dir.iterdir():
                if p.suffix.lower() == ".png":
                    out[p.stem.lower()] = p
        except OSError as ex:
            self.logger.warning("Could not read logo folder %s: %s", self.goalies_logo_dir, ex)
        return out

    def _goalies_logo(self, key: str, name: str) -> Image.Image:
        size = max(8, self.H - 4)
        path = self._goalies_logos.get((key or "").lower())
        if path:
            try:
                im = Image.open(path).convert("RGBA")
                bb = im.getchannel("A").getbbox()
                if bb:
                    im = im.crop(bb)
                scale = min(44 / im.width, size / im.height)
                im = im.resize((max(1, round(im.width * scale)), max(1, round(im.height * scale))), Image.LANCZOS)
                tile = Image.new("RGB", (im.width, self.H), (0, 0, 0))
                tile.paste(im, (0, (self.H - im.height) // 2), im)
                return tile
            except Exception as ex:
                self.logger.warning("Bad logo %s: %s", path, ex)
        tile = Image.new("RGB", (size, self.H), (0, 0, 0))
        d = ImageDraw.Draw(tile)
        d.fontmode = "1"
        top = (self.H - size) // 2
        d.rectangle([0, top, size - 1, top + size - 1], outline=DIM)
        ab = self._abbr(name)
        f = self._goalies_font(8)
        d.text(((size - self._width(ab, f)) // 2, top + (size - 8) // 2), ab, font=f, fill=WHITE)
        return tile

    def _goalies_tw(self, text, font, size):
        if isinstance(text, list):
            return sum(self._goalies_tw(t, font, size) for t, _c in text)
        parts = text.split("\x01")
        return sum(self._width(p, font) for p in parts) + max(1, size // 2) * (len(parts) - 1)

    def _goalies_draw_text(self, d, x, y, text, font, fill, size):
        if isinstance(text, list):
            for t, c in text:
                self._goalies_draw_text(d, x, y, t, font, c or fill, size)
                x += self._goalies_tw(t, font, size)
            return
        for i, part in enumerate(text.split("\x01")):
            if i:
                x += max(1, size // 2)
            d.text((x, y), part, font=font, fill=fill)
            x += self._width(part, font)

    def _goalies_body(self):
        f = self._goalies_fonts.get("body")
        if f is None:
            path = FONT_FILE.parent / self.goalies_body_font
            for sz in [13] + list(range(4, 33)):
                try:
                    f = ImageFont.truetype(str(path), sz)
                    break
                except Exception:
                    continue
            if f is None:
                f = ImageFont.truetype(str(FONT_FILE), 8)
            self._goalies_fonts["body"] = f
        return f

    def _goalies_rank(self):
        f = self._goalies_fonts.get("rank")
        if f is None:
            path = FONT_FILE.parent / self.goalies_rank_font
            for sz in [27] + list(range(4, 41)):
                try:
                    f = ImageFont.truetype(str(path), sz)
                    break
                except Exception:
                    continue
            if f is None:
                f = ImageFont.truetype(str(FONT_FILE), 16)
            self._goalies_fonts["rank"] = f
        return f

    def _goalies_line_h(self, f, s):
        if f is self._goalies_fonts.get("body") or f is self._goalies_fonts.get("rank"):
            try:
                a, d = f.getmetrics()
                return a + d
            except Exception:
                return 13
        return s

    def _goalies_text_block(self, lines, align: str = "left") -> Image.Image:
        fonts = [self._goalies_font(s) for _t, s, _c in lines]
        widths = [self._goalies_tw(t, f, s) for (t, s, _c), f in zip(lines, fonts)]
        bw = max(widths + [1])
        hts = [self._goalies_line_h(f, s) for (_t, s, _c), f in zip(lines, fonts)]
        total = sum(hts) + 3 * (len(lines) - 1)
        img = Image.new("RGB", (bw, self.H), (0, 0, 0))
        d = ImageDraw.Draw(img)
        d.fontmode = "1"
        y = max(0, (self.H - total) // 2)
        for (t, s, c), f, w, hh in zip(lines, fonts, widths, hts):
            x = 0 if align == "left" else (bw - w) // 2
            self._goalies_draw_text(d, x, y, t, f, c, s)
            y += hh + 3
        return img

    def _goalies_row(self, parts, pad: int = 6) -> Image.Image:
        width = sum(p.width for p in parts) + pad * (len(parts) - 1)
        img = Image.new("RGB", (max(1, width), self.H), (0, 0, 0))
        x = 0
        for p in parts:
            img.paste(p, (x, 0))
            x += p.width + pad
        return img

    def _goalies_title_item(self, div: Dict[str, Any]) -> Image.Image:
        parts = []
        if "hna" in self._goalies_logos:
            parts.append(self._goalies_logo("hna", "HNA"))
        label = str(div.get("title") or div.get("key") or "")
        parts.append(self._goalies_text_block([("DIV " + label, 8, WHITE), ("GOALIES", 8, WHITE)]))
        return self._goalies_row(parts)

    @staticmethod
    def _goalies_fmt_rec(g):
        w, l = int(g.get("w", 0)), int(g.get("l", 0))
        t, otl = int(g.get("t", 0)), int(g.get("otl", 0))
        if t or otl:
            return "%d-%d-%d-%d" % (w, l, t, otl)
        return "%d-%d" % (w, l)

    def _goalies_goalie_item(self, g: Dict[str, Any], rank: int) -> Image.Image:
        team = str(g.get("team", ""))
        logo = self._goalies_logo(self._slug(team), team)
        rank_img = self._goalies_text_block([(str(rank), 16, WHITE)], align="center")
        name = str(g.get("name", "?"))
        segs = []
        stat_colors = self._leaders_team_colors(team)
        stat_idx = [0]

        def _add(text_):
            if segs:
                segs.append((" ", None))
            color = stat_colors[stat_idx[0] % 2]
            stat_idx[0] += 1
            segs.append((text_, color))

        if g.get("gp") is not None:
            _add("%s\x01GP" % g["gp"])
        _add(self._goalies_fmt_rec(g))
        if g.get("so"):
            _add("%s\x01SO" % g["so"])
        gaa = g.get("gaa")
        if gaa is not None:
            _add("%.2f\x01GAA" % gaa)
        svp = g.get("svp")
        if svp is not None:
            _add(("%.3f" % svp).lstrip("0") + "\x01SV%")
        text = self._goalies_text_block([(name, 8, WHITE), (segs, 8, WHITE)])
        return self._goalies_row([rank_img, logo, text])

    def _goalies_asof_word(self):
        raw = str(self._goalies_data.get("as_of", "")).strip()
        try:
            from datetime import date, datetime, timedelta
            m, d = raw.split("/")[:2]
            today = (datetime.now() - timedelta(minutes=int(self.config.get("goalies_day_rollover_minutes", 90)))).date()
            x = date(today.year, int(m), int(d))
            if x > today:
                x = date(today.year - 1, int(m), int(d))
            n = (today - x).days
            if n == 0:
                return "TODAY"
            if n == 1:
                return "YESTERDAY"
            if 2 <= n <= int(self.config.get("goalies_asof_weekday_days", 6)):
                return x.strftime("%A").upper()
        except Exception:
            pass
        return raw

    def _goalies_asof_is_today(self) -> bool:
        raw = str(self._goalies_data.get("as_of", "")).strip()
        try:
            from datetime import date, datetime, timedelta
            m, d = raw.split("/")[:2]
            today = (datetime.now() - timedelta(minutes=int(self.config.get("goalies_day_rollover_minutes", 90)))).date()
            x = date(today.year, int(m), int(d))
            if x > today:
                x = date(today.year - 1, int(m), int(d))
            return (today - x).days == 0
        except Exception:
            return False

    def _goalies_asof_item(self) -> Image.Image:
        lines = [("AS OF " + self._goalies_asof_word(), 8, WHITE)]
        if self._goalies_data.get("as_of_time"):
            lines.append((str(self._goalies_data["as_of_time"]), 8, WHITE))
        return self._goalies_text_block(lines, align="center")

    def _goalies_items(self) -> List[Image.Image]:
        self._goalies_logos = self._goalies_index_logos()
        items = []
        for div in self._goalies_shown_divisions():
            items.append(self._goalies_title_item(div))
            for i, g in enumerate(self._goalies_for(div), 1):
                try:
                    items.append(self._goalies_goalie_item(g, i))
                except Exception as ex:
                    self.logger.warning("Skipping a goalie: %s", ex)
        if self.goalies_show_as_of and self._goalies_data.get("as_of") and not self._goalies_asof_is_today():
            items.append(self._goalies_asof_item())
        return items

    def _goalies_build_strip(self) -> bool:
        if not self._goalies_any():
            return False
        items = self._goalies_items()
        self._goalies_apply_scroll_speed()
        self.goalies_scroll.create_scrolling_image(
            items, item_gap=self.goalies_item_gap, element_gap=self.goalies_element_gap)
        self._goalies_cycle_complete = False
        return True

    def _goalies_estimate_seconds(self) -> float:
        key = (self._goalies_mtime, self.goalies_count, self.goalies_show_as_of,
               self.goalies_frame_hold, self.goalies_pixels_per_frame)
        if key in self._goalies_dur_cache:
            return self._goalies_dur_cache[key]
        if not self._goalies_any():
            secs = 1.0
        else:
            items = self._goalies_items()
            width = (self.W + sum(i.width for i in items)
                     + self.goalies_item_gap * max(0, len(items) - 1) + self.goalies_element_gap * len(items))
            pps = (100.0 / self.goalies_frame_hold) * self.goalies_pixels_per_frame
            secs = width / pps * 1.18 + LOOP_HOLD_SECONDS
        self._goalies_dur_cache[key] = secs
        return secs

    def _goalies_set_scrolling(self, on: bool) -> None:
        try:
            if on:
                try:
                    self.display_manager.set_scrolling_state(True, frame_hold=self.goalies_frame_hold)
                except TypeError:
                    self.display_manager.set_scrolling_state(True)
            else:
                self.display_manager.set_scrolling_state(False)
        except AttributeError:
            pass

    def _goalies_show_message(self, text: str) -> None:
        self._goalies_set_scrolling(False)
        img = Image.new("RGB", (self.W, self.H), (0, 0, 0))
        d = ImageDraw.Draw(img)
        d.fontmode = "1"
        f = self._goalies_font(8)
        d.text((max(0, (self.W - self._width(text, f)) // 2), (self.H - 8) // 2),
               text, font=f, fill=(220, 220, 220))
        self.display_manager.image = img
        try:
            self.display_manager.draw = ImageDraw.Draw(img)
        except Exception:
            pass
        self.display_manager.update_display()

    def _goalies_display(self, force_clear: bool = False) -> None:
        self._goalies_load_data()
        if not self._goalies_any():
            return False
        if not self.goalies_scroll.cached_image or force_clear:
            if not self._goalies_build_strip():
                self._goalies_show_message("GOALIES ERROR")
                return
        if force_clear:
            self.goalies_scroll.reset_scroll()
            self._goalies_cycle_complete = False
        self._goalies_set_scrolling(True)
        pdu = getattr(self.display_manager, "process_deferred_updates", None)
        if callable(pdu):
            pdu()
        self.goalies_scroll.update_scroll_position()
        if self.goalies_scroll.is_scroll_complete():
            now = time.time()
            if not self._goalies_cycle_complete:
                self._goalies_cycle_complete = True
                self._goalies_complete_at = now
            # Once complete, hold frozen on the final frame. Looping back into
            # a fresh pass here used to race the framework's own page-switch
            # timer (driven by the same single-pass duration estimate), so a
            # restarted scroll would get cut off partway through. Letting the
            # framework switch pages on its own schedule avoids that glitch.
        visible = self.goalies_scroll.get_visible_portion()
        if visible:
            self.display_manager.image.paste(visible, (0, 0))
            self.display_manager.update_display()
        self.goalies_scroll.log_frame_rate()

    def _goalies_get_display_duration(self) -> float:
        return float(self._goalies_estimate_seconds())

    def _goalies_is_cycle_complete(self) -> bool:
        if not self._goalies_any():
            return True
        return self._goalies_cycle_complete

    def _goalies_reset_cycle_state(self) -> None:
        self._goalies_cycle_complete = False
        try:
            self.goalies_scroll.reset_scroll()
        except Exception:
            pass

    # ======================================================================
    # STANDINGS (hna_standings)
    # ======================================================================
    def _standings_apply_scroll_speed(self) -> None:
        if float(self.standings_pixels_per_frame).is_integer():
            self.standings_scroll.set_frame_based_scrolling(False)
            self.standings_scroll.set_pixels_per_frame(int(self.standings_pixels_per_frame))
        else:
            self.standings_scroll.set_frame_based_scrolling(True)
            self.standings_scroll.set_scroll_speed(self.standings_pixels_per_frame)
            self.standings_scroll.set_scroll_delay(max(0.001, self.standings_frame_hold * 0.01))

    def _standings_load_cards(self, force: bool = False) -> bool:
        try:
            mtime = self.standings_data_file.stat().st_mtime
        except OSError:
            return False
        if not force and mtime == self._standings_mtime:
            return False
        try:
            with open(self.standings_data_file, encoding="utf-8") as f:
                cards = [json.load(f)]
        except Exception as ex:
            self.logger.warning("Could not read %s: %s", self.standings_data_file, ex)
            return False
        self._standings_mtime = mtime
        if cards == self._standings_cards and self.standings_scroll.cached_image:
            return False
        self._standings_cards = cards
        self.standings_scroll.clear_cache()
        return True

    def _standings_index_logos(self) -> Dict[str, Path]:
        out: Dict[str, Path] = {}
        try:
            for p in self.standings_logo_dir.iterdir():
                if p.suffix.lower() == ".png":
                    out[p.stem.lower()] = p
        except OSError as ex:
            self.logger.warning("Could not read logo folder %s: %s", self.standings_logo_dir, ex)
        return out

    def _standings_font(self, size: int):
        f = self._standings_fonts.get(size)
        if f is None:
            try:
                f = ImageFont.truetype(str(FONT_FILE), size)
            except Exception as ex:
                self.logger.warning("Font load failed (%s); using default", ex)
                f = ImageFont.load_default()
            self._standings_fonts[size] = f
        return f

    def _standings_logo_tile(self, key: str, name: str, size: int, max_w: Optional[int] = None) -> Image.Image:
        max_w = max_w or size
        path = self._standings_logos.get((key or "").lower())
        if path:
            try:
                im = Image.open(path).convert("RGBA")
                bb = im.getchannel("A").getbbox()
                if bb:
                    im = im.crop(bb)
                scale = min(max_w / im.width, size / im.height)
                im = im.resize((max(1, round(im.width * scale)), max(1, round(im.height * scale))), Image.LANCZOS)
                tile = Image.new("RGB", (im.width, size), (0, 0, 0))
                tile.paste(im, (0, (size - im.height) // 2), im)
                return tile
            except Exception as ex:
                self.logger.warning("Bad logo %s: %s", path, ex)
        tile = Image.new("RGB", (size, size), (0, 0, 0))
        d = ImageDraw.Draw(tile)
        d.fontmode = "1"
        d.rectangle([0, 0, size - 1, size - 1], outline=DIM)
        ab = self._abbr(name)
        f = self._standings_font(8)
        d.text(((size - self._width(ab, f)) // 2, (size - 8) // 2), ab, font=f, fill=WHITE)
        return tile

    def _standings_full_height(self, tile: Image.Image) -> Image.Image:
        img = Image.new("RGB", (tile.width, self.H), (0, 0, 0))
        img.paste(tile, (0, (self.H - tile.height) // 2))
        return img

    def _standings_divisions_playing_today(self):
        if not self.standings_only_divisions_playing_today:
            return None
        try:
            with open(self.standings_schedule_file, encoding="utf-8") as f:
                sched = json.load(f)
        except Exception:
            self.logger.warning("Could not read schedule file %s for today's-divisions filter", self.standings_schedule_file)
            return set()
        cards = sched.get("cards") or []
        from datetime import datetime, timedelta
        today = (datetime.now() - timedelta(minutes=self.standings_schedule_rollover_minutes)).date().isoformat()
        divs = set()
        for c in cards:
            if not isinstance(c, dict):
                continue
            if str(c.get("iso", "")) != today:
                continue
            card_divs = c.get("divisions")
            if card_divs:
                for d in card_divs:
                    if d:
                        divs.add(str(d).upper())
            else:
                div = c.get("division")
                if div:
                    divs.add(str(div).upper())
        return divs

    def _standings_shown_cards(self, mode=None):
        if not self.standings_enabled or not self._standings_cards:
            return []
        out = []
        divs_today = self._standings_divisions_playing_today()
        for div in self._standings_cards[0].get("divisions", []):
            key = str(div.get("key", "")).lower()
            if not self.config.get("standings_show_" + key, True) or not div.get("teams"):
                continue
            if divs_today is not None and key.upper() not in divs_today:
                continue
            out.append(div)
        return out

    def _standings_feed_blocked(self) -> bool:
        try:
            with open(self.standings_data_file.parent / "status.json", encoding="utf-8") as f:
                return bool(json.load(f).get("blocked"))
        except Exception:
            return False

    def _standings_blocked_word(self, last_ok):
        from datetime import datetime, timedelta
        try:
            lo = datetime.fromisoformat(str(last_ok)).astimezone().replace(tzinfo=None)
            today = (datetime.now() - timedelta(minutes=int(self.config.get("standings_day_rollover_minutes", 120)))).date()
            n = (today - lo.date()).days
            if n <= 0:
                return "TODAY", lo
            if n == 1:
                return "YESTERDAY", lo
            if n <= int(self.config.get("standings_asof_weekday_days", 6)):
                return lo.strftime("%A").upper(), lo
            return "%d/%d" % (lo.month, lo.day), lo
        except Exception:
            return "", None

    def _standings_blocked_card(self) -> Image.Image:
        last_ok = None
        try:
            with open(self.standings_data_file.parent / "status.json", encoding="utf-8") as f:
                last_ok = json.load(f).get("last_ok")
        except Exception:
            last_ok = None
        word, lo = self._standings_blocked_word(last_ok) if last_ok else ("", None)
        font = None
        try:
            name = str(self.config.get("standings_blocked_font") or "8x13.bdf")
            for sz in (13, 12, 14, 11, 10, 9, 8):
                try:
                    font = ImageFont.truetype(str(FONT_FILE.parent / name), sz)
                    break
                except Exception:
                    font = None
        except Exception:
            font = None
        if not word or font is None:
            text = str(self.config.get("standings_blocked_message") or "HNA FEED BLOCKED")
            font = self._standings_font(8)
            img = Image.new("RGB", (self._width(text, font) + 24, self.H), (0, 0, 0))
            d = ImageDraw.Draw(img)
            d.fontmode = "1"
            d.text((12, max(0, (self.H - 8) // 2)), text, font=font, fill=(255, 70, 70))
            return img
        lines = ["AS OF " + word, lo.strftime("%-I:%M%p")]
        bb = font.getbbox("Hg")
        lh = max(bb[3] - bb[1] + 1, 8)
        widths = [self._width(t, font) for t in lines]
        total = len(lines) * lh + 3 * (len(lines) - 1)
        img = Image.new("RGB", (max(widths) + 24, self.H), (0, 0, 0))
        d = ImageDraw.Draw(img)
        d.fontmode = "1"
        y = max(0, (self.H - total) // 2)
        for t, w in zip(lines, widths):
            d.text((12 + (max(widths) - w) // 2, y - bb[1]), t, font=font, fill=GREY)
            y += lh + 3
        return img

    def _standings_pick_font(self, name, sizes):
        cache = self.__dict__.setdefault("_standings_pickf", {})
        ck = (name, tuple(sizes))
        if ck in cache:
            return cache[ck]
        path = FONT_FILE.parent / name
        font = None
        for sz in sizes:
            try:
                font = ImageFont.truetype(str(path), sz)
                break
            except Exception:
                font = None
        if font is None:
            self.logger.warning("Font %s not usable, using the default", name)
            font = self._standings_font(8)
        cache[ck] = font
        return font

    def _standings_tw(self, text, font):
        try:
            return int(font.getlength(text) + 0.999)
        except Exception:
            return self._width(text, font)

    def _standings_text_img(self, lines, font):
        bb = font.getbbox("Hg")
        lh = max(bb[3] - bb[1] + 1, 8)
        widths = [sum(self._standings_tw(t, font) for t, _c in segs) for segs in lines]
        w = max(widths) if widths else 1
        h = len(lines) * lh + (len(lines) - 1)
        img = Image.new("RGB", (max(1, w), max(1, h)), (0, 0, 0))
        d = ImageDraw.Draw(img)
        d.fontmode = "1"
        y = 0
        for segs in lines:
            x = 0
            for t, col in segs:
                d.text((x, y - bb[1]), t, font=font, fill=col)
                x += self._standings_tw(t, font)
            y += lh + 1
        return img

    @staticmethod
    def _standings_put(canvas, tile, x, y):
        if tile.mode == "RGBA":
            canvas.paste(tile, (x, y), tile)
        else:
            canvas.paste(tile.convert("RGB"), (x, y))

    @staticmethod
    def _standings_fmt_rec(t):
        w, l = int(t.get("w", 0)), int(t.get("l", 0))
        tie, otl = int(t.get("t", 0)), int(t.get("otl", 0))
        if tie or otl:
            return "%d-%d-%d-%d" % (w, l, tie, otl)
        return "%d-%d" % (w, l)

    def _standings_team_item(self, rank, t):
        H = self.H
        name = str(t.get("team", ""))
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
        label = self.standings_short_names.get(name, name)[:14]
        rf, bf = self._standings_rf, self._standings_bf
        rtxt = str(rank)
        rw = self._standings_tw(rtxt, rf)
        lsz = max(8, min(self.H, int(self.standings_logo_sizes.get(slug, self.H - 4))))
        logo = self._standings_logo_tile(slug, name, lsz, max(lsz, self.standings_logo_max_w))
        pts = "%dPTS" % int(t.get("pts", 0))
        text = self._standings_text_img([[(label, WHITE)], [(self._standings_fmt_rec(t), WHITE), ("  " + pts, STANDINGS_ORANGE)]], bf)
        img = Image.new("RGB", (rw + 6 + logo.width + 6 + text.width + 2, H), (0, 0, 0))
        d = ImageDraw.Draw(img)
        d.fontmode = "1"
        bb = rf.getbbox(rtxt)
        d.text((0, (H - (bb[3] - bb[1])) // 2 - bb[1]), rtxt, font=rf, fill=WHITE)
        x = rw + 6
        self._standings_put(img, logo, x, (H - logo.height) // 2)
        x += logo.width + 6
        img.paste(text, (x, (H - text.height) // 2))
        return img

    def _standings_div_header(self, key):
        upper_key = str(key).upper()
        big = DIVISION_TITLE_OVERRIDES.get(upper_key, upper_key)
        rf = self._standings_rf
        bw = self._standings_tw(big, rf)
        text = self._standings_text_img([[("DIVISION", WHITE)], [("STANDINGS", GREY)]], self._standings_bf)
        img = Image.new("RGB", (bw + 10 + text.width + 2, self.H), (0, 0, 0))
        d = ImageDraw.Draw(img)
        d.fontmode = "1"
        bb = rf.getbbox(big)
        d.text((0, (self.H - (bb[3] - bb[1])) // 2 - bb[1]), big, font=rf, fill=WHITE)
        img.paste(text, (bw + 10, (self.H - text.height) // 2))
        return img

    def _standings_asof_word(self, data):
        raw = str(data.get("as_of", "")).strip()
        try:
            from datetime import date, datetime, timedelta
            m, d = raw.split("/")[:2]
            today = (datetime.now() - timedelta(minutes=int(self.config.get("standings_day_rollover_minutes", 90)))).date()
            x = date(today.year, int(m), int(d))
            if x > today:
                x = date(today.year - 1, int(m), int(d))
            n = (today - x).days
            if n == 0:
                return "TODAY"
            if n == 1:
                return "YESTERDAY"
            if 2 <= n <= int(self.config.get("standings_asof_weekday_days", 6)):
                return x.strftime("%A").upper()
        except Exception:
            pass
        return raw

    def _standings_asof_is_today(self, data) -> bool:
        raw = str(data.get("as_of", "")).strip()
        try:
            from datetime import date, datetime, timedelta
            m, d = raw.split("/")[:2]
            today = (datetime.now() - timedelta(minutes=int(self.config.get("standings_day_rollover_minutes", 90)))).date()
            x = date(today.year, int(m), int(d))
            if x > today:
                x = date(today.year - 1, int(m), int(d))
            return (today - x).days == 0
        except Exception:
            return False

    def _standings_asof_item(self, data):
        lines = [[("AS OF " + self._standings_asof_word(data), GREY)]]
        tm = str(data.get("as_of_time", "")).strip()
        if tm:
            lines.append([(tm, DIM)])
        text = self._standings_text_img(lines, self._standings_bf)
        img = Image.new("RGB", (text.width + 2, self.H), (0, 0, 0))
        img.paste(text, (0, (self.H - text.height) // 2))
        return img

    def _standings_items_for(self, mode=None):
        self._standings_logos = self._standings_index_logos()
        self._standings_bf = self._standings_pick_font(self.standings_body_font_name, (13, 12, 14, 11, 10, 9, 8))
        self._standings_rf = self._standings_pick_font(self.standings_rank_font_name, (27, 26, 28, 24, 20, 16, 12, 8))
        items: List[Image.Image] = []
        if "hna" in self._standings_logos:
            items.append(self._standings_full_height(self._standings_logo_tile("hna", "HNA", max(8, self.H - 4))))
        if self._standings_feed_blocked():
            try:
                items.append(self._standings_blocked_card())
            except Exception as ex:
                self.logger.warning("Blocked card failed: %s", ex)
        for div in self._standings_shown_cards(mode):
            try:
                items.append(self._standings_div_header(div.get("key", "")))
            except Exception as ex:
                self.logger.warning("Division header failed: %s", ex)
            for i, t in enumerate(div.get("teams", []), 1):
                try:
                    items.append(self._standings_team_item(i, t))
                except Exception as ex:
                    self.logger.warning("Skipping a standings card: %s", ex)
        if self.standings_show_asof and self._standings_cards and not self._standings_asof_is_today(self._standings_cards[0]):
            try:
                items.append(self._standings_asof_item(self._standings_cards[0]))
            except Exception as ex:
                self.logger.warning("As-of card failed: %s", ex)
        return items

    def _standings_build_strip(self) -> bool:
        if not self._standings_shown_cards():
            return False
        items = self._standings_items_for()
        if not items:
            return False
        self._standings_apply_scroll_speed()
        self.standings_scroll.create_scrolling_image(
            items, item_gap=self.standings_item_gap, element_gap=self.standings_element_gap)
        self._standings_cycle_complete = False
        return True

    def _standings_estimate_seconds(self, mode) -> float:
        key = (mode, self._standings_mtime, self.standings_show_cfg, self.standings_body_font_name,
               self.standings_rank_font_name, self.standings_frame_hold, self.standings_pixels_per_frame)
        if key in self._standings_dur_cache:
            return self._standings_dur_cache[key]
        if not self._standings_shown_cards(mode):
            secs = 1.0
        else:
            items = self._standings_items_for(mode)
            width = (self.W + sum(i.width for i in items)
                     + self.standings_item_gap * max(0, len(items) - 1) + self.standings_element_gap * len(items))
            pps = (100.0 / self.standings_frame_hold) * self.standings_pixels_per_frame
            secs = width / pps * 1.18 + LOOP_HOLD_SECONDS
        if len(self._standings_dur_cache) > 8:
            self._standings_dur_cache.clear()
        self._standings_dur_cache[key] = secs
        return secs

    def _standings_set_scrolling(self, on: bool) -> None:
        try:
            if on:
                try:
                    self.display_manager.set_scrolling_state(True, frame_hold=self.standings_frame_hold)
                except TypeError:
                    self.display_manager.set_scrolling_state(True)
            else:
                self.display_manager.set_scrolling_state(False)
        except AttributeError:
            pass

    def _standings_show_message(self, text: str) -> None:
        self._standings_set_scrolling(False)
        img = Image.new("RGB", (self.W, self.H), (0, 0, 0))
        d = ImageDraw.Draw(img)
        d.fontmode = "1"
        f = self._standings_font(8)
        d.text((max(0, (self.W - self._width(text, f)) // 2), (self.H - 8) // 2),
               text, font=f, fill=(220, 220, 220))
        self.display_manager.image = img
        try:
            self.display_manager.draw = ImageDraw.Draw(img)
        except Exception:
            pass
        self.display_manager.update_display()

    def _standings_display(self, force_clear: bool = False) -> None:
        self._standings_load_cards()
        if not self._standings_shown_cards():
            return False
        if not self.standings_scroll.cached_image or force_clear:
            if not self._standings_build_strip():
                self._standings_show_message("STANDINGS ERROR")
                return
        if force_clear:
            self.standings_scroll.reset_scroll()
            self._standings_cycle_complete = False

        self._standings_set_scrolling(True)
        pdu = getattr(self.display_manager, "process_deferred_updates", None)
        if callable(pdu):
            pdu()

        self.standings_scroll.update_scroll_position()
        if self.standings_scroll.is_scroll_complete():
            now = time.time()
            if not self._standings_cycle_complete:
                self._standings_cycle_complete = True
                self._standings_complete_at = now
            # Once complete, hold frozen on the final frame. Looping back into
            # a fresh pass here used to race the framework's own page-switch
            # timer (driven by the same single-pass duration estimate), so a
            # restarted scroll would get cut off partway through. Letting the
            # framework switch pages on its own schedule avoids that glitch.

        visible = self.standings_scroll.get_visible_portion()
        if visible:
            self.display_manager.image.paste(visible, (0, 0))
            self.display_manager.update_display()
        self.standings_scroll.log_frame_rate()

    def _standings_get_display_duration(self) -> float:
        return float(self._standings_estimate_seconds(None))

    def _standings_get_cycle_duration(self) -> float:
        return float(self._standings_estimate_seconds(None))

    def _standings_is_cycle_complete(self) -> bool:
        if not self._standings_shown_cards():
            return True
        return self._standings_cycle_complete

    def _standings_reset_cycle_state(self) -> None:
        self._standings_cycle_complete = False
        try:
            self.standings_scroll.reset_scroll()
        except Exception:
            pass

    # ======================================================================
    # TEAM LEADERS (team_leaders)
    # ======================================================================
    def _teamleaders_apply_scroll_speed(self) -> None:
        if float(self.teamleaders_pixels_per_frame).is_integer():
            self.teamleaders_scroll.set_frame_based_scrolling(False)
            self.teamleaders_scroll.set_pixels_per_frame(int(self.teamleaders_pixels_per_frame))
        else:
            self.teamleaders_scroll.set_frame_based_scrolling(True)
            self.teamleaders_scroll.set_scroll_speed(self.teamleaders_pixels_per_frame)
            self.teamleaders_scroll.set_scroll_delay(max(0.001, self.teamleaders_frame_hold * 0.01))

    def _teamleaders_load_data(self, force: bool = False) -> bool:
        try:
            mtime = self.teamleaders_data_file.stat().st_mtime
        except OSError:
            return False
        if not force and mtime == self._teamleaders_mtime:
            return False
        try:
            with open(self.teamleaders_data_file, encoding="utf-8") as f:
                data = json.load(f)
        except Exception as ex:
            self.logger.warning("Could not read %s: %s", self.teamleaders_data_file, ex)
            return False
        self._teamleaders_mtime = mtime
        self._teamleaders_data = data if isinstance(data, dict) else {}
        self.teamleaders_scroll.clear_cache()
        self._teamleaders_dur_cache.clear()
        return True

    def _teamleaders_teams_playing_today(self) -> Optional[set]:
        if not self.teamleaders_only_teams_playing_today:
            return None
        try:
            with open(self.teamleaders_schedule_file, encoding="utf-8") as f:
                sched = json.load(f)
        except Exception:
            self.logger.warning("Could not read schedule file %s for today's-teams filter", self.teamleaders_schedule_file)
            return set()
        cards = sched.get("cards") or []
        from datetime import datetime, timedelta
        today = (datetime.now() - timedelta(minutes=self.teamleaders_schedule_rollover_minutes)).date().isoformat()
        teams = set()
        for c in cards:
            if not isinstance(c, dict):
                continue
            if str(c.get("iso", "")) != today:
                continue
            if c.get("home"):
                teams.add(str(c["home"]))
            if c.get("away"):
                teams.add(str(c["away"]))
        return teams

    def _teamleaders_shown_teams(self) -> List[Dict[str, Any]]:
        if not self.teamleaders_enabled:
            return []
        rows = self._teamleaders_data.get("teams") or []
        teams_today = self._teamleaders_teams_playing_today()
        any_explicit_on = any(
            self.config.get("teamleaders_show_team_" + self._slug(str(t.get("team", ""))), False)
            for t in rows if isinstance(t, dict)
        )
        out = []
        for t in rows:
            if not isinstance(t, dict):
                continue
            name = str(t.get("team", ""))
            if not any_explicit_on:
                if teams_today is None or name in teams_today:
                    out.append(t)
                continue
            if not self.config.get("teamleaders_show_team_" + self._slug(name), False):
                continue
            if teams_today is not None and name not in teams_today:
                continue
            out.append(t)
        return out

    def _teamleaders_players_for(self, team: Dict[str, Any]) -> List[Dict[str, Any]]:
        rows = team.get("players") or []
        return [r for r in rows if isinstance(r, dict)][: self.teamleaders_count]

    def _teamleaders_any_players(self) -> bool:
        return any(self._teamleaders_players_for(t) for t in self._teamleaders_shown_teams())

    def _teamleaders_font(self, size: int):
        if size == 8 and self.teamleaders_body_font:
            return self._teamleaders_body()
        if size == 16 and self.teamleaders_rank_font:
            return self._teamleaders_rank()
        f = self._teamleaders_fonts.get(size)
        if f is None:
            try:
                f = ImageFont.truetype(str(FONT_FILE), size)
            except Exception as ex:
                self.logger.warning("Font load failed (%s); using default", ex)
                f = ImageFont.load_default()
            self._teamleaders_fonts[size] = f
        return f

    def _teamleaders_index_logos(self) -> Dict[str, Path]:
        out: Dict[str, Path] = {}
        try:
            for p in self.teamleaders_logo_dir.iterdir():
                if p.suffix.lower() == ".png":
                    out[p.stem.lower()] = p
        except OSError as ex:
            self.logger.warning("Could not read logo folder %s: %s", self.teamleaders_logo_dir, ex)
        return out

    def _teamleaders_logo(self, key: str, name: str) -> Image.Image:
        size = max(8, self.H - 4)
        path = self._teamleaders_logos.get((key or "").lower())
        if path:
            try:
                im = Image.open(path).convert("RGBA")
                bb = im.getchannel("A").getbbox()
                if bb:
                    im = im.crop(bb)
                scale = min(44 / im.width, size / im.height)
                im = im.resize((max(1, round(im.width * scale)), max(1, round(im.height * scale))), Image.LANCZOS)
                tile = Image.new("RGB", (im.width, self.H), (0, 0, 0))
                tile.paste(im, (0, (self.H - im.height) // 2), im)
                return tile
            except Exception as ex:
                self.logger.warning("Bad logo %s: %s", path, ex)
        tile = Image.new("RGB", (size, self.H), (0, 0, 0))
        d = ImageDraw.Draw(tile)
        d.fontmode = "1"
        top = (self.H - size) // 2
        d.rectangle([0, top, size - 1, top + size - 1], outline=DIM)
        ab = self._abbr(name)
        f = self._teamleaders_font(8)
        d.text(((size - self._width(ab, f)) // 2, top + (size - 8) // 2), ab, font=f, fill=WHITE)
        return tile

    def _teamleaders_tw(self, text, font, size):
        if isinstance(text, list):
            return sum(self._teamleaders_tw(t, font, size) for t, _c in text)
        parts = text.split("\x01")
        return sum(self._width(p, font) for p in parts) + max(1, size // 2) * (len(parts) - 1)

    def _teamleaders_draw_text(self, d, x, y, text, font, fill, size):
        if isinstance(text, list):
            for t, c in text:
                self._teamleaders_draw_text(d, x, y, t, font, c or fill, size)
                x += self._teamleaders_tw(t, font, size)
            return
        for i, part in enumerate(text.split("\x01")):
            if i:
                x += max(1, size // 2)
            d.text((x, y), part, font=font, fill=fill)
            x += self._width(part, font)

    def _teamleaders_body(self):
        f = self._teamleaders_fonts.get("body")
        if f is None:
            path = FONT_FILE.parent / self.teamleaders_body_font
            for sz in [13] + list(range(4, 33)):
                try:
                    f = ImageFont.truetype(str(path), sz)
                    break
                except Exception:
                    continue
            if f is None:
                f = ImageFont.truetype(str(FONT_FILE), 8)
            self._teamleaders_fonts["body"] = f
        return f

    def _teamleaders_rank(self):
        f = self._teamleaders_fonts.get("rank")
        if f is None:
            path = FONT_FILE.parent / self.teamleaders_rank_font
            for sz in [27] + list(range(4, 41)):
                try:
                    f = ImageFont.truetype(str(path), sz)
                    break
                except Exception:
                    continue
            if f is None:
                f = ImageFont.truetype(str(FONT_FILE), 16)
            self._teamleaders_fonts["rank"] = f
        return f

    def _teamleaders_line_h(self, f, s):
        if f is self._teamleaders_fonts.get("body") or f is self._teamleaders_fonts.get("rank"):
            try:
                a, d = f.getmetrics()
                return a + d
            except Exception:
                return 13
        return s

    def _teamleaders_text_block(self, lines, align: str = "left") -> Image.Image:
        fonts = [self._teamleaders_font(s) for _t, s, _c in lines]
        widths = [self._teamleaders_tw(t, f, s) for (t, s, _c), f in zip(lines, fonts)]
        bw = max(widths + [1])
        hts = [self._teamleaders_line_h(f, s) for (_t, s, _c), f in zip(lines, fonts)]
        total = sum(hts) + 3 * (len(lines) - 1)
        img = Image.new("RGB", (bw, self.H), (0, 0, 0))
        d = ImageDraw.Draw(img)
        d.fontmode = "1"
        y = max(0, (self.H - total) // 2)
        for (t, s, c), f, w, hh in zip(lines, fonts, widths, hts):
            x = 0 if align == "left" else (bw - w) // 2
            self._teamleaders_draw_text(d, x, y, t, f, c, s)
            y += hh + 3
        return img

    def _teamleaders_row(self, parts, pad: int = 6) -> Image.Image:
        width = sum(p.width for p in parts) + pad * (len(parts) - 1)
        img = Image.new("RGB", (max(1, width), self.H), (0, 0, 0))
        x = 0
        for p in parts:
            img.paste(p, (x, 0))
            x += p.width + pad
        return img

    def _teamleaders_title_item(self, team: Dict[str, Any]) -> Image.Image:
        name = str(team.get("team", ""))
        parts = []
        slug = self._slug(name)
        if slug in self._teamleaders_logos:
            parts.append(self._teamleaders_logo(slug, name))
        parts.append(self._teamleaders_text_block([(str(team.get("title") or name).upper(), 8, WHITE), ("LEADERS", 8, WHITE)]))
        return self._teamleaders_row(parts)

    def _teamleaders_player_item(self, p: Dict[str, Any], rank: int) -> Image.Image:
        rank_img = self._teamleaders_text_block([(str(rank), 16, WHITE)], align="center")
        num = p.get("num")
        player_name = str(p.get("name", "?"))
        stat_colors = self._leaders_team_colors(str(p.get("team", "")))
        if num not in (None, ""):
            name = [("#%s " % num, stat_colors[0]), (player_name, WHITE)]
        else:
            name = player_name
        segs = []
        stat_idx = [0]

        def _add(val, label):
            if segs:
                segs.append((" ", None))
            color = stat_colors[stat_idx[0] % 2]
            stat_idx[0] += 1
            segs.append(("%s\x01%s" % (val, label), color))

        extra = self.teamleaders_show_extra
        if extra and p.get("gp") is not None:
            _add(p["gp"], "GP")
        _add(p.get("g", 0), "G")
        _add(p.get("a", 0), "A")
        _add(p.get("pts", 0), "PTS")
        if extra and p.get("ppg") is not None:
            _add(p["ppg"], "P/G")
        text = self._teamleaders_text_block([(name, 8, WHITE), (segs, 8, WHITE)])
        return self._teamleaders_row([rank_img, text])

    def _teamleaders_asof_word(self):
        raw = str(self._teamleaders_data.get("as_of", "")).strip()
        try:
            from datetime import date, datetime, timedelta
            m, d = raw.split("/")[:2]
            today = (datetime.now() - timedelta(minutes=int(self.config.get("teamleaders_day_rollover_minutes", 90)))).date()
            x = date(today.year, int(m), int(d))
            if x > today:
                x = date(today.year - 1, int(m), int(d))
            n = (today - x).days
            if n == 0:
                return "TODAY"
            if n == 1:
                return "YESTERDAY"
            if 2 <= n <= int(self.config.get("teamleaders_asof_weekday_days", 6)):
                return x.strftime("%A").upper()
        except Exception:
            pass
        return raw

    def _teamleaders_asof_is_today(self) -> bool:
        raw = str(self._teamleaders_data.get("as_of", "")).strip()
        try:
            from datetime import date, datetime, timedelta
            m, d = raw.split("/")[:2]
            today = (datetime.now() - timedelta(minutes=int(self.config.get("teamleaders_day_rollover_minutes", 90)))).date()
            x = date(today.year, int(m), int(d))
            if x > today:
                x = date(today.year - 1, int(m), int(d))
            return (today - x).days == 0
        except Exception:
            return False

    def _teamleaders_asof_item(self) -> Image.Image:
        lines = [("AS OF " + self._teamleaders_asof_word(), 8, WHITE)]
        if self._teamleaders_data.get("as_of_time"):
            lines.append((str(self._teamleaders_data["as_of_time"]), 8, WHITE))
        return self._teamleaders_text_block(lines, align="center")

    def _teamleaders_items(self) -> List[Image.Image]:
        self._teamleaders_logos = self._teamleaders_index_logos()
        items = []
        for team in self._teamleaders_shown_teams():
            items.append(self._teamleaders_title_item(team))
            for i, p in enumerate(self._teamleaders_players_for(team), 1):
                try:
                    items.append(self._teamleaders_player_item(p, i))
                except Exception as ex:
                    self.logger.warning("Skipping a player: %s", ex)
        if self.teamleaders_show_as_of and self._teamleaders_data.get("as_of") and not self._teamleaders_asof_is_today():
            items.append(self._teamleaders_asof_item())
        return items

    def _teamleaders_build_strip(self) -> bool:
        if not self._teamleaders_any_players():
            return False
        items = self._teamleaders_items()
        self._teamleaders_apply_scroll_speed()
        self.teamleaders_scroll.create_scrolling_image(
            items, item_gap=self.teamleaders_item_gap, element_gap=self.teamleaders_element_gap)
        self._teamleaders_cycle_complete = False
        return True

    def _teamleaders_estimate_seconds(self) -> float:
        key = (self._teamleaders_mtime, self.teamleaders_count, self.teamleaders_show_as_of,
               self.teamleaders_frame_hold, self.teamleaders_pixels_per_frame)
        if key in self._teamleaders_dur_cache:
            return self._teamleaders_dur_cache[key]
        if not self._teamleaders_any_players():
            secs = 1.0
        else:
            items = self._teamleaders_items()
            width = (self.W + sum(i.width for i in items)
                     + self.teamleaders_item_gap * max(0, len(items) - 1) + self.teamleaders_element_gap * len(items))
            pps = (100.0 / self.teamleaders_frame_hold) * self.teamleaders_pixels_per_frame
            secs = width / pps * 1.18 + LOOP_HOLD_SECONDS
        self._teamleaders_dur_cache[key] = secs
        return secs

    def _teamleaders_set_scrolling(self, on: bool) -> None:
        try:
            if on:
                try:
                    self.display_manager.set_scrolling_state(True, frame_hold=self.teamleaders_frame_hold)
                except TypeError:
                    self.display_manager.set_scrolling_state(True)
            else:
                self.display_manager.set_scrolling_state(False)
        except AttributeError:
            pass

    def _teamleaders_show_message(self, text: str) -> None:
        self._teamleaders_set_scrolling(False)
        img = Image.new("RGB", (self.W, self.H), (0, 0, 0))
        d = ImageDraw.Draw(img)
        d.fontmode = "1"
        f = self._teamleaders_font(8)
        d.text((max(0, (self.W - self._width(text, f)) // 2), (self.H - 8) // 2),
               text, font=f, fill=(220, 220, 220))
        self.display_manager.image = img
        try:
            self.display_manager.draw = ImageDraw.Draw(img)
        except Exception:
            pass
        self.display_manager.update_display()

    def _teamleaders_display(self, force_clear: bool = False) -> None:
        self._teamleaders_load_data()
        if not self._teamleaders_any_players():
            return False
        if not self.teamleaders_scroll.cached_image or force_clear:
            if not self._teamleaders_build_strip():
                self._teamleaders_show_message("LEADERS ERROR")
                return
        if force_clear:
            self.teamleaders_scroll.reset_scroll()
            self._teamleaders_cycle_complete = False
        self._teamleaders_set_scrolling(True)
        pdu = getattr(self.display_manager, "process_deferred_updates", None)
        if callable(pdu):
            pdu()
        self.teamleaders_scroll.update_scroll_position()
        if self.teamleaders_scroll.is_scroll_complete():
            now = time.time()
            if not self._teamleaders_cycle_complete:
                self._teamleaders_cycle_complete = True
                self._teamleaders_complete_at = now
            # Once complete, hold frozen on the final frame. Looping back into
            # a fresh pass here used to race the framework's own page-switch
            # timer (driven by the same single-pass duration estimate), so a
            # restarted scroll would get cut off partway through. Letting the
            # framework switch pages on its own schedule avoids that glitch.
        visible = self.teamleaders_scroll.get_visible_portion()
        if visible:
            self.display_manager.image.paste(visible, (0, 0))
            self.display_manager.update_display()
        self.teamleaders_scroll.log_frame_rate()

    def _teamleaders_get_display_duration(self) -> float:
        return float(self._teamleaders_estimate_seconds())

    def _teamleaders_is_cycle_complete(self) -> bool:
        if not self._teamleaders_any_players():
            return True
        return self._teamleaders_cycle_complete

    def _teamleaders_reset_cycle_state(self) -> None:
        self._teamleaders_cycle_complete = False
        try:
            self.teamleaders_scroll.reset_scroll()
        except Exception:
            pass

    # ======================================================================
    # BasePlugin dispatch (routes to whichever mode is currently active)
    # ======================================================================
    def display(self, display_mode=None, force_clear: bool = False) -> None:
        self._active_mode = display_mode
        if display_mode in ("hna_recent", "hna_upcoming"):
            self._cards_display(display_mode, force_clear)
        elif display_mode == "hna_leaders":
            self._leaders_display(force_clear)
        elif display_mode == "hna_standings":
            self._standings_display(force_clear)
        elif display_mode == "team_leaders":
            self._teamleaders_display(force_clear)
        elif display_mode == "hna_goalies":
            self._goalies_display(force_clear)
        elif display_mode == "hna_team_schedule":
            self._tsched_display(force_clear)
        else:
            self.logger.warning("Unknown display_mode %r; defaulting to hna_recent", display_mode)
            self._active_mode = "hna_recent"
            self._cards_display("hna_recent", force_clear)

    def get_display_duration(self) -> float:
        if self._active_mode in ("hna_recent", "hna_upcoming"):
            return self._cards_get_display_duration()
        if self._active_mode == "hna_leaders":
            return self._leaders_get_display_duration()
        if self._active_mode == "hna_standings":
            return self._standings_get_display_duration()
        if self._active_mode == "team_leaders":
            return self._teamleaders_get_display_duration()
        if self._active_mode == "hna_goalies":
            return self._goalies_get_display_duration()
        if self._active_mode == "hna_team_schedule":
            return self._tsched_get_display_duration()
        return 15.0

    def get_cycle_duration(self, display_mode=None) -> float:
        mode = display_mode or self._active_mode
        if mode in ("hna_recent", "hna_upcoming"):
            return self._cards_get_cycle_duration(mode)
        if mode == "hna_leaders":
            return self._leaders_get_display_duration()
        if mode == "hna_standings":
            return self._standings_get_cycle_duration()
        if mode == "team_leaders":
            return self._teamleaders_get_display_duration()
        if mode == "hna_goalies":
            return self._goalies_get_display_duration()
        if mode == "hna_team_schedule":
            return self._tsched_get_display_duration()
        return 15.0

    def supports_dynamic_duration(self) -> bool:
        return True

    def get_dynamic_duration_cap(self):
        if self._active_mode in ("hna_recent", "hna_upcoming"):
            return float(self.cards_max_duration)
        if self._active_mode == "hna_leaders":
            return float(self.leaders_max_duration)
        if self._active_mode == "hna_standings":
            return float(self.standings_max_duration)
        if self._active_mode == "team_leaders":
            return float(self.teamleaders_max_duration)
        if self._active_mode == "hna_goalies":
            return float(self.goalies_max_duration)
        if self._active_mode == "hna_team_schedule":
            return float(self.tsched_max_duration)
        return 180.0

    def is_cycle_complete(self) -> bool:
        if self._active_mode in ("hna_recent", "hna_upcoming"):
            return self._cards_is_cycle_complete()
        if self._active_mode == "hna_leaders":
            return self._leaders_is_cycle_complete()
        if self._active_mode == "hna_standings":
            return self._standings_is_cycle_complete()
        if self._active_mode == "team_leaders":
            return self._teamleaders_is_cycle_complete()
        if self._active_mode == "hna_goalies":
            return self._goalies_is_cycle_complete()
        if self._active_mode == "hna_team_schedule":
            return self._tsched_is_cycle_complete()
        return True

    def reset_cycle_state(self) -> None:
        if self._active_mode in ("hna_recent", "hna_upcoming"):
            self._cards_reset_cycle_state()
        elif self._active_mode == "hna_leaders":
            self._leaders_reset_cycle_state()
        elif self._active_mode == "hna_standings":
            self._standings_reset_cycle_state()
        elif self._active_mode == "team_leaders":
            self._teamleaders_reset_cycle_state()
        elif self._active_mode == "hna_goalies":
            self._goalies_reset_cycle_state()
        elif self._active_mode == "hna_team_schedule":
            self._tsched_reset_cycle_state()

    def has_live_content(self) -> bool:
        return False

    def on_config_change(self, new_config: Dict[str, Any]) -> None:
        try:
            super().on_config_change(new_config)
        except Exception:
            self.config = new_config
        self.config = self._flatten_config(self.config)
        self._read_config()

        self._cards_mtime = None
        self._cards_list = []
        self.cards_scroll.clear_cache()
        self._cards_dur_cache.clear()
        self._cards_load_cards(force=True)

        self._leaders_mtime = None
        self.leaders_scroll.clear_cache()
        self._leaders_dur_cache.clear()
        self._leaders_load_data(force=True)

        self._standings_mtime = None
        self._standings_cards = []
        self.standings_scroll.clear_cache()
        self._standings_dur_cache.clear()
        self._standings_load_cards(force=True)

        self._teamleaders_mtime = None
        self.teamleaders_scroll.clear_cache()
        self._teamleaders_dur_cache.clear()
        self._teamleaders_load_data(force=True)

        self._goalies_mtime = None
        self.goalies_scroll.clear_cache()
        self._goalies_dur_cache.clear()
        self._goalies_load_data(force=True)

        self._tsched_mtime = None
        self._tsched_teams = {}
        self.tsched_scroll.clear_cache()
        self._tsched_dur_cache.clear()
        self._tsched_load_data(force=True)

    def cleanup(self) -> None:
        for scroll in (self.cards_scroll, self.leaders_scroll, self.standings_scroll,
                       self.teamleaders_scroll, self.goalies_scroll, self.tsched_scroll):
            try:
                scroll.clear_cache()
            except Exception:
                pass
