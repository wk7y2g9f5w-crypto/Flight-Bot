"""Auto-updating GGA Teams League leaderboard, rendered from Squabbit.

/post-leaderboard (admin only) posts a graphic of the team standings
in the channel where the command is invoked, for Week 1, 2, 3, 4, 5,
or 6 (default Week 1). Each week has its own live copy per channel — a
later week's post sits alongside the earlier posts, never replacing
them.
The image is rendered from the live Squabbit spectator page (see
src/leaderboard_graphic.py) rather than patched over a static graphic:
the scores overlap the team logos, so repainting old numbers would
leave visible patches in the logos. A background loop re-renders the
graphic and edits the post in place every 15 minutes, skipping the edit
when the rendered image is unchanged. /reset-leaderboard (admin only)
forgets this channel's tracked posts, so a fresh /post-leaderboard
starts clean — use it after deleting a leaderboard post by hand.

Week 1 is Ozarks National (SQUABBIT_URL); Week 2 is Cliffs
(SQUABBIT_URL_WEEK2); Week 3 is Te Arai North
(SQUABBIT_URL_WEEK3); Week 4 is Tobacco Road
(SQUABBIT_URL_WEEK4); Week 5 is Alpine (SQUABBIT_URL_WEEK5);
Week 6 is Buffalo Ridge (SQUABBIT_URL_WEEK6).
A future week adds one entry to WEEKS below
and its matchups/title in src/leaderboard_graphic.py. Each team
name carries its current W-L-T record underneath, computed by the
season standings logic (src/standings_graphic.py) from FINAL
matchups only, so the board and the standings sheet always agree.
"""

import hashlib
import io
import json
import logging
import os
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import aiohttp
import discord
from discord.ext import commands, tasks

from src import db, leaderboard_graphic, standings_graphic

log = logging.getLogger(__name__)

# Squabbit spectator pages for the GGA Teams League Week 1
# (Ozarks National), Week 2 (Cliffs), Week 3 (Te Arai North),
# Week 4 (Tobacco Road), Week 5 (Alpine), and Week 6
# (Buffalo Ridge).
SQUABBIT_URL = "https://app.squabbitgolf.com/w/tournament/TCjfYTziE"
SQUABBIT_URL_WEEK2 = "https://app.squabbitgolf.com/w/tournament/WWlPjwu6vRF"
SQUABBIT_URL_WEEK3 = "https://app.squabbitgolf.com/w/tournament/pX2uYMyE0Ia"
SQUABBIT_URL_WEEK4 = "https://app.squabbitgolf.com/w/tournament/JB9dDi0QaX4"
SQUABBIT_URL_WEEK5 = "https://app.squabbitgolf.com/w/tournament/9ks0nrqTaUL"
SQUABBIT_URL_WEEK6 = "https://app.squabbitgolf.com/w/tournament/dH3CcDXlRPq"

LEADERBOARD_TITLE = "GGA Teams League · Week 1 — Ozarks National"
LEADERBOARD_TITLE_WEEK2 = "GGA Teams League · Week 2 — Cliffs"
LEADERBOARD_TITLE_WEEK3 = "GGA Teams League · Week 3 — Te Arai North"
LEADERBOARD_TITLE_WEEK4 = "GGA Teams League · Week 4 — Tobacco Road"
LEADERBOARD_TITLE_WEEK5 = "GGA Teams League · Week 5 — Alpine"
LEADERBOARD_TITLE_WEEK6 = "GGA Teams League · Week 6 — Buffalo Ridge"

POST_CONTENT = "**GGA Teams League · Week 1 — Ozarks National**"
POST_CONTENT_WEEK2 = "**GGA Teams League · Week 2 — Cliffs**"
POST_CONTENT_WEEK3 = "**GGA Teams League · Week 3 — Te Arai North**"
POST_CONTENT_WEEK4 = "**GGA Teams League · Week 4 — Tobacco Road**"
POST_CONTENT_WEEK5 = "**GGA Teams League · Week 5 — Alpine**"
POST_CONTENT_WEEK6 = "**GGA Teams League · Week 6 — Buffalo Ridge**"

GRAPHIC_FILENAME = "gga-teams-league-week1.png"
GRAPHIC_FILENAME_WEEK2 = "gga-teams-league-week2.png"
GRAPHIC_FILENAME_WEEK3 = "gga-teams-league-week3.png"
GRAPHIC_FILENAME_WEEK4 = "gga-teams-league-week4.png"
GRAPHIC_FILENAME_WEEK5 = "gga-teams-league-week5.png"
GRAPHIC_FILENAME_WEEK6 = "gga-teams-league-week6.png"

FETCH_TIMEOUT_SECONDS = 10
REFRESH_MINUTES = 15

BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0 Safari/537.36"
)

# The spectator page renders three tables server-side, one per format
# view: "Round 1 Scramble", "Strokeplay" (a per-player leaderboard),
# and "Overall Team Total (Team Sum)" (columns #, Name, R1, R2, Tot).
# Each table sits inside a <div class="leaderboard-format"
# data-format="...">, and a <button class="format-chip"
# data-format="..."> names the view. The data-format ids are random
# per tournament, so the parser matches on the label text.
#
# The board follows TWO tables and ignores the Overall Team Total
# view entirely — it stopped loading scores properly (most teams show
# blank even with posted R1 scores), so it is not a usable source:
#   R1: the "Round 1 Scramble" table, one row per team, R1 column.
#   R2: the "Strokeplay" table, one row per player, R2 column,
#       summed per team using the drafted rosters in
#       src/team_rosters.json. A dash means the score is not posted
#       yet; a team's R2 is the sum of its POSTED players only
#       (partial sums show as scores come in), and stays blank until
#       at least one of its three players posts. Tot is R1 + R2.
#       Each row also carries how many of the team's rostered players
#       have posted R2 (posted, roster size) — None when the team has
#       no drafted roster — so the graphic can show whether a score is
#       final (Cayden, 2026-12-03).
# Rows arrive already ranked in Squabbit's order.
Score = str | None
# (team, r1, r2, total, posted, penalty) — posted is (players posted,
# roster size) for R2, or None when the team has no drafted roster;
# penalty is the missing-player strokes added to the team's R2 (0
# when none). A penalty counts as an entered score, so a penalized
# team's posted count reads full (e.g. 3/3) and its round is final.
StandingsRow = tuple[str, Score, Score, Score, tuple[int, int] | None, int]

# Missing-player penalties: team -> player -> strokes added to the
# team's R2 (singles) score. Cayden 2026-12-04: Ephraim Israel (Bills,
# B pot) failed to post his R2 round on time, so the Bills take +8 on
# their singles team score (corrected from +5 late the same evening).
# The penalty counts as the third entered score, so the posted count
# reads 3/3 — the count symbolizes how many scores have been entered.
# The penalty applies while the player hasn't posted; if he posts
# later, his score replaces it. Week 1 only — clear when the rosters
# change for a future week.
MISSING_PLAYER_PENALTIES: dict[str, dict[str, int]] = {
    "Bills": {"Ephraim Israel": 8},
}

def _load_rosters(filename: str) -> dict[str, list[str]]:
    """Load a drafted-rosters file (team -> its 3 players)."""
    path = Path(__file__).resolve().parent.parent / filename
    with path.open() as f:
        data = json.load(f)
    teams = data["teams"]
    if not isinstance(teams, dict) or not all(
        isinstance(players, list) for players in teams.values()
    ):
        raise ValueError(f"{path} must map each team to a list of players")
    return teams


# Team -> its three drafted players, loaded once at import.
# Week 1's rosters stay frozen (Week 1 is final); Week 2's carry
# Cayden's 2026-12-06 swaps and the 2026-12-11 Hulk0331 correction;
# Week 3 starts from those rosters in its own file, with Cayden's
# 2026-12-18 correction: SKOL permanently replaces Storey on the
# Cowboys from Week 3 onward. Week 4 copies Week 3's file, so SKOL
# carries forward; Week 5 copies Week 4's file, so SKOL and
# BigDawgMike both carry forward, plus Cayden's 2026-12-31
# correction: TBONE replaces Bdog420.2022 on the Cowboys from
# Week 5 onward. Week 6 copies Week 5's file, so TBONE carries
# forward; a future week copies the latest week's file.
TEAM_ROSTERS = _load_rosters("team_rosters.json")
TEAM_ROSTERS_WEEK2 = _load_rosters("team_rosters_week2.json")
TEAM_ROSTERS_WEEK3 = _load_rosters("team_rosters_week3.json")
TEAM_ROSTERS_WEEK4 = _load_rosters("team_rosters_week4.json")
TEAM_ROSTERS_WEEK5 = _load_rosters("team_rosters_week5.json")
TEAM_ROSTERS_WEEK6 = _load_rosters("team_rosters_week6.json")


# Per-week board config: the Squabbit page, the post text, the
# graphic filename, the matchups/header/title, the rosters, and the
# missing-player penalties. Week 1 carries the Bills +8 (Ephraim
# Israel missed the R2 deadline); Weeks 2 and 3 have no penalty;
# Week 4 carries the Bills and Rams +7s (see the Week 4 entry);
# Weeks 5 and 6 have no penalty.
# The rosters are per-week too: Week 1's are frozen, Week 2 carries
# the current teams, Week 3 starts from Week 2 in its own file
# (plus the SKOL-for-Storey Cowboys swap, Cayden 2026-12-18),
# Week 4 copies Week 3, Week 5 copies Week 4 (plus the
# TBONE-for-Bdog420.2022 Cowboys swap, Cayden 2026-12-31), and
# Week 6 copies Week 5.
WEEKS = {
    1: {
        "url": SQUABBIT_URL,
        "title": LEADERBOARD_TITLE,
        "post_content": POST_CONTENT,
        "graphic_filename": GRAPHIC_FILENAME,
        "matchups": leaderboard_graphic.MATCHUPS,
        "header_text": leaderboard_graphic.HEADER_TEXT,
        "graphic_title": leaderboard_graphic.LEADERBOARD_TITLE,
        "rosters": TEAM_ROSTERS,
        "penalties": MISSING_PLAYER_PENALTIES,
    },
    2: {
        "url": SQUABBIT_URL_WEEK2,
        "title": LEADERBOARD_TITLE_WEEK2,
        "post_content": POST_CONTENT_WEEK2,
        "graphic_filename": GRAPHIC_FILENAME_WEEK2,
        "matchups": leaderboard_graphic.MATCHUPS_WEEK2,
        "header_text": leaderboard_graphic.HEADER_TEXT_WEEK2,
        "graphic_title": leaderboard_graphic.LEADERBOARD_TITLE_WEEK2,
        "rosters": TEAM_ROSTERS_WEEK2,
        "penalties": {},
    },
    3: {
        "url": SQUABBIT_URL_WEEK3,
        "title": LEADERBOARD_TITLE_WEEK3,
        "post_content": POST_CONTENT_WEEK3,
        "graphic_filename": GRAPHIC_FILENAME_WEEK3,
        "matchups": leaderboard_graphic.MATCHUPS_WEEK3,
        "header_text": leaderboard_graphic.HEADER_TEXT_WEEK3,
        "graphic_title": leaderboard_graphic.LEADERBOARD_TITLE_WEEK3,
        "rosters": TEAM_ROSTERS_WEEK3,
        "penalties": {},
    },
    4: {
        "url": SQUABBIT_URL_WEEK4,
        "title": LEADERBOARD_TITLE_WEEK4,
        "post_content": POST_CONTENT_WEEK4,
        "graphic_filename": GRAPHIC_FILENAME_WEEK4,
        "matchups": leaderboard_graphic.MATCHUPS_WEEK4,
        "header_text": leaderboard_graphic.HEADER_TEXT_WEEK4,
        "graphic_title": leaderboard_graphic.LEADERBOARD_TITLE_WEEK4,
        "rosters": TEAM_ROSTERS_WEEK4,
        # Cayden 2026-12-25: the no-show penalty scale by pot is
        # A +3 / B +5 / C +7 (Week 1's Ephraim Israel +8 was a
        # one-off correction above the B-pot standard, not the
        # scale). Almost Neo (Bills) and WaterBoy (Rams), both
        # C pot, were each their team's sole unposted R2 player
        # in Week 4, so each team takes +7 on its singles score.
        "penalties": {"Bills": {"Almost Neo": 7}, "Rams": {"WaterBoy": 7}},
    },
    5: {
        "url": SQUABBIT_URL_WEEK5,
        "title": LEADERBOARD_TITLE_WEEK5,
        "post_content": POST_CONTENT_WEEK5,
        "graphic_filename": GRAPHIC_FILENAME_WEEK5,
        "matchups": leaderboard_graphic.MATCHUPS_WEEK5,
        "header_text": leaderboard_graphic.HEADER_TEXT_WEEK5,
        "graphic_title": leaderboard_graphic.LEADERBOARD_TITLE_WEEK5,
        "rosters": TEAM_ROSTERS_WEEK5,
        "penalties": {},
    },
    6: {
        "url": SQUABBIT_URL_WEEK6,
        "title": LEADERBOARD_TITLE_WEEK6,
        "post_content": POST_CONTENT_WEEK6,
        "graphic_filename": GRAPHIC_FILENAME_WEEK6,
        "matchups": leaderboard_graphic.MATCHUPS_WEEK6,
        "header_text": leaderboard_graphic.HEADER_TEXT_WEEK6,
        "graphic_title": leaderboard_graphic.LEADERBOARD_TITLE_WEEK6,
        "rosters": TEAM_ROSTERS_WEEK6,
        "penalties": {},
    },
}


def _normalize_name(name: str) -> str:
    """Match player names case-insensitively, ignoring spaces."""
    return "".join(name.split()).lower()


def _parse_score(value: str) -> int | None:
    """Parse a Squabbit score cell: "E" is 0, "-" is not posted."""
    value = value.strip()
    if value == "-" or not value:
        return None
    if value == "E":
        return 0
    return int(value)


def _format_score(value: int) -> str:
    """Format a computed total Squabbit-style: 0 is "E", else signed."""
    if value == 0:
        return "E"
    if value > 0:
        return f"+{value}"
    return str(value)


class _TableParser(HTMLParser):
    """Collect every <table> on the page with its format view.

    The page renders one table per format view — "Round 1 Scramble",
    "Strokeplay", "Overall Team Total (Team Sum)" — each inside a
    <div class="leaderboard-format" data-format="...">, with a
    matching <button class="format-chip" data-format="...">LABEL</button>
    naming the view. The data-format ids are random per tournament,
    so the label text (not the id) is the stable identifier.
    """

    def __init__(self) -> None:
        super().__init__()
        # (enclosing format id or None, rows) per table, in page order.
        self.tables: list[tuple[str | None, list[list[str]]]] = []
        # format id -> chip label text.
        self.labels: dict[str, str] = {}
        self._current_table: list[list[str]] | None = None
        self._current_row: list[str] | None = None
        self._in_cell = False
        self._cell_text: list[str] = []
        # Stack of data-format ids (or None) for open <div>s.
        self._div_stack: list[str | None] = []
        self._chip_format: str | None = None
        self._chip_text: list[str] = []

    @staticmethod
    def _attrs_dict(attrs: list[tuple[str, str | None]]) -> dict[str, str]:
        return {k: v for k, v in attrs if v is not None}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attrs_dict = self._attrs_dict(attrs)
        if tag == "div":
            self._div_stack.append(attrs_dict.get("data-format"))
        elif tag == "button":
            classes = attrs_dict.get("class", "").split()
            if "format-chip" in classes and "data-format" in attrs_dict:
                self._chip_format = attrs_dict["data-format"]
                self._chip_text = []
        elif tag == "table":
            self._current_table = []
            # Innermost enclosing format div, if any.
            format_id = None
            for entry in reversed(self._div_stack):
                if entry is not None:
                    format_id = entry
                    break
            self.tables.append((format_id, self._current_table))
        elif tag == "tr" and self._current_table is not None:
            self._current_row = []
            self._current_table.append(self._current_row)
        elif tag in ("td", "th") and self._current_row is not None:
            self._in_cell = True
            self._cell_text = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "div":
            if self._div_stack:
                self._div_stack.pop()
        elif tag == "button" and self._chip_format is not None:
            self.labels[self._chip_format] = "".join(self._chip_text).strip()
            self._chip_format = None
            self._chip_text = []
        elif tag in ("td", "th") and self._in_cell:
            self._in_cell = False
            if self._current_row is not None:
                self._current_row.append("".join(self._cell_text).strip())
        elif tag == "tr":
            self._current_row = None
        elif tag == "table":
            self._current_table = None

    def handle_data(self, data: str) -> None:
        if self._in_cell:
            self._cell_text.append(data)
        if self._chip_format is not None:
            self._chip_text.append(data)


def _table_by_label(
    parser: _TableParser, needle: str
) -> list[list[str]] | None:
    """Return the rows of the table whose chip label contains needle."""
    for format_id, table_rows in parser.tables:
        label = parser.labels.get(format_id) if format_id else None
        if label and needle in label.lower():
            return table_rows
    return None


def parse_team_table(
    html: str,
    rosters: dict[str, list[str]] | None = None,
    penalties: dict[str, dict[str, int]] | None = None,
) -> list[StandingsRow]:
    """Combine the scramble and strokeplay tables into team standings.

    R1 comes from the "Round 1 Scramble" table (one row per team);
    R2 is the sum of each team's three players' R2 values from the
    "Strokeplay" table, using the drafted rosters (TEAM_ROSTERS
    unless rosters is passed). The "Overall Team Total" table is
    deliberately ignored — it stopped loading scores properly.
    Returns the team rows in scramble-table order, as
    (team, r1, r2, total, posted, penalty) with None for a
    not-yet-posted score and posted = (players posted, roster size)
    for R2 (None when the team has no drafted roster); penalty is the
    missing-player strokes added to R2 (0 when none).
    A team's R2 sums only its posted players (partial sums show);
    it stays blank until at least one of its three posts. A rostered
    name with no matching Strokeplay row counts as not posted and is
    logged, never fatal — unless MISSING_PLAYER_PENALTIES names that
    player (penalties param, defaults to MISSING_PLAYER_PENALTIES)
    and he is the team's only unposted player: then those strokes
    are added to the team's R2 and the team counts as final. The
    penalty counts as that player's entered score, so the posted
    count reads full (3/3) once it fires. A missing player is a
    no-show only once the rest of the team is done — before that
    he just hasn't played yet, so the penalty waits. If the player
    posts later, his score replaces the penalty. Raises
    ValueError when either table is missing or the scramble table
    has no usable rows. There is deliberately no fallback to the
    Overall table.
    """
    if rosters is None:
        rosters = TEAM_ROSTERS
    if penalties is None:
        penalties = MISSING_PLAYER_PENALTIES
    parser = _TableParser()
    parser.feed(html)
    scramble_rows = _table_by_label(parser, "round 1 scramble")
    if scramble_rows is None:
        raise ValueError("no Round 1 Scramble table found on the Squabbit page")
    strokeplay_rows = _table_by_label(parser, "strokeplay")
    if strokeplay_rows is None:
        raise ValueError("no Strokeplay table found on the Squabbit page")

    # Player R2 scores, keyed by normalized name.
    player_r2: dict[str, int | None] = {}
    for cells in strokeplay_rows:
        if len(cells) < 5:
            continue
        name = cells[1]
        if not name or name.lower() == "name":
            continue
        player_r2[_normalize_name(name)] = _parse_score(cells[3])

    standings: list[StandingsRow] = []
    for cells in scramble_rows:
        if len(cells) < 5:
            continue
        team = cells[1]
        if not team or team.lower() == "name":
            continue
        r1 = None if cells[2] == "-" else cells[2]
        r1_value = _parse_score(cells[2])
        r2_value: int | None = None
        posted: tuple[int, int] | None = None
        penalty = 0
        players = rosters.get(team)
        if players is None:
            log.warning(
                "leaderboard: no roster for team %s; R2 stays blank", team
            )
        else:
            posted_scores: list[int] = []
            missing: list[str] = []
            for player in players:
                score = player_r2.get(_normalize_name(player))
                if score is None:
                    missing.append(player)
                else:
                    posted_scores.append(score)
            penalty_count = 0
            for player in missing:
                pen = (penalties or {}).get(team, {}).get(player)
                # A missing player is a no-show only once the rest of
                # the team is done — before that he just hasn't played
                # yet, so the penalty waits. The sole holdout's
                # penalty closes the team's round.
                if pen is not None and len(posted_scores) == len(players) - 1:
                    log.info(
                        "leaderboard: missing-player penalty +%d "
                        "for %s (team %s)",
                        pen,
                        player,
                        team,
                    )
                    penalty += pen
                    penalty_count += 1
                elif _normalize_name(player) not in player_r2:
                    log.warning(
                        "leaderboard: no Strokeplay row for %s "
                        "(team %s); treating R2 as not posted",
                        player,
                        team,
                    )
            # A penalty counts as the penalized player's entered
            # score, so the posted count reads full (3/3) once it
            # fires — the count symbolizes how many scores have been
            # entered.
            posted = (len(posted_scores) + penalty_count, len(players))
            if posted_scores or penalty:
                r2_value = sum(posted_scores) + penalty
        if r1_value is None and r2_value is None:
            total: Score = None
        elif r1_value is None:
            total = _format_score(r2_value)  # type: ignore[arg-type]
        elif r2_value is None:
            total = r1
        else:
            total = _format_score(r1_value + r2_value)
        standings.append(
            (
                team,
                r1,
                None if r2_value is None else _format_score(r2_value),
                total,
                posted,
                penalty,
            )
        )
    if not standings:
        raise ValueError("Round 1 Scramble table has no team rows")
    return standings


# (player, R2 score) — the score text straight from the Strokeplay
# table ("-5", "E", "+2"), or None when the player has not posted.
SinglesPlayer = tuple[str, Score]
# (team, players, subtotal, posted, penalty) — one team's singles
# group for the Singles (Round 2) board: its rostered players in
# roster order with their R2 scores, the team subtotal (sum of the
# POSTED players only, plus a fired missing-player penalty; None
# until at least one score is in), the posted count (entered,
# roster size) with a fired penalty counting as entered, and the
# penalty strokes added (0 when none). Same partial-sum and
# penalty rules as StandingsRow, so the two boards always agree.
SinglesGroup = tuple[
    str, list[SinglesPlayer], Score, tuple[int, int] | None, int
]


def parse_singles(
    html: str,
    rosters: dict[str, list[str]] | None = None,
    penalties: dict[str, dict[str, int]] | None = None,
) -> list[SinglesGroup]:
    """Per-player R2 (singles) rows grouped by team.

    Reads the same "Strokeplay" table parse_team_table sums for the
    scoreboard's R2, but keeps each rostered player's own score.
    Only rostered players appear — stray Strokeplay rows (a player
    on no roster, e.g. SandTrap) are never looked up and so never
    show. Groups come back in roster-file order, players in roster
    order; ordering for display is the caller's job.

    Missing-player penalties mirror parse_team_table exactly: when
    a penalized player is his team's only unposted player, his row
    shows the penalty strokes as his entered score and the penalty
    counts toward the subtotal and the posted count — the same way
    the scoreboard adds it to the team's R2 — so the singles
    subtotal always equals the scoreboard's R2 for the team. If the
    player posts later, his real score replaces the penalty.
    Raises ValueError when the Strokeplay table is missing.
    """
    if rosters is None:
        rosters = TEAM_ROSTERS
    if penalties is None:
        penalties = MISSING_PLAYER_PENALTIES
    parser = _TableParser()
    parser.feed(html)
    strokeplay_rows = _table_by_label(parser, "strokeplay")
    if strokeplay_rows is None:
        raise ValueError("no Strokeplay table found on the Squabbit page")

    # Player R2 scores, keyed by normalized name.
    player_r2: dict[str, int | None] = {}
    for cells in strokeplay_rows:
        if len(cells) < 5:
            continue
        name = cells[1]
        if not name or name.lower() == "name":
            continue
        player_r2[_normalize_name(name)] = _parse_score(cells[3])

    groups: list[SinglesGroup] = []
    for team, players in rosters.items():
        scores: dict[str, int | None] = {}
        missing: list[str] = []
        for player in players:
            score = player_r2.get(_normalize_name(player))
            scores[player] = score
            if score is None:
                missing.append(player)
        posted_scores = [
            scores[player] for player in players if scores[player] is not None
        ]
        penalty = 0
        entered = len(posted_scores)
        for player in missing:
            pen = (penalties or {}).get(team, {}).get(player)
            # Same gate as parse_team_table: a missing player is a
            # no-show only once the rest of the team is done.
            if pen is not None and len(posted_scores) == len(players) - 1:
                log.info(
                    "leaderboard: missing-player penalty +%d "
                    "for %s (team %s)",
                    pen,
                    player,
                    team,
                )
                scores[player] = pen
                penalty += pen
                entered += 1
            elif _normalize_name(player) not in player_r2:
                log.warning(
                    "leaderboard: no Strokeplay row for %s "
                    "(team %s); treating R2 as not posted",
                    player,
                    team,
                )
        subtotal: Score = None
        if entered:
            subtotal = _format_score(
                sum(s for s in scores.values() if s is not None)
            )
        groups.append(
            (
                team,
                [(player, _format_score(scores[player])
                  if scores[player] is not None else None)
                 for player in players],
                subtotal,
                (entered, len(players)),
                penalty,
            )
        )
    return groups


async def fetch_singles(week: int = 1) -> list[SinglesGroup]:
    """Download the week's Squabbit page and parse its singles rows."""
    config = WEEKS[week]
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
    timeout = aiohttp.ClientTimeout(total=FETCH_TIMEOUT_SECONDS)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(
            config["url"],
            headers={"User-Agent": BROWSER_USER_AGENT},
            proxy=proxy,
        ) as response:
            response.raise_for_status()
            html = await response.text()
    return parse_singles(
        html,
        rosters=config["rosters"],
        penalties=config["penalties"],
    )


async def fetch_standings(week: int = 1) -> list[StandingsRow]:
    """Download the week's Squabbit page and combine its R1/R2 tables."""
    config = WEEKS[week]
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
    timeout = aiohttp.ClientTimeout(total=FETCH_TIMEOUT_SECONDS)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(
            config["url"],
            headers={"User-Agent": BROWSER_USER_AGENT},
            proxy=proxy,
        ) as response:
            response.raise_for_status()
            html = await response.text()
    return parse_team_table(
        html,
        rosters=config["rosters"],
        penalties=config["penalties"],
    )


async def fetch_records(
    week: int, current: list[StandingsRow]
) -> dict[str, str]:
    """Current W-L-T record per team, from the standings sheet logic.

    Every week up to and including this one is run through
    standings_graphic.final_matchup_totals + season_records — the
    exact source the season standings sheet uses — so the scoreboard
    can never disagree with it. Only FINAL matchups count: a team
    carries the record it entered the week with while its game is
    live, and the record moves only when that matchup goes final.
    Earlier weeks are fetched fresh from Squabbit each tick, so a
    corrected score or a newly finalized week flows through on its
    own; nothing is hardcoded per week.
    """
    weeks = []
    for earlier in sorted(w for w in WEEKS if w < week):
        rows = await fetch_standings(earlier)
        matchups = WEEKS[earlier]["matchups"]
        weeks.append(
            (standings_graphic.final_matchup_totals(rows, matchups), matchups)
        )
    matchups = WEEKS[week]["matchups"]
    weeks.append(
        (standings_graphic.final_matchup_totals(current, matchups), matchups)
    )
    records, _streaks = standings_graphic.season_records(weeks)
    return records


def render_graphic(
    standings: list[StandingsRow],
    week: int = 1,
    records: dict[str, str] | None = None,
) -> tuple[bytes, str]:
    """Render the week's standings to PNG bytes plus their SHA-256 hex
    digest. records is fetch_records' W-L-T map, drawn right under
    each team name; without it every team reads 0-0-0."""
    config = WEEKS[week]
    png = leaderboard_graphic.render_leaderboard(
        standings,
        matchups=config["matchups"],
        header_text=config["header_text"],
        title=config["graphic_title"],
        records=records,
    )
    return png, hashlib.sha256(png).hexdigest()


def _leaderboard_file(png: bytes, week: int = 1) -> discord.File:
    return discord.File(
        io.BytesIO(png), filename=WEEKS[week]["graphic_filename"]
    )


async def refresh_leaderboard_posts(bot: Any) -> None:
    """Re-render each week's graphic and edit its posted copies in
    place.

    A refresh that renders identical bytes skips the edit. A fetch or
    render failure logs and skips that week's tick -- posts are never
    deleted and nobody is pinged for a failed tick. A post whose
    message is gone (deleted / no access) has its row removed.
    """
    posts = await db.list_leaderboard_posts(bot.db_path)
    by_week: dict[int, list] = {}
    for row in posts:
        by_week.setdefault(row[4], []).append(row)
    for week, week_posts in sorted(by_week.items()):
        if week not in WEEKS:
            continue
        try:
            standings = await fetch_standings(week)
            records = await fetch_records(week, standings)
            png, render_hash = render_graphic(standings, week, records)
        except Exception:
            log.exception(
                "leaderboard refresh: failed to fetch or render week=%s",
                week,
            )
            continue

        for guild_id, channel_id, message_id, stored_hash, _ in week_posts:
            if stored_hash == render_hash:
                continue
            try:
                channel = bot.get_channel(channel_id)
                message = await channel.fetch_message(message_id)
            except Exception:
                log.warning(
                    "leaderboard refresh: dropping missing post "
                    "guild=%s channel=%s message=%s",
                    guild_id,
                    channel_id,
                    message_id,
                )
                await db.remove_leaderboard_post(
                    bot.db_path,
                    guild_id=guild_id,
                    channel_id=channel_id,
                    message_id=message_id,
                )
                continue
            try:
                await message.edit(
                    content=WEEKS[week]["post_content"],
                    attachments=[_leaderboard_file(png, week)],
                )
            except Exception:
                log.exception(
                    "leaderboard refresh: failed to edit message %s",
                    message_id,
                )
                continue
            await db.update_leaderboard_render_hash(
                bot.db_path,
                guild_id=guild_id,
                channel_id=channel_id,
                message_id=message_id,
                render_hash=render_hash,
            )


class LeaderboardCog(commands.Cog):
    """Posts the live Squabbit leaderboard graphic and refreshes it."""

    def __init__(self, bot: Any) -> None:
        self.bot = bot
        self.refresh_leaderboard.start()

    def cog_unload(self) -> None:
        self.refresh_leaderboard.cancel()

    @tasks.loop(minutes=REFRESH_MINUTES)
    async def refresh_leaderboard(self) -> None:
        await refresh_leaderboard_posts(self.bot)

    @refresh_leaderboard.before_loop
    async def _wait_for_bot(self) -> None:
        await self.bot.wait_until_ready()

    @discord.app_commands.command(
        name="post-leaderboard",
        description=(
            "Post the live leaderboard for Weeks 1-6 — refreshes "
            "from Squabbit every 15 min (admin only)."
        ),
    )
    @discord.app_commands.describe(
        week="Which week's board to post (default Week 1).",
    )
    @discord.app_commands.choices(
        week=[
            discord.app_commands.Choice(name="Week 1", value=1),
            discord.app_commands.Choice(name="Week 2", value=2),
            discord.app_commands.Choice(name="Week 3", value=3),
            discord.app_commands.Choice(name="Week 4", value=4),
            discord.app_commands.Choice(name="Week 5", value=5),
            discord.app_commands.Choice(name="Week 6", value=6),
        ]
    )
    @discord.app_commands.guild_only()
    async def post_leaderboard(
        self, interaction: discord.Interaction, week: int = 1
    ) -> None:
        perms = interaction.user.guild_permissions  # type: ignore[union-attr]
        if not (perms.administrator or perms.manage_guild):
            await interaction.response.send_message(
                "Only admins can post the leaderboard.",
                ephemeral=True,
            )
            return
        if interaction.channel is None or interaction.guild_id is None:
            await interaction.response.send_message(
                "Could not find this channel — try again from a server channel.",
                ephemeral=True,
            )
            return
        # Discord only allows 3 seconds for an interaction reply, and
        # the Squabbit fetch plus the graphic render take longer, so
        # defer first (ephemeral) and answer with a followup below.
        # Without this the command dies with "application did not
        # respond" even when the post itself would have worked.
        await interaction.response.defer(ephemeral=True)
        log.info(
            "post-leaderboard: guild=%s channel=%s user=%s week=%s",
            interaction.guild_id,
            interaction.channel.id,  # type: ignore[union-attr]
            interaction.user.id,
            week,
        )
        try:
            standings = await fetch_standings(week)
            records = await fetch_records(week, standings)
            png, render_hash = render_graphic(standings, week, records)
        except Exception:
            log.exception("post-leaderboard: failed to fetch or render")
            await interaction.followup.send(
                "Could not load the Squabbit leaderboard right now "
                "-- nothing was posted. Try again later.",
                ephemeral=True,
            )
            return

        channel = interaction.channel

        try:
            # One live copy per channel per week: drop this channel's
            # old post for this week first. The other week's post
            # stays untouched.
            for guild_id, channel_id, message_id, _, post_week in (
                await db.list_leaderboard_posts(self.bot.db_path)
            ):
                if channel_id != channel.id or post_week != week:
                    continue
                try:
                    old = await channel.fetch_message(message_id)
                    await old.delete()
                except Exception:
                    pass
                await db.remove_leaderboard_post(
                    self.bot.db_path,
                    guild_id=guild_id,
                    channel_id=channel_id,
                    message_id=message_id,
                )

            message = await channel.send(
                content=WEEKS[week]["post_content"],
                file=_leaderboard_file(png, week),
            )
            await db.add_leaderboard_post(
                self.bot.db_path,
                guild_id=interaction.guild_id,
                channel_id=channel.id,
                message_id=message.id,
                render_hash=render_hash,
                week=week,
            )
        except Exception as exc:
            # Anything failing after the defer used to leave the
            # interaction stuck on "thinking" forever. Answer with an
            # error instead, so the user can just run it again.
            log.exception("post-leaderboard: failed after defer")
            if isinstance(exc, discord.Forbidden):
                # Retrying cannot fix a missing permission — say so
                # plainly instead of asking the user to try again.
                error_message = (
                    "Flight Bot doesn't have permission to post in "
                    "this channel — an admin needs to allow Send "
                    "Messages and Attach Files for the bot here."
                )
            else:
                error_message = (
                    "Something went wrong while posting the leaderboard "
                    "-- try again, and check the channel in case a copy "
                    "already went up."
                )
            try:
                await interaction.followup.send(
                    error_message,
                    ephemeral=True,
                )
            except Exception:
                pass
            return
        log.info(
            "post-leaderboard: posted message=%s channel=%s week=%s",
            message.id,
            channel.id,
            week,
        )
        await interaction.followup.send(
            f"Week {week} leaderboard posted -- it refreshes from "
            "Squabbit about every 15 minutes.",
            ephemeral=True,
        )

    @discord.app_commands.command(
        name="reset-leaderboard",
        description=(
            "Forget this channel's tracked leaderboard posts "
            "(admin only)."
        ),
    )
    @discord.app_commands.guild_only()
    async def reset_leaderboard(
        self, interaction: discord.Interaction
    ) -> None:
        perms = interaction.user.guild_permissions  # type: ignore[union-attr]
        if not (perms.administrator or perms.manage_guild):
            await interaction.response.send_message(
                "Only admins can reset the leaderboard.",
                ephemeral=True,
            )
            return
        if interaction.channel is None or interaction.guild_id is None:
            await interaction.response.send_message(
                "Could not find this channel — try again from a server channel.",
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True)
        channel = interaction.channel
        try:
            rows = await db.list_leaderboard_posts(self.bot.db_path)
        except Exception:
            log.exception("reset-leaderboard: could not list posts")
            await interaction.followup.send(
                "Could not read the tracked leaderboard posts — "
                "try again.",
                ephemeral=True,
            )
            return
        cleared = 0
        failed = 0
        for guild_id, channel_id, message_id, _, _ in rows:
            if channel_id != channel.id:
                continue
            # The live message may already be deleted by hand — that
            # is fine, the point of the reset is to forget it.
            try:
                old = await channel.fetch_message(message_id)
                await old.delete()
            except Exception:
                pass
            try:
                await db.remove_leaderboard_post(
                    self.bot.db_path,
                    guild_id=guild_id,
                    channel_id=channel_id,
                    message_id=message_id,
                )
                cleared += 1
            except Exception:
                log.exception(
                    "reset-leaderboard: could not forget row "
                    "guild=%s channel=%s message=%s",
                    guild_id,
                    channel_id,
                    message_id,
                )
                failed += 1
        log.info(
            "reset-leaderboard: cleared %s failed %s channel=%s",
            cleared,
            failed,
            channel.id,
        )
        if failed:
            await interaction.followup.send(
                f"Cleared {cleared} tracked leaderboard post"
                f"{'s' if cleared != 1 else ''}, but {failed} "
                "could not be forgotten — try the reset again.",
                ephemeral=True,
            )
        elif cleared:
            await interaction.followup.send(
                f"Cleared {cleared} tracked leaderboard post"
                f"{'s' if cleared != 1 else ''} from this channel. "
                "Run /post-leaderboard to post a fresh one.",
                ephemeral=True,
            )
        else:
            await interaction.followup.send(
                "Nothing tracked in this channel — the leaderboard "
                "is already clear. Run /post-leaderboard to post one.",
                ephemeral=True,
            )


async def setup(bot: Any) -> None:
    await bot.add_cog(LeaderboardCog(bot))
