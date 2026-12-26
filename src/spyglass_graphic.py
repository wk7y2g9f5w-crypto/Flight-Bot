"""Render the Spyglass Open Top 20 leaderboard as a PNG.

Same photo-backed ranked table as the Masters board
(src/masters_graphic.py), with the Spyglass Hill course art and a
column per round (R1 / R2 / R3 / TOT), since the Spyglass Open is
a 3-round ProTour event. Under-par scores print in red, like a TV
leaderboard (players_graphic.score_fill); even and over par keep
their colours. The render is deterministic -- same standings,
same bytes -- so callers can skip re-posting when nothing changed.
"""

import io
from pathlib import Path

from PIL import Image, ImageDraw

from src.players_graphic import (
    DIVIDER,
    GOLD,
    MUTED,
    PANEL_FILL,
    ROW_ALT,
    WHITE,
    _draw_tracked_to_width,
    _font_bold,
    _font_semibold,
    _font_title,
    score_fill,
)

HEADER_TEXT = "GGA PROTOUR · SEASON 2"
TITLE_TEXT = "SPYGLASS OPEN"
SUBTITLE_TEXT = "SPYGLASS HILL · TOP 20"
FOOTER_TEXT = "SCORES UPDATE EVERY 15 MINUTES"

W = 1290
ROW_H = 56
TABLE_TOP = 320
MAX_ROWS = 20
FOOTER_Y = 1518
H = 1570

RANK_X = 72
NAME_X = 168
NAME_MAX_X = 720
ROUND_XS = (800, 920, 1040)  # centres of R1 / R2 / R3
TOTAL_X = 1210

_ASSETS = Path(__file__).resolve().parent.parent / "assets"
_PHOTO = _ASSETS / "spyglass-hill.jpg"
_PHOTO_CACHE: dict = {}


def _background():
    """The Spyglass Hill art, cover-cropped and darkened (Players style).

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
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    odraw = ImageDraw.Draw(overlay)
    for y in range(H):
        t = abs(y / H - 0.5) * 2
        alpha = int(140 + 45 * t)
        odraw.line([(0, y), (W, y)], fill=(0, 0, 0, alpha))
    img = Image.alpha_composite(img, overlay)
    _PHOTO_CACHE["bg"] = img
    return img.copy()


def _fit_name(draw, name, font):
    """Uppercase name, ellipsised so it never runs into R1."""
    text = (name or "").upper()
    if draw.textlength(text, font=font) <= NAME_MAX_X - NAME_X:
        return text
    while text and draw.textlength(text + "…", font=font) > NAME_MAX_X - NAME_X:
        text = text[:-1]
    return text + "…"


def render_spyglass(rows, *, sample=False) -> bytes:
    """Render the Spyglass Open Top 20 graphic as PNG bytes.

    rows are (rank, name, (r1, r2, r3), total) in leaderboard order,
    with None for a not-yet-posted round or total. Only the first 20
    rows are drawn. sample=True stamps SAMPLE across the board --
    used only for previews, never for a live post.
    """
    rows = list(rows)[:MAX_ROWS]
    img = _background()
    draw = ImageDraw.Draw(img)
    _draw_tracked_to_width(
        draw, W // 2, 40, HEADER_TEXT, _font_semibold(38), GOLD,
        target_width=560,
    )
    title_font = _font_title(110)
    title_top = title_font.getbbox(TITLE_TEXT)[1]
    draw.text(
        (W // 2, 86 - title_top), TITLE_TEXT, font=title_font,
        fill=WHITE, anchor="ma",
    )
    draw.text(
        (W // 2, 216), SUBTITLE_TEXT, font=_font_semibold(32),
        fill=MUTED, anchor="ma",
    )
    draw.rectangle([335, 262, 954, 267], fill=GOLD)
    draw.rounded_rectangle(
        [40, TABLE_TOP - 24, W - 40, TABLE_TOP + 52 + MAX_ROWS * ROW_H + 8],
        radius=16, fill=PANEL_FILL,
    )
    header_y = TABLE_TOP + 8
    draw.text((RANK_X, header_y), "RK", font=_font_semibold(28),
              fill=MUTED, anchor="la")
    draw.text((NAME_X, header_y), "PLAYER", font=_font_semibold(28),
              fill=MUTED, anchor="la")
    for x, label in zip(ROUND_XS, ("R1", "R2", "R3")):
        draw.text((x, header_y), label, font=_font_semibold(28),
                  fill=MUTED, anchor="ma")
    draw.text((TOTAL_X, header_y), "TOT", font=_font_semibold(28),
              fill=MUTED, anchor="ra")
    draw.line([(64, TABLE_TOP + 44), (W - 64, TABLE_TOP + 44)],
              fill=DIVIDER, width=2)
    first_row_y = TABLE_TOP + 52
    name_font = _font_bold(42)
    for index, (rank, name, rounds, total) in enumerate(rows):
        y0 = first_row_y + index * ROW_H
        if index % 2 == 1:
            draw.rectangle([40, y0, W - 40, y0 + ROW_H], fill=ROW_ALT)
        mid_y = y0 + ROW_H // 2
        draw.text((RANK_X, mid_y), rank if rank else str(index + 1),
                  font=_font_bold(40), fill=GOLD, anchor="lm")
        draw.text((NAME_X, mid_y), _fit_name(draw, name, name_font),
                  font=name_font, fill=WHITE, anchor="lm")
        for x, value in zip(ROUND_XS, list(rounds) + [None] * 3):
            posted = value is not None and value != ""
            draw.text((x, mid_y), value if posted else "--",
                      font=_font_bold(40),
                      fill=score_fill(value, WHITE) if posted else MUTED,
                      anchor="mm")
        posted = total is not None and total != ""
        draw.text((TOTAL_X, mid_y), total if posted else "--",
                  font=_font_bold(44),
                  fill=score_fill(total, GOLD) if posted else MUTED,
                  anchor="rm")
        if index < len(rows) - 1:
            draw.line([(64, y0 + ROW_H), (W - 64, y0 + ROW_H)],
                      fill=DIVIDER, width=1)
    draw.text((W // 2, FOOTER_Y), FOOTER_TEXT, font=_font_semibold(30),
              fill=MUTED, anchor="ma")
    if sample:
        stamp = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        sdraw = ImageDraw.Draw(stamp)
        sdraw.text((W // 2, H // 2), "SAMPLE", font=_font_title(220),
                   fill=(255, 255, 255, 90), anchor="mm")
        img = Image.alpha_composite(img, stamp.rotate(18, center=(W // 2, H // 2)))
    out = io.BytesIO()
    img.convert("RGB").save(out, format="PNG")
    return out.getvalue()
