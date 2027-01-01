"""Render the GGA Teams League leaderboard as a PNG graphic.

Reproduces Cayden's Week 1 graphic (dark navy, gold header, six
matchup cards) from live Squabbit data. The graphic is rebuilt from
the numbers every time — scores overlap the team logos, so painting
over old numbers would leave visible patches and holes in the logos.

Layout and colors were measured off the original Week 1 graphic
(1290x1613): card bands, gold rule, header sizes and the team-row
geometry. A sample render lives outside the repo for eyeballing.
"""
import io
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

# Week 1 — Ozarks National. Later weeks pass their own matchups and
# title to render_leaderboard; the renderer itself stays the same.
LEADERBOARD_TITLE = "OZARKS NATIONAL"
HEADER_TEXT = "GGA TEAMS LEAGUE · WEEK 1"
FOOTER_SEGMENTS = [
    ("1ST HALF ", "white"),
    ("R1 SCRAMBLE", "gold"),
    (" · ", "white"),
    ("2ND HALF ", "white"),
    ("R2 STROKE PLAY", "gold"),
    (" · ", "white"),
    ("LOW SCORE WINS", "white"),
]

# Week 2 — Cliffs. Pairings from Cayden's Week 2 mockup (2026-12-05);
# course named by Cayden the same day.
MATCHUPS_WEEK2 = [
    (("Bears", "GNC NORTH", "CHI"), ("Raiders", "GAC EAST", "LV")),
    (("Vikings", "GNC NORTH", "MIN"), ("Browns", "GAC NORTH", "CLE")),
    (("Packers", "GNC NORTH", "GB"), ("49ers", "GNC WEST", "SF")),
    (("Rams", "GNC WEST", "LAR"), ("Colts", "GAC NORTH", "IND")),
    (("Cowboys", "GNC WEST", "DAL"), ("Dolphins", "GAC EAST", "MIA")),
    (("Bills", "GAC EAST", "BUF"), ("Ravens", "GAC NORTH", "BAL")),
]
HEADER_TEXT_WEEK2 = "GGA TEAMS LEAGUE · WEEK 2"
LEADERBOARD_TITLE_WEEK2 = "CLIFFS"

# Week 3 — Te Arai North. Pairings from Cayden's complete 12-week
# schedule (2026-12-11). That schedule still says Steelers, but
# Cayden confirmed the team changed to the Ravens; Week 3 is
# Packers vs Ravens, matching Squabbit.
MATCHUPS_WEEK3 = [
    (("Bears", "GNC NORTH", "CHI"), ("Rams", "GNC WEST", "LAR")),
    (("Vikings", "GNC NORTH", "MIN"), ("Raiders", "GAC EAST", "LV")),
    (("Packers", "GNC NORTH", "GB"), ("Ravens", "GAC NORTH", "BAL")),
    (("49ers", "GNC WEST", "SF"), ("Browns", "GAC NORTH", "CLE")),
    (("Cowboys", "GNC WEST", "DAL"), ("Bills", "GAC EAST", "BUF")),
    (("Dolphins", "GAC EAST", "MIA"), ("Colts", "GAC NORTH", "IND")),
]
HEADER_TEXT_WEEK3 = "GGA TEAMS LEAGUE · WEEK 3"
LEADERBOARD_TITLE_WEEK3 = "TE ARAI NORTH"

# Week 4 — Tobacco Road. Pairings from Cayden's complete 12-week
# schedule (2026-12-11), with Ravens in place of the Steelers.
MATCHUPS_WEEK4 = [
    (("Bears", "GNC NORTH", "CHI"), ("Ravens", "GAC NORTH", "BAL")),
    (("Vikings", "GNC NORTH", "MIN"), ("Colts", "GAC NORTH", "IND")),
    (("Packers", "GNC NORTH", "GB"), ("Dolphins", "GAC EAST", "MIA")),
    (("49ers", "GNC WEST", "SF"), ("Raiders", "GAC EAST", "LV")),
    (("Rams", "GNC WEST", "LAR"), ("Bills", "GAC EAST", "BUF")),
    (("Cowboys", "GNC WEST", "DAL"), ("Browns", "GAC NORTH", "CLE")),
]
HEADER_TEXT_WEEK4 = "GGA TEAMS LEAGUE · WEEK 4"
LEADERBOARD_TITLE_WEEK4 = "TOBACCO ROAD"

# Week 5 — Alpine. Pairings from Cayden's complete 12-week
# schedule (2026-12-11), with Ravens in place of the Steelers.
MATCHUPS_WEEK5 = [
    (("Bears", "GNC NORTH", "CHI"), ("Colts", "GAC NORTH", "IND")),
    (("Vikings", "GNC NORTH", "MIN"), ("Packers", "GNC NORTH", "GB")),
    (("49ers", "GNC WEST", "SF"), ("Cowboys", "GNC WEST", "DAL")),
    (("Rams", "GNC WEST", "LAR"), ("Dolphins", "GAC EAST", "MIA")),
    (("Bills", "GAC EAST", "BUF"), ("Raiders", "GAC EAST", "LV")),
    (("Ravens", "GAC NORTH", "BAL"), ("Browns", "GAC NORTH", "CLE")),
]
HEADER_TEXT_WEEK5 = "GGA TEAMS LEAGUE · WEEK 5"
LEADERBOARD_TITLE_WEEK5 = "ALPINE"

# Week 6 — Buffalo Ridge. Pairings from Cayden's complete 12-week
# schedule (2026-12-11), with Ravens in place of the Steelers.
MATCHUPS_WEEK6 = [
    (("Bears", "GNC NORTH", "CHI"), ("Packers", "GNC NORTH", "GB")),
    (("Vikings", "GNC NORTH", "MIN"), ("Ravens", "GAC NORTH", "BAL")),
    (("49ers", "GNC WEST", "SF"), ("Bills", "GAC EAST", "BUF")),
    (("Rams", "GNC WEST", "LAR"), ("Cowboys", "GNC WEST", "DAL")),
    (("Dolphins", "GAC EAST", "MIA"), ("Raiders", "GAC EAST", "LV")),
    (("Browns", "GAC NORTH", "CLE"), ("Colts", "GAC NORTH", "IND")),
]
HEADER_TEXT_WEEK6 = "GGA TEAMS LEAGUE · WEEK 6"
LEADERBOARD_TITLE_WEEK6 = "BUFFALO RIDGE"

# (home, away): (team name, conference, ESPN logo abbreviation).
MATCHUPS = [
    (("Bears", "GNC NORTH", "CHI"), ("Browns", "GAC NORTH", "CLE")),
    (("Vikings", "GNC NORTH", "MIN"), ("Cowboys", "GNC WEST", "DAL")),
    (("Packers", "GNC NORTH", "GB"), ("Bills", "GAC EAST", "BUF")),
    (("49ers", "GNC WEST", "SF"), ("Dolphins", "GAC EAST", "MIA")),
    (("Rams", "GNC WEST", "LAR"), ("Ravens", "GAC NORTH", "BAL")),
    (("Raiders", "GAC EAST", "LV"), ("Colts", "GAC NORTH", "IND")),
]

W, H = 1290, 1613
MARGIN = 40
CARD_W = 587
CARD_H = 375
CARD_GAP = 36
CARD_LEFT_X = 40
CARD_RIGHT_X = CARD_LEFT_X + CARD_W + CARD_GAP
CARD_Y = [249, 660, 1070]

BG_TOP = (30, 55, 95)
BG_BOTTOM = (13, 19, 31)
CARD_FILL = (11, 20, 39)
CARD_OUTLINE = (45, 60, 90)
GOLD = (240, 180, 0)
# Missing-player mark: a penalized team's posted count renders red.
RED = (241, 67, 68)
WHITE = (255, 255, 255)
HEADER_GRAY = (168, 178, 188)
SUB_GRAY = (115, 130, 155)
CONF_GRAY = (140, 155, 180)
STATUS_LIGHT = (162, 178, 204)
DIVIDER = (66, 72, 90)

# Side-bar colour follows the conference, as in the original.
CONF_COLORS = {
    "GNC NORTH": (59, 130, 246),
    "GAC NORTH": (164, 86, 247),
    "GNC WEST": (35, 197, 94),
    "GAC EAST": (241, 67, 68),
}

LOGO_OPACITY = 0.45
LOGO_BOX = (230, 150)

_ASSETS = Path(__file__).resolve().parent.parent / "assets"
_FONTS = _ASSETS / "fonts"
_LOGOS = _ASSETS / "logos"
_DEJAVU = Path("/usr/share/fonts/truetype/dejavu")

_FONT_CACHE: dict = {}
_LOGO_CACHE: dict = {}


def _load_font(filename: str, size: int):
    """Bundled font, else DejaVu, else Pillow's built-in bitmap font."""
    key = (filename, size)
    if key in _FONT_CACHE:
        return _FONT_CACHE[key]
    candidates = [_FONTS / filename]
    if "Bold" in filename or "SemiBold" in filename or "Anton" in filename:
        candidates.append(_DEJAVU / "DejaVuSans-Bold.ttf")
    else:
        candidates.append(_DEJAVU / "DejaVuSans.ttf")
    font = None
    for path in candidates:
        try:
            font = ImageFont.truetype(str(path), size)
            break
        except (OSError, ValueError):
            continue
    if font is None:
        font = ImageFont.load_default()
    _FONT_CACHE[key] = font
    return font


def _font_bold(size: int):
    return _load_font("BarlowCondensed-Bold.ttf", size)


def _font_semibold(size: int):
    return _load_font("BarlowCondensed-SemiBold.ttf", size)


def _font_medium(size: int):
    return _load_font("BarlowCondensed-Medium.ttf", size)


def _load_logo(abbr: str):
    """ESPN logo for a team, or None when it cannot be loaded."""
    if abbr in _LOGO_CACHE:
        return _LOGO_CACHE[abbr]
    logo = None
    try:
        logo = Image.open(_LOGOS / f"{abbr}.png").convert("RGBA")
    except (OSError, ValueError):
        logo = None
    _LOGO_CACHE[abbr] = logo
    return logo


def _parse_score(value: str):
    """A Squabbit score as a number, or None when not posted."""
    if value == "-":
        return None
    if value == "E":
        return 0
    try:
        return int(value)
    except ValueError:
        return None


def _is_leading(total: str, opponent_total: str) -> bool:
    """True when this team is strictly ahead on total (low wins)."""
    mine = _parse_score(total)
    theirs = _parse_score(opponent_total)
    return mine is not None and theirs is not None and mine < theirs


def _is_final(scores) -> bool:
    """True when the team's R2 is final.

    Every rostered player posted — a penalty counts as the penalized
    player's entered score — or a missing-player penalty closed the
    round. A partial R2 sum with no penalty is not final.
    """
    posted = scores[3]
    penalty = scores[4]
    if penalty:
        return True
    return posted is not None and posted[0] == posted[1]


def _posted_count_colour(posted, penalty=0):
    """Colour for the posted count under the R2 score.

    Red when a missing-player penalty closed the round at a short
    count; gold 3/3 once fully posted — a penalty counts as the third
    entered score, so a penalized 3/3 reads gold like any other final
    team; dim 0/3 when nobody has posted yet.
    """
    if penalty and posted[0] < posted[1]:
        return RED
    if posted[0] == posted[1]:
        return GOLD
    if posted[0] > 0:
        return STATUS_LIGHT
    return SUB_GRAY


def _matchup_status(home, away) -> tuple[str, tuple]:
    """(label, colour): FINAL / 2ND HALF / HALFTIME / 1ST HALF.

    FINAL needs both teams fully posted — a partial R2 sum is not
    final, even though it renders as a number. A penalized team
    counts as final: its penalty closed the round.
    """
    home_r1, home_r2, _, _, _ = home
    away_r1, away_r2, _, _, _ = away
    if (
        home_r1 != "-"
        and away_r1 != "-"
        and _is_final(home)
        and _is_final(away)
    ):
        return "FINAL", GOLD
    if home_r2 != "-" or away_r2 != "-":
        return "2ND HALF", STATUS_LIGHT
    if home_r1 != "-" and away_r1 != "-":
        return "HALFTIME", GOLD
    return "1ST HALF", STATUS_LIGHT


def _title_font(title=LEADERBOARD_TITLE):
    """Title font fitted so the title ink spans 665px wide.

    Oswald at weight 600 matches the original title's proportions
    (664 wide, ~79 tall); Anton is the fallback when Oswald cannot
    be loaded.
    """
    cache_key = ("title", title)
    if cache_key in _FONT_CACHE:
        return _FONT_CACHE[cache_key]
    font = None
    for filename, wght in (("Oswald-Variable.ttf", 600), ("Anton-Regular.ttf", None)):
        try:
            size = 100
            for _ in range(3):
                candidate = ImageFont.truetype(str(_FONTS / filename), size)
                if wght is not None:
                    candidate.set_variation_by_axes([wght])
                bbox = candidate.getbbox(title)
                width = bbox[2] - bbox[0]
                if width <= 0:
                    break
                size = max(40, int(size * 665 / width))
            # A short title would scale huge to fill the 665px width —
            # cap the height to the title slot (~85px, the original
            # title's height) so it never overflows into the header
            # or the cards.
            candidate = ImageFont.truetype(str(_FONTS / filename), size)
            if wght is not None:
                candidate.set_variation_by_axes([wght])
            bbox = candidate.getbbox(title)
            height = bbox[3] - bbox[1]
            if height > 85:
                size = max(40, int(size * 85 / height))
            font = ImageFont.truetype(str(_FONTS / filename), size)
            if wght is not None:
                font.set_variation_by_axes([wght])
            break
        except (OSError, ValueError):
            continue
    if font is None:
        font = _load_font("BarlowCondensed-Bold.ttf", 110)
    _FONT_CACHE[cache_key] = font
    return font


def _draw_tracked_to_width(draw, cx, y, text, font, fill, target_width):
    """Letterspaced text centred on cx, stretched to target_width."""
    widths = [font.getlength(ch) for ch in text]
    natural = sum(widths)
    tracking = 0.0
    if len(text) > 1 and natural < target_width:
        tracking = (target_width - natural) / (len(text) - 1)
    x = cx - (natural + tracking * (len(text) - 1)) / 2
    for ch, w in zip(text, widths):
        draw.text((x, y), ch, font=font, fill=fill)
        x += w + tracking


def _draw_segments(draw, cx, y, segments, font):
    """Runs of (text, colour) laid out as one centred line."""
    colours = {"white": WHITE, "gold": GOLD}
    total = sum(font.getlength(text) for text, _ in segments)
    x = cx - total / 2
    for text, colour in segments:
        draw.text((x, y), text, font=font, fill=colours[colour])
        x += font.getlength(text)


def _background():
    img = Image.new("RGB", (W, H))
    draw = ImageDraw.Draw(img)
    for y in range(H):
        t = y / max(H - 1, 1)
        colour = tuple(int(a + (b - a) * t) for a, b in zip(BG_TOP, BG_BOTTOM))
        draw.line([(0, y), (W, y)], fill=colour)
    return img.convert("RGBA")


def _paste_logo(img, abbr, cx, cy, box=LOGO_BOX):
    logo = _load_logo(abbr)
    if logo is None:
        return
    logo = logo.copy()
    logo.thumbnail(box, Image.LANCZOS)
    alpha = logo.getchannel("A").point(lambda v: int(v * LOGO_OPACITY))
    logo.putalpha(alpha)
    img.alpha_composite(
        logo, (int(cx - logo.width / 2), int(cy - logo.height / 2))
    )


def _draw_team_row(img, draw, x0, name_top, team, scores, opponent_total, record="0-0-0"):
    name, conf, abbr = team
    r1, r2, tot, posted, penalty = scores
    # Logo at full size underneath the team name (drawn first, so the
    # name and conference letters overlay it); the scores sit in
    # clear space to the right, no longer overlapping any logo.
    _paste_logo(img, abbr, x0 + 150, name_top + 27)
    draw.rounded_rectangle(
        [x0 + 30, name_top - 2, x0 + 39, name_top + 50],
        radius=4,
        fill=CONF_COLORS[conf],
    )
    draw.text(
        (x0 + 58, name_top),
        name.upper(),
        font=_font_bold(58),
        fill=WHITE,
        anchor="lt",
    )
    # Current W-L-T record (the standings sheet's format) right
    # under the team name, then the conference (Cayden, 2026-12-14).
    # A dark halo keeps both readable over the logo.
    record_font = _font_bold(30)
    draw.text(
        (x0 + 58, name_top + 46),
        record,
        font=record_font,
        fill=STATUS_LIGHT,
        anchor="lt",
        stroke_width=2,
        stroke_fill=CARD_FILL,
    )
    draw.text(
        (x0 + 66 + record_font.getlength(record), name_top + 50),
        f"\u00b7  {conf}",
        font=_font_medium(20),
        fill=CONF_GRAY,
        anchor="lt",
        stroke_width=2,
        stroke_fill=CARD_FILL,
    )
    mid_y = name_top + 20
    # R1/R2 sit over the logo, so they get a dark halo to stay readable.
    # An unposted score renders as a dim "--" (Cayden's Week 2 mockup),
    # not a blank cell.
    for value, cx in ((r1, 318), (r2, 418)):
        draw.text(
            (x0 + cx, mid_y),
            value if value != "-" else "--",
            font=_font_bold(52),
            fill=WHITE if value != "-" else SUB_GRAY,
            anchor="mm",
            stroke_width=2,
            stroke_fill=CARD_FILL,
        )
    # Posted count under the R2 score: "2/3" while players are still
    # to play, gold "3/3" once the team's R2 is final, dim "0/3" when
    # nobody has posted yet, red when a missing-player penalty closed
    # the round at a short count. Nothing when the roster is unknown.
    if posted is not None:
        draw.text(
            (x0 + 418, mid_y + 34),
            f"{posted[0]}/{posted[1]}",
            font=_font_medium(26),
            fill=_posted_count_colour(posted, penalty),
            anchor="mt",
        )
    if tot != "-":
        colour = GOLD if _is_leading(tot, opponent_total) else WHITE
    else:
        colour = SUB_GRAY
    draw.text(
        (x0 + 516, mid_y),
        tot if tot != "-" else "--",
        font=_font_bold(64),
        fill=colour,
        anchor="mm",
    )


def _draw_card(img, draw, x0, y0, home, away, by_name, records=None):
    home_scores = by_name.get(home[0], ("-", "-", "-", None, 0))
    away_scores = by_name.get(away[0], ("-", "-", "-", None, 0))
    draw.rounded_rectangle(
        [x0, y0, x0 + CARD_W, y0 + CARD_H],
        radius=16,
        fill=CARD_FILL,
        outline=CARD_OUTLINE,
        width=1,
    )
    draw.rectangle([x0 + 4, y0, x0 + 10, y0 + CARD_H], fill=GOLD)
    status, status_colour = _matchup_status(home_scores, away_scores)
    draw.text(
        (x0 + 31, y0 + 28),
        status,
        font=_font_semibold(34),
        fill=status_colour,
        anchor="lt",
    )
    draw.text(
        (x0 + 318, y0 + 17),
        "1ST HALF",
        font=_font_semibold(26),
        fill=HEADER_GRAY,
        anchor="mt",
    )
    draw.text(
        (x0 + 418, y0 + 17),
        "2ND HALF",
        font=_font_semibold(26),
        fill=HEADER_GRAY,
        anchor="mt",
    )
    draw.text(
        (x0 + 318, y0 + 45),
        "R1 SCRAMBLE",
        font=_font_medium(18),
        fill=SUB_GRAY,
        anchor="mt",
    )
    draw.text(
        (x0 + 418, y0 + 45),
        "R2 STROKE",
        font=_font_medium(18),
        fill=SUB_GRAY,
        anchor="mt",
    )
    draw.text(
        (x0 + 516, y0 + 45),
        "TOTAL",
        font=_font_semibold(26),
        fill=HEADER_GRAY,
        anchor="mt",
    )
    # Divider sits exactly halfway between the two team rows so the
    # two score boxes are the same height: row centres are
    # name_top+29, i.e. y0+158 and y0+297, midpoint y0+228.
    draw.line(
        [(x0 + 24, y0 + 228), (x0 + CARD_W - 24, y0 + 228)],
        fill=DIVIDER,
        width=2,
    )
    records = records or {}
    _draw_team_row(
        img, draw, x0, y0 + 129, home, home_scores, away_scores[2],
        records.get(home[0], "0-0-0"),
    )
    _draw_team_row(
        img, draw, x0, y0 + 268, away, away_scores, home_scores[2],
        records.get(away[0], "0-0-0"),
    )


def render_leaderboard(
    rows,
    matchups=None,
    header_text=None,
    title=None,
    footer_segments=None,
    records=None,
) -> bytes:
    """Render the leaderboard graphic as PNG bytes.

    rows are Squabbit team rows: (team, R1, R2, total, posted,
    penalty), where posted is (players posted, roster size) for R2,
    or None when the team has no drafted roster, and penalty is the
    missing-player strokes added to R2 (0 when none). The render is
    deterministic — same standings, same bytes — so callers can skip
    re-posting when nothing changed. matchups, header_text, title
    and footer_segments default to the Week 1 board; pass the Week 2
    constants for a later week's board. records maps team name to
    its current "W-L-T" record from the season standings logic,
    drawn right under the team name; a team with no record yet
    reads 0-0-0, exactly as on the standings sheet.
    """
    matchups = MATCHUPS if matchups is None else matchups
    header_text = HEADER_TEXT if header_text is None else header_text
    title = LEADERBOARD_TITLE if title is None else title
    footer_segments = (
        FOOTER_SEGMENTS if footer_segments is None else footer_segments
    )
    # Normalize blanks to "-" (the module's internal "not posted" mark);
    # the parser hands us None for the same thing.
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
    img = _background()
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
    title_font = _title_font(title)
    title_top = title_font.getbbox(title)[1]
    draw.text(
        (W // 2, 86 - title_top),
        title,
        font=title_font,
        fill=WHITE,
        anchor="ma",
    )
    draw.rectangle([335, 198, 954, 203], fill=GOLD)
    for index, (home, away) in enumerate(matchups):
        x0 = CARD_LEFT_X if index % 2 == 0 else CARD_RIGHT_X
        y0 = CARD_Y[index // 2]
        _draw_card(img, draw, x0, y0, home, away, by_name, records)
    _draw_segments(
        draw, W // 2, 1548, footer_segments, _font_semibold(34)
    )
    out = io.BytesIO()
    img.convert("RGB").save(out, format="PNG")
    return out.getvalue()
