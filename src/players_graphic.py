"""Render the Players Championship Top 20 leaderboard as a PNG graphic.

Same ranked-table format as the FedEx Cup board (rank, player,
total), but the background is the tournament photo — the TPC
Sawgrass shot from the Squabbit page — darkened so the white text
reads. The graphic is rebuilt from the numbers every time, and the
render is deterministic — same standings, same bytes — so callers
can skip re-posting when nothing changed. Under-par totals print
in red, like a TV leaderboard (see score_fill).
"""
import io
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

HEADER_TEXT = "GGAA SEASON 2"
TITLE_TEXT = "THE PLAYERS"
SUBTITLE_TEXT = "SAWGRASS · TOP 20"
FOOTER_TEXT = "SCORES UPDATE EVERY 15 MINUTES"

W = 1290
ROW_H = 56
TABLE_TOP = 320
MAX_ROWS = 20
FOOTER_Y = 1518
H = 1570

GOLD = (212, 175, 55)
WHITE = (255, 255, 255)
MUTED = (168, 178, 188)
# TV-leaderboard red for under-par scores (see score_fill).
UNDER_PAR = (230, 57, 53)
DIVIDER = (120, 130, 140)
# Semi-transparent darks, so the photo shows through the table.
PANEL_FILL = (6, 18, 14, 205)
ROW_ALT = (12, 34, 26, 150)

RANK_X = 80
NAME_X = 170
TOTAL_X = 1210

_ASSETS = Path(__file__).resolve().parent.parent / "assets"
_FONTS = _ASSETS / "fonts"
_PHOTO = _ASSETS / "sawgrass-players.jpg"
_DEJAVU = Path("/usr/share/fonts/truetype/dejavu")

_FONT_CACHE: dict = {}
_PHOTO_CACHE: dict = {}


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


def score_fill(value, default):
    """Fill for a score cell: red when under par, else ``default``.

    Real golf leaderboards print under-par numbers in red. ``value``
    is the score text straight from Squabbit ("-5", "E", "+2", "3");
    even par, over par, unposted ("-", None) and anything
    unparseable keep the caller's default colour.
    """
    if value is None:
        return default
    text = str(value).strip()
    if text in ("", "-", "--", "E"):
        return default
    try:
        number = int(text)
    except ValueError:
        return default
    return UNDER_PAR if number < 0 else default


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
    """The tournament photo, cover-cropped and darkened.

    Falls back to a dark gradient when the photo file is missing,
    so a missing asset never kills a refresh.
    """
    if "bg" in _PHOTO_CACHE:
        return _PHOTO_CACHE["bg"].copy()
    try:
        photo = Image.open(_PHOTO).convert("RGB")
        scale = max(W / photo.width, H / photo.height)
        resized = photo.resize(
            (int(photo.width * scale) + 1, int(photo.height * scale) + 1),
            Image.LANCZOS,
        )
        left = (resized.width - W) // 2
        top = (resized.height - H) // 2
        img = resized.crop((left, top, left + W, top + H)).convert("RGBA")
    except OSError:
        img = Image.new("RGBA", (W, H))
        draw = ImageDraw.Draw(img)
        for y in range(H):
            t = y / max(H - 1, 1)
            colour = tuple(
                int(a + (b - a) * t)
                for a, b in zip((16, 68, 44), (5, 24, 16))
            )
            draw.line([(0, y), (W, y)], fill=colour + (255,))
        _PHOTO_CACHE["bg"] = img
        return img.copy()
    # Darken so the white text reads: heavier at the top (header)
    # and bottom (footer), lighter over the table in the middle.
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    odraw = ImageDraw.Draw(overlay)
    for y in range(H):
        t = abs(y / H - 0.5) * 2  # 0 at the centre, 1 at the edges
        alpha = int(140 + 45 * t)
        odraw.line([(0, y), (W, y)], fill=(0, 0, 0, alpha))
    img = Image.alpha_composite(img, overlay)
    _PHOTO_CACHE["bg"] = img
    return img.copy()


def render_players(rows) -> bytes:
    """Render the Players Championship Top 20 graphic as PNG bytes.

    rows are (rank, name, total) in leaderboard order, with None for
    a not-yet-posted total. Only the first 20 rows are drawn.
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
        (TOTAL_X, header_y), "TOT", font=_font_semibold(28), fill=MUTED,
        anchor="ra",
    )
    draw.line(
        [(64, TABLE_TOP + 44), (W - 64, TABLE_TOP + 44)],
        fill=DIVIDER,
        width=2,
    )
    first_row_y = TABLE_TOP + 52
    for index, (rank, name, total) in enumerate(rows):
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
        if total is not None and total != "":
            draw.text(
                (TOTAL_X, mid_y),
                total,
                font=_font_bold(44),
                fill=score_fill(total, GOLD),
                anchor="rm",
            )
        else:
            draw.text(
                (TOTAL_X, mid_y),
                "--",
                font=_font_bold(44),
                fill=MUTED,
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
