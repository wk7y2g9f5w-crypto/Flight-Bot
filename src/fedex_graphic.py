"""Render the FedEx Cup points leaderboard as a PNG graphic.

Golf theme (deep green, gold accents): a ranked table of the top 20
players by FedEx Cup points for GGAA Season 2, rendered from the
Squabbit league page. The graphic is rebuilt from the numbers every
time, and the render is deterministic — same standings, same bytes —
so callers can skip re-posting when nothing changed.
"""
import io
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

HEADER_TEXT = "GGAA SEASON 2"
TITLE_TEXT = "FEDEX CUP"
SUBTITLE_TEXT = "TOP 20 · POINTS LEADERBOARD"
FOOTER_TEXT = "POINTS UPDATE EVERY 15 MINUTES"

W = 1290
ROW_H = 56
TABLE_TOP = 320
MAX_ROWS = 20
FOOTER_Y = 1518
H = 1570

BG_TOP = (16, 68, 44)
BG_BOTTOM = (5, 24, 16)
PANEL_FILL = (8, 34, 22)
ROW_ALT = (11, 44, 29)
GOLD = (212, 175, 55)
WHITE = (255, 255, 255)
MUTED = (150, 170, 158)
DIVIDER = (30, 70, 48)

RANK_X = 80
NAME_X = 170
POINTS_X = 1210

_ASSETS = Path(__file__).resolve().parent.parent / "assets"
_FONTS = _ASSETS / "fonts"
_DEJAVU = Path("/usr/share/fonts/truetype/dejavu")

_FONT_CACHE: dict = {}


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


def _font_title(size: int):
    return _load_font("Anton-Regular.ttf", size)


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


def _background():
    img = Image.new("RGB", (W, H))
    draw = ImageDraw.Draw(img)
    for y in range(H):
        t = y / max(H - 1, 1)
        colour = tuple(int(a + (b - a) * t) for a, b in zip(BG_TOP, BG_BOTTOM))
        draw.line([(0, y), (W, y)], fill=colour)
    return img.convert("RGBA")


def render_fedex(rows) -> bytes:
    """Render the FedEx Cup Top 20 graphic as PNG bytes.

    rows are (rank, name, points) in Squabbit's order, with None for
    a not-yet-posted points value. Only the first 20 rows are drawn.
    """
    rows = list(rows)[:MAX_ROWS]
    img = _background()
    draw = ImageDraw.Draw(img)
    _draw_tracked_to_width(
        draw,
        W // 2,
        40,
        HEADER_TEXT,
        _font_semibold(38),
        GOLD,
        target_width=560,
    )
    title_font = _font_title(110)
    title_top = title_font.getbbox(TITLE_TEXT)[1]
    draw.text(
        (W // 2, 86 - title_top),
        TITLE_TEXT,
        font=title_font,
        fill=WHITE,
        anchor="ma",
    )
    draw.text(
        (W // 2, 216),
        SUBTITLE_TEXT,
        font=_font_semibold(32),
        fill=MUTED,
        anchor="ma",
    )
    draw.rectangle([335, 262, 954, 267], fill=GOLD)
    # Panel holding the table. Its bottom sits 8px below the last
    # row's band: rows start at TABLE_TOP + 52 and each takes ROW_H.
    draw.rounded_rectangle(
        [40, TABLE_TOP - 24, W - 40, TABLE_TOP + 52 + MAX_ROWS * ROW_H + 8],
        radius=16,
        fill=PANEL_FILL,
    )
    # Column headers.
    header_y = TABLE_TOP + 8
    draw.text(
        (RANK_X, header_y), "RK", font=_font_semibold(28), fill=MUTED,
        anchor="la",
    )
    draw.text(
        (NAME_X, header_y), "PLAYER", font=_font_semibold(28), fill=MUTED,
        anchor="la",
    )
    draw.text(
        (POINTS_X, header_y), "PTS", font=_font_semibold(28), fill=MUTED,
        anchor="ra",
    )
    draw.line(
        [(64, TABLE_TOP + 44), (W - 64, TABLE_TOP + 44)],
        fill=DIVIDER,
        width=2,
    )
    first_row_y = TABLE_TOP + 52
    for index, (rank, name, points) in enumerate(rows):
        y0 = first_row_y + index * ROW_H
        if index % 2 == 1:
            draw.rectangle(
                [40, y0, W - 40, y0 + ROW_H], fill=ROW_ALT
            )
        mid_y = y0 + ROW_H // 2
        draw.text(
            (RANK_X, mid_y),
            rank if rank else str(index + 1),
            font=_font_bold(40),
            fill=GOLD,
            anchor="lm",
        )
        draw.text(
            (NAME_X, mid_y),
            (name or "").upper(),
            font=_font_bold(44),
            fill=WHITE,
            anchor="lm",
        )
        if points is not None and points != "":
            draw.text(
                (POINTS_X, mid_y),
                points,
                font=_font_bold(44),
                fill=GOLD,
                anchor="rm",
            )
        if index < len(rows) - 1:
            draw.line(
                [(64, y0 + ROW_H), (W - 64, y0 + ROW_H)],
                fill=DIVIDER,
                width=1,
            )
    draw.text(
        (W // 2, FOOTER_Y),
        FOOTER_TEXT,
        font=_font_semibold(30),
        fill=MUTED,
        anchor="ma",
    )
    out = io.BytesIO()
    img.convert("RGB").save(out, format="PNG")
    return out.getvalue()
