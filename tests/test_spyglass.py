"""Tests for the Spyglass Open Top 20 leaderboard."""
import asyncio
import hashlib
import io

import pytest
from PIL import Image

from src import db, spyglass_graphic
from src.cogs import spyglass as spyglass_cog

ROWS = [
    ("1", "Alumec", ("-5", "-4", "-2"), "-11"),
    ("T2", "Baron Von Chippy", ("-3", "-3", "-3"), "-9"),
    ("T2", "G00dkn1ght", ("-4", "-3", "-2"), "-9"),
    ("4", "Andrew Storey", ("-6", None, None), "-6"),
    ("-", "Bushido", (None, None, None), None),
]

HTML = (
    "<table>"
    "<tr><th>#</th><th>Name</th><th>R1</th><th>R2</th><th>R3</th>"
    "<th>Tot</th></tr>"
    "<tr><td>-</td><td>Zed</td><td>-</td><td>-</td><td>-</td><td>-</td></tr>"
    "<tr><td>-</td><td>Amy</td><td>-5</td><td>-4</td><td>-2</td><td>-11</td></tr>"
    "<tr><td>-</td><td>Bo</td><td>-3</td><td>-3</td><td>-3</td><td>-9</td></tr>"
    "<tr><td>-</td><td>Cy</td><td>-4</td><td>-3</td><td>-2</td><td>-9</td></tr>"
    "<tr><td>DNF</td><td>Dan</td><td>-6</td><td>-6</td><td>-6</td><td>-18</td></tr>"
    "<tr><td>-</td><td>Ed</td><td>E</td><td>-</td><td>-</td><td>E</td></tr>"
    "</table>"
)


def test_parse_rounds_sort_ties_dnf_unposted():
    assert spyglass_cog.parse_spyglass_table(HTML) == [
        ("1", "Amy", ("-5", "-4", "-2"), "-11"),
        ("T2", "Bo", ("-3", "-3", "-3"), "-9"),
        ("T2", "Cy", ("-4", "-3", "-2"), "-9"),
        ("4", "Ed", ("E", None, None), "E"),
        ("-", "Zed", (None, None, None), None),
    ]


def test_parse_missing_round_column_and_no_table():
    html = ("<table><tr><th>#</th><th>Name</th><th>R1</th><th>Tot</th></tr>"
            "<tr><td>1</td><td>Amy</td><td>-5</td><td>-5</td></tr></table>")
    assert spyglass_cog.parse_spyglass_table(html) == [
        ("1", "Amy", ("-5", None, None), "-5")]
    with pytest.raises(ValueError, match="no spyglass table"):
        spyglass_cog.parse_spyglass_table("<table><tr><td>hi</td></tr></table>")


def test_top20_cap():
    rows = "".join(
        f"<tr><td>-</td><td>P{i}</td><td>-1</td><td>-</td><td>-</td>"
        f"<td>{i - 25}</td></tr>" for i in range(30))
    html = ("<table><tr><th>#</th><th>Name</th><th>R1</th><th>R2</th>"
            f"<th>R3</th><th>Tot</th></tr>{rows}</table>")
    assert len(spyglass_cog.parse_spyglass_table(html)) == 20


def test_spyglass_url_set_and_no_scores_yet_page():
    # Shape of the real page on 2026-12-26, before any scores:
    # DNF rows at the top, then 43 unposted players. DNFs are
    # skipped, the board is the first 20 unposted players in
    # Squabbit order, every rank "-" and every score None (the
    # graphic draws "--"), and rendering must not crash.
    assert spyglass_cog.SPYGLASS_URL == (
        "https://app.squabbitgolf.com/w/tournament/PpzpV9eSY9G")
    dnf = "".join(
        f"<tr><td>DNF</td><td>D{i}</td><td>-</td><td>-</td><td>-</td>"
        f"<td>-</td></tr>" for i in range(7))
    unposted = "".join(
        f"<tr><td>-</td><td>P{i}</td><td>-</td><td>-</td><td>-</td>"
        f"<td>-</td></tr>" for i in range(43))
    html = ("<table><tr><th>#</th><th>Name</th><th>R1</th><th>R2</th>"
            f"<th>R3</th><th>Tot</th></tr>{dnf}{unposted}</table>")
    standings = spyglass_cog.parse_spyglass_table(html)
    assert standings == [
        ("-", f"P{i}", (None, None, None), None) for i in range(20)]
    png, _ = spyglass_cog.render_graphic(standings)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"


def test_render_deterministic_and_sample_differs():
    png = spyglass_graphic.render_spyglass(ROWS)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    assert Image.open(io.BytesIO(png)).size == (1290, 1570)
    assert png == spyglass_graphic.render_spyglass(ROWS)
    assert spyglass_graphic.render_spyglass(ROWS, sample=True) != png
    changed = [("1", "Alumec", ("-5", "-4", "-3"), "-12")] + ROWS[1:]
    assert spyglass_graphic.render_spyglass(changed) != png
    _, h = spyglass_cog.render_graphic(ROWS)
    assert h == hashlib.sha256(png).hexdigest()


def _red_pixels(img, x0, x1, y0, y1):
    """Count red-dominant pixels (the UNDER_PAR text) in a region.

    Gold (212,175,55), white and the dark panel/photo behind the
    table never satisfy r > 150 with r-g and r-b both > 80, so a
    zero count really means no red was drawn there.
    """
    count = 0
    for y in range(y0, y1):
        for x in range(x0, x1):
            r, g, b = img.getpixel((x, y))
            if r > 150 and r - g > 80 and r - b > 80:
                count += 1
    return count


def test_spyglass_render_under_par_scores_are_red_only():
    rows = [
        ("1", "Mixed", ("-5", "E", "+2"), "-3"),
        ("2", "Level", ("E", "0", "+1"), "+1"),
        ("-", "Blank", (None, None, None), None),
    ]
    img = Image.open(
        io.BytesIO(spyglass_graphic.render_spyglass(rows))
    ).convert("RGB")
    first_row_y = spyglass_graphic.TABLE_TOP + 52
    r1_x, r2_x, r3_x = spyglass_graphic.ROUND_XS

    def reds(index, x0, x1):
        y0 = first_row_y + index * spyglass_graphic.ROW_H
        return _red_pixels(img, x0, x1, y0, y0 + spyglass_graphic.ROW_H)

    assert reds(0, r1_x - 60, r1_x + 60) > 20  # -5 round in red
    assert reds(0, r2_x - 60, r2_x + 60) == 0  # E round stays white
    assert reds(0, r3_x - 60, r3_x + 60) == 0  # +2 round stays white
    assert reds(0, 1100, 1250) > 20  # -3 total in red
    assert reds(1, r1_x - 60, 1250) == 0  # nothing under par on row 2
    assert reds(2, r1_x - 60, 1250) == 0  # unposted row stays muted


def test_no_link_yet_is_a_noop(tmp_path, monkeypatch):
    monkeypatch.setattr(spyglass_cog, "SPYGLASS_URL", "")
    path = str(tmp_path / "t.db")
    asyncio.run(db.init_db(path))

    class Bot:
        db_path = path
    asyncio.run(spyglass_cog.refresh_spyglass_posts(Bot()))  # no raise
    with pytest.raises(ValueError, match="not set"):
        asyncio.run(spyglass_cog.fetch_spyglass_standings())


def test_db_posts_roundtrip(tmp_path):
    path = str(tmp_path / "t.db")

    async def go():
        await db.init_db(path)
        await db.add_spyglass_post(path, guild_id=1, channel_id=2,
                                  message_id=3, render_hash="a")
        await db.update_spyglass_render_hash(
            path, guild_id=1, channel_id=2, message_id=3, render_hash="b")
        assert await db.list_spyglass_posts(path) == [(1, 2, 3, "b")]
        await db.remove_spyglass_post(path, guild_id=1, channel_id=2,
                                     message_id=3)
        assert await db.list_spyglass_posts(path) == []
    asyncio.run(go())


def test_command_descriptions_within_discord_cap():
    for cmd in (spyglass_cog.SpyglassCog.post_spyglass_leaderboard,
                spyglass_cog.SpyglassCog.reset_spyglass_leaderboard):
        assert len(cmd.description) <= 100, cmd.name


def test_parse_live_fixture_no_scores_yet():
    # The real Spyglass page as captured on 2026-12-26, just after
    # the event opened: 51 players, nobody posted. The board is the
    # first 20 in Squabbit order, every rank "-" and every score
    # None, and rendering must not crash.
    import os
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "fixtures", "squabbit_spyglass.html")) as f:
        html = f.read()
    standings = spyglass_cog.parse_spyglass_table(html)
    assert len(standings) == 20
    assert standings[0] == ("-", "AZmonsoon", (None, None, None), None)
    assert all(
        rank == "-" and rounds == (None, None, None) and total is None
        for rank, _name, rounds, total in standings
    )
    png, _ = spyglass_cog.render_graphic(standings)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
