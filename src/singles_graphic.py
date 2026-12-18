"""Render the GGA Teams League Singles (Round 2) board as a PNG.

A separate board that sits underneath the Teams Live Scoreboard:
the week's singles (R2 stroke play) with teammates kept together.
Each team gets a card — team name, its singles subtotal (posted
scores only, the same partial-sum rule the scoreboard uses) and
posted count in the header, then its three players with their R2
score and a THRU column. Squabbit publishes no mid-round hole
progress, so THRU is honest binary: "F" once a player's round has
posted, "—" while he is still to post (Cayden, 2026-12-18).

Same dark-navy house style as the scoreboard and standings
graphics — the three are a matched set. Under-par scores (player
scores and team subtotals) print in red via the shared score_fill
helper, like a TV leaderboard. The render is deterministic — same
groups, same bytes — so callers can skip re-posting when nothing
changed.
"""
import io

from PIL import Image, ImageDraw

from src.leaderboard_graphic import (
    BG_BOTTOM,
    BG_TOP,
    CARD_FILL,
    CARD_OUTLINE,
    CONF_COLORS,
    DIVIDER,
    GOLD,
    HEADER_GRAY,
    STATUS_LIGHT,
    SUB_GRAY,
    W,
    WHITE,
    _draw_segments,
    _draw_tracked_to_width,
    _font_bold,
    _font_semibold,
    _paste_logo,
    _posted_count_colour,
    _title_font,
)
from src.players_graphic import score_fill

TITLE_TEXT = "SINGLES"
FOOTER_SEGMENTS = [
    ("SINGLES ", "white"),
    ("R2 STROKE PLAY", "gold"),
    (" · ", "white"),
    ("LOW SCORE WINS", "white"),
]

CARD_W = 587
CARD_H = 264
CARD_GAP_X = 36
CARD_GAP_Y = 22
CARD_LEFT_X = 40
CARD_RIGHT_X = CARD_LEFT_X + CARD_W + CARD_GAP_X
CARDS_TOP = 249

# Player-row geometry inside a card (offsets from the card origin).
ROWS_TOP = 118
ROW_H = 46
NAME_X = 48
SCORE_X = 428
THRU_X = 518


def thru_text(score) -> str:
    """THRU cell for a player: "F" once his R2 score has posted,
    "—" while he is still to post. Squabbit publishes no mid-round
    hole progress, so F/— is the only honest thru."""
    return "F" if score is not None else "—"


def card_origin(index: int) -> tuple[int, int]:
    """Top-left corner of the card at position index (row-major:
    left to right, then down), matching the scoreboard's grid."""
    x0 = CARD_LEFT_X if index % 2 == 0 else CARD_RIGHT_X
    y0 = CARDS_TOP + (index // 2) * (CARD_H + CARD_GAP_Y)
    return x0, y0


def _height(group_count: int) -> int:
    card_rows = (group_count + 1) // 2
    bottom = (
        CARDS_TOP
        + card_rows * CARD_H
        + max(card_rows - 1, 0) * CARD_GAP_Y
    )
    return bottom + 90


def _background(height: int):
    """The house navy gradient at a custom height (the scoreboard's
    _background is fixed to its own poster size)."""
    img = Image.new("RGB", (W, height))
    draw = ImageDraw.Draw(img)
    for y in range(height):
        t = y / max(height - 1, 1)
        colour = tuple(
            int(a + (b - a) * t) for a, b in zip(BG_TOP, BG_BOTTOM)
        )
        draw.line([(0, y), (W, y)], fill=colour)
    return img.convert("RGBA")


def _draw_player_row(draw, x0, mid_y, player, score):
    draw.text(
        (x0 + NAME_X, mid_y),
        player.upper(),
        font=_font_semibold(38),
        fill=WHITE,
        anchor="lm",
    )
    if score is not None:
        draw.text(
            (x0 + SCORE_X, mid_y),
            score,
            font=_font_bold(42),
            fill=score_fill(score, WHITE),
            anchor="mm",
        )
    else:
        draw.text(
            (x0 + SCORE_X, mid_y),
            "--",
            font=_font_bold(42),
            fill=SUB_GRAY,
            anchor="mm",
        )
    draw.text(
        (x0 + THRU_X, mid_y),
        thru_text(score),
        font=_font_semibold(36),
        fill=GOLD if score is not None else SUB_GRAY,
        anchor="mm",
    )


def _draw_team_card(img, draw, x0, y0, rank, group):
    name, conf, abbr, players, subtotal, posted, penalty = group
    draw.rounded_rectangle(
        [x0, y0, x0 + CARD_W, y0 + CARD_H],
        radius=16,
        fill=CARD_FILL,
        outline=CARD_OUTLINE,
        width=1,
    )
    draw.rectangle([x0 + 4, y0, x0 + 10, y0 + CARD_H], fill=GOLD)
    _paste_logo(img, abbr, x0 + 372, y0 + 38, box=(110, 64))
    # Rank, conference bar and team name on the header line.
    draw.text(
        (x0 + 58, y0 + 38),
        str(rank),
        font=_font_bold(36),
        fill=GOLD,
        anchor="rm",
    )
    draw.rounded_rectangle(
        [x0 + 68, y0 + 16, x0 + 76, y0 + 60],
        radius=4,
        fill=CONF_COLORS[conf],
    )
    draw.text(
        (x0 + 90, y0 + 38),
        name.upper(),
        font=_font_bold(44),
        fill=WHITE,
        anchor="lm",
    )
    # Singles subtotal (posted scores only) and posted count on the
    # right — the subtotal is a score cell, so under par is red;
    # the count follows the scoreboard's colour rule.
    if subtotal is not None:
        draw.text(
            (x0 + CARD_W - 28, y0 + 30),
            subtotal,
            font=_font_bold(48),
            fill=score_fill(subtotal, WHITE),
            anchor="rm",
        )
    else:
        draw.text(
            (x0 + CARD_W - 28, y0 + 30),
            "--",
            font=_font_bold(48),
            fill=SUB_GRAY,
            anchor="rm",
        )
    if posted is not None:
        draw.text(
            (x0 + CARD_W - 28, y0 + 64),
            f"{posted[0]}/{posted[1]} POSTED",
            font=_font_semibold(22),
            fill=_posted_count_colour(posted, penalty),
            anchor="rm",
        )
    draw.line(
        [(x0 + 24, y0 + 82), (x0 + CARD_W - 24, y0 + 82)],
        fill=DIVIDER,
        width=2,
    )
    for label, cx in (("R2", SCORE_X), ("THRU", THRU_X)):
        draw.text(
            (x0 + cx, y0 + 92),
            label,
            font=_font_semibold(22),
            fill=HEADER_GRAY,
            anchor="ma",
        )
    draw.text(
        (x0 + NAME_X, y0 + 92),
        "PLAYER",
        font=_font_semibold(22),
        fill=HEADER_GRAY,
        anchor="la",
    )
    for index, (player, score) in enumerate(players):
        row_top = y0 + ROWS_TOP + index * ROW_H
        if index:
            draw.line(
                [(x0 + 24, row_top), (x0 + CARD_W - 24, row_top)],
                fill=DIVIDER,
                width=1,
            )
        _draw_player_row(draw, x0, row_top + ROW_H // 2, player, score)


def render_singles(groups, header_text, subline) -> bytes:
    """Render the Singles (Round 2) board as PNG bytes.

    groups are (team, conference, logo abbreviation, players,
    subtotal, posted, penalty) in board order — teams ranked by
    their singles subtotal, players by score with unposted last —
    where players are (name, R2 score text or None). posted is
    (entered, roster size) or None when the roster is unknown, and
    penalty the missing-player strokes folded into the subtotal
    (0 when none). header_text is the week's tracked gold header
    ("GGA TEAMS LEAGUE · WEEK 3") and subline the course line
    ("TE ARAI NORTH · ROUND 2 STROKE PLAY"). The render is
    deterministic — same groups, same bytes.
    """
    height = _height(len(groups))
    img = _background(height)
    draw = ImageDraw.Draw(img)
    _draw_tracked_to_width(
        draw,
        W // 2,
        40,
        header_text,
        _font_semibold(38),
        GOLD,
        target_width=630,
    )
    title_font = _title_font(TITLE_TEXT)
    title_top = title_font.getbbox(TITLE_TEXT)[1]
    draw.text(
        (W // 2, 86 - title_top),
        TITLE_TEXT,
        font=title_font,
        fill=WHITE,
        anchor="ma",
    )
    draw.rectangle([335, 198, 954, 203], fill=GOLD)
    draw.text(
        (W // 2, 222),
        subline,
        font=_font_semibold(24),
        fill=HEADER_GRAY,
        anchor="ma",
    )
    for index, group in enumerate(groups):
        x0, y0 = card_origin(index)
        _draw_team_card(img, draw, x0, y0, index + 1, group)
    _draw_segments(
        draw, W // 2, height - 52, FOOTER_SEGMENTS, _font_semibold(34)
    )
    out = io.BytesIO()
    img.convert("RGB").save(out, format="PNG")
    return out.getvalue()
