"""Render the GGA Teams League season standings as a PNG graphic.

Same theme as the Week 1 leaderboard graphic (dark navy, gold header,
division panels in a 2x2 grid) — the two graphics are a matched set.
Split by the four three-team divisions; each team shows its W-L-T
record and current win/loss streak. No total column (removed
2026-12-03 at Cayden's ask) — totals still order each division
behind the scenes, but W-L sorts first once games finalize.

W-L and streak come from finalized games only. Each week, every
team plays the one opponent in its scoreboard matchup card, and the
better (lower) total wins — 6 winners and 6 losers a week (Cayden
2026-12-04). Records are W-L-T: a tied matchup gives both teams a
tie (0-0-1) and a T1 streak. Within a division, teams sort by wins
(most first), then ties (most first), then by season total, low
first; teams with no score yet sit at the bottom.
"""
import io

from PIL import Image, ImageDraw

from src.leaderboard_graphic import (
    CARD_FILL,
    CARD_GAP,
    CARD_OUTLINE,
    CARD_W,
    CONF_COLORS,
    DIVIDER,
    GOLD,
    HEADER_GRAY,
    MATCHUPS,
    W,
    _background,
    _draw_segments,
    _draw_tracked_to_width,
    _font_bold,
    _font_semibold,
    _load_font,
    _parse_score,
    _load_logo,
    _matchup_status,
)

HEADER_TEXT = "GGA TEAMS LEAGUE · SEASON STANDINGS"
TITLE_TEXT = "SEASON STANDINGS"
SUBLINE_PREFIX = "WEEK 1 · OZARKS NATIONAL · "
FOOTER_SEGMENTS = [
    ("SEASON TO DATE ", "white"),
    ("· LOW SCORE WINS", "gold"),
]

# Two rows of tall division cards fill the 1290x1613 poster.
CARD_H = 560
CARD_Y = [262, 858]
CARD_LEFT_X = 40
CARD_RIGHT_X = CARD_LEFT_X + CARD_W + CARD_GAP

# (division, [(team name, division, ESPN logo abbreviation), ...])
# Left column is the GNC conference, right column the GAC conference.
DIVISIONS = [
    (
        "GNC NORTH",
        [
            ("Bears", "GNC NORTH", "CHI"),
            ("Vikings", "GNC NORTH", "MIN"),
            ("Packers", "GNC NORTH", "GB"),
        ],
    ),
    (
        "GAC NORTH",
        [
            ("Browns", "GAC NORTH", "CLE"),
            ("Ravens", "GAC NORTH", "BAL"),
            ("Colts", "GAC NORTH", "IND"),
        ],
    ),
    (
        "GNC WEST",
        [
            ("Cowboys", "GNC WEST", "DAL"),
            ("49ers", "GNC WEST", "SF"),
            ("Rams", "GNC WEST", "LAR"),
        ],
    ),
    (
        "GAC EAST",
        [
            ("Bills", "GAC EAST", "BUF"),
            ("Dolphins", "GAC EAST", "MIA"),
            ("Raiders", "GAC EAST", "LV"),
        ],
    ),
]

# Stat column centres, shared by the header labels and the rows.
COL_WL = 375
COL_STRK = 495
ROW_TOPS = (158, 308, 458)

LOGO_OPACITY = 0.38
LOGO_BOX = (170, 120)


def _paste_logo_dim(img, abbr, cx, cy):
    """Faded team logo, dimmer than the leaderboard's so the W-L and
    streak columns stay readable over it."""
    logo = _load_logo(abbr)
    if logo is None:
        return
    logo = logo.copy()
    logo.thumbnail(LOGO_BOX, Image.LANCZOS)
    alpha = logo.getchannel("A").point(lambda v: int(v * LOGO_OPACITY))
    logo.putalpha(alpha)
    img.alpha_composite(
        logo, (int(cx - logo.width / 2), int(cy - logo.height / 2))
    )


def _wins(record: str) -> int:
    """Wins from a "W-L" or "W-L-T" record, 0 when it cannot be read."""
    try:
        return int(record.split("-")[0])
    except (ValueError, AttributeError):
        return 0


def _ties(record: str) -> int:
    """Ties from a "W-L-T" record, 0 for a plain "W-L" record."""
    try:
        parts = record.split("-")
        return int(parts[2]) if len(parts) > 2 else 0
    except (ValueError, AttributeError):
        return 0


def records_from_matchups(totals: dict, matchups=None) -> tuple[dict, dict]:
    """(records, streaks) for one week from matchup totals.

    totals maps team name -> total score string ("-14", "E", "+6",
    or None when not posted). matchups defaults to Week 1's pairings;
    later weeks pass their own. Each scoreboard matchup card is one
    game: the better (lower) total wins, an equal total ties. A win
    is 1-0-0 / W1, a loss 0-1-0 / L1, a tie 0-0-1 / T1. A matchup
    with an unposted total is undecided and leaves both teams
    without a record for the week.
    """
    records: dict[str, str] = {}
    streaks: dict[str, str] = {}
    for (home, *_), (away, *_) in MATCHUPS if matchups is None else matchups:
        # home/away are the team names (the tuple unpacks them);
        # a missing or None total is unposted — _parse_score only
        # takes strings, so normalize to "-" first.
        home_total = _parse_score(totals.get(home) or "-")
        away_total = _parse_score(totals.get(away) or "-")
        if home_total is None or away_total is None:
            continue
        if home_total == away_total:
            records[home] = records[away] = "0-0-1"
            streaks[home] = streaks[away] = "T1"
        else:
            winner, loser = (
                (home, away)
                if home_total < away_total
                else (away, home)
            )
            records[winner], streaks[winner] = "1-0-0", "W1"
            records[loser], streaks[loser] = "0-1-0", "L1"
    return records, streaks


def final_matchup_totals(rows, matchups) -> dict:
    """Totals for FINAL matchups only, from live scoreboard rows.

    rows are (team, R1, R2, total, posted, penalty), None for an
    unposted score. A matchup counts only when the scoreboard card
    itself says FINAL — both scrambles in and both teams fully
    posted in R2 (a missing-player penalty closes a round) — so a
    live or partial score can never move a record. This is the one
    gate between live scores and season_records, shared by the
    standings sheet and the live scoreboard.
    """
    by_name = {
        name: (
            r1 if r1 is not None else "-",
            r2 if r2 is not None else "-",
            tot if tot is not None else "-",
            posted,
            penalty,
        )
        for name, r1, r2, tot, posted, penalty in rows
    }
    totals = {}
    for home, away in matchups:
        home_scores = by_name.get(home[0], ("-", "-", "-", None, 0))
        away_scores = by_name.get(away[0], ("-", "-", "-", None, 0))
        if _matchup_status(home_scores, away_scores)[0] == "FINAL":
            totals[home[0]] = home_scores[2]
            totals[away[0]] = away_scores[2]
    return totals


def season_records(weeks) -> tuple[dict, dict]:
    """Cumulative (records, streaks) from finalized weeks in order.

    weeks is an iterable of (totals, matchups), oldest first. An
    undecided matchup adds no result and does not break a team's
    streak; only finalized games count.
    """
    teams = [team[0] for _, division in DIVISIONS for team in division]
    counts = {team: {"W": 0, "L": 0, "T": 0} for team in teams}
    current: dict[str, tuple[str, int]] = {}
    for totals, matchups in weeks:
        _, weekly_streaks = records_from_matchups(totals, matchups)
        for team, streak in weekly_streaks.items():
            result = streak[0]
            counts.setdefault(team, {"W": 0, "L": 0, "T": 0})[result] += 1
            previous, length = current.get(team, ("", 0))
            current[team] = (result, length + 1 if previous == result else 1)
    records = {
        team: f"{count['W']}-{count['L']}-{count['T']}"
        for team, count in counts.items()
    }
    streaks = {
        team: f"{result}{length}"
        for team, (result, length) in current.items()
    }
    return records, streaks


def _sorted_division(teams, by_name, records):
    """Teams sorted by wins (most first), then ties (most first),
    then season total, low first; unposted totals last."""
    def key(team):
        total = _parse_score(by_name.get(team[0], ("-", "-", "-"))[2])
        return (
            -_wins(records.get(team[0], "0-0-0")),
            -_ties(records.get(team[0], "0-0-0")),
            total is None,
            total if total is not None else 0,
        )

    return sorted(teams, key=key)


def _draw_team_row(img, draw, x0, name_top, team, record, streak):
    name, conf, abbr = team
    draw.rounded_rectangle(
        [x0 + 30, name_top - 2, x0 + 39, name_top + 62],
        radius=4,
        fill=CONF_COLORS[conf],
    )
    draw.text(
        (x0 + 58, name_top), name.upper(), font=_font_bold(58),
        fill=(255, 255, 255),
    )
    _paste_logo_dim(img, abbr, x0 + 360, name_top + 32)
    mid_y = name_top + 28
    draw.text(
        (x0 + COL_WL, mid_y),
        record,
        font=_font_bold(56),
        fill=(255, 255, 255),
        anchor="mm",
    )
    draw.text(
        (x0 + COL_STRK, mid_y),
        streak,
        font=_font_bold(56),
        fill=(255, 255, 255),
        anchor="mm",
    )


def _draw_division_card(img, draw, x0, y0, division, teams, by_name,
                        records, streaks):
    draw.rounded_rectangle(
        [x0, y0, x0 + CARD_W, y0 + CARD_H],
        radius=16,
        fill=CARD_FILL,
        outline=CARD_OUTLINE,
        width=1,
    )
    draw.rectangle([x0 + 4, y0, x0 + 10, y0 + CARD_H], fill=GOLD)
    draw.text(
        (x0 + 31, y0 + 28),
        division,
        font=_font_semibold(40),
        fill=GOLD,
    )
    draw.text(
        (x0 + 58, y0 + 92),
        "TEAM",
        font=_font_semibold(26),
        fill=HEADER_GRAY,
    )
    for label, col in (("W-L-T", COL_WL), ("STRK", COL_STRK)):
        draw.text(
            (x0 + col, y0 + 92),
            label,
            font=_font_semibold(26),
            fill=HEADER_GRAY,
            anchor="ma",
        )
    draw.line(
        [(x0 + 24, y0 + 128), (x0 + CARD_W - 24, y0 + 128)],
        fill=DIVIDER,
        width=2,
    )
    ordered = _sorted_division(teams, by_name, records)
    for index, team in enumerate(ordered):
        if index:
            divider_y = y0 + ROW_TOPS[index] - 25
            draw.line(
                [(x0 + 24, divider_y), (x0 + CARD_W - 24, divider_y)],
                fill=DIVIDER,
                width=2,
            )
        _draw_team_row(
            img,
            draw,
            x0,
            y0 + ROW_TOPS[index],
            team,
            records.get(team[0], "0-0-0"),
            streaks.get(team[0], "—"),
        )


def render_standings(rows, records=None, streaks=None, subline=None) -> bytes:
    """Render the season standings graphic as PNG bytes.

    rows are team rows: (rank, name, R1, R2, total); for a multi-week
    board, total is the season total used behind the scenes to order
    tied records. records maps team name -> "W-L-T" and streaks maps
    team name -> "W1"/"L2"/"T1"/"—"; both default to 0-0 / blank.
    subline overrides the Week 1 line for later weeks. The render is
    deterministic — same standings, same bytes.
    """
    by_name = {name: (r1, r2, tot) for _, name, r1, r2, tot in rows}
    records = records or {}
    streaks = streaks or {}
    img = _background()
    draw = ImageDraw.Draw(img)
    _draw_tracked_to_width(
        draw,
        W // 2,
        40,
        HEADER_TEXT,
        _font_semibold(38),
        GOLD,
        target_width=630,
    )
    title_font = _load_font("Anton-Regular.ttf", 110)
    title_width = title_font.getlength(TITLE_TEXT)
    if title_width > 0:
        fitted = max(40, int(110 * 665 / title_width))
        title_font = _load_font("Anton-Regular.ttf", fitted)
    draw.text(
        (W // 2, 78),
        TITLE_TEXT,
        font=title_font,
        fill=(255, 255, 255),
        anchor="ma",
    )
    draw.rectangle([335, 208, 954, 213], fill=GOLD)
    week_final = all(r2 != "-" for _, _, _, r2, _ in rows)
    draw.text(
        (W // 2, 222),
        subline
        or SUBLINE_PREFIX + ("FINAL" if week_final else "IN PROGRESS"),
        font=_font_semibold(24),
        fill=HEADER_GRAY,
        anchor="ma",
    )
    for index, (division, teams) in enumerate(DIVISIONS):
        x0 = CARD_LEFT_X if index % 2 == 0 else CARD_RIGHT_X
        y0 = CARD_Y[index // 2]
        _draw_division_card(
            img, draw, x0, y0, division, teams, by_name, records, streaks
        )
    _draw_segments(
        draw, W // 2, 1548, FOOTER_SEGMENTS, _font_semibold(34)
    )
    out = io.BytesIO()
    img.convert("RGB").save(out, format="PNG")
    return out.getvalue()
