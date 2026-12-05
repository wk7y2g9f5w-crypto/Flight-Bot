"""Tests for the Players Championship Top 20 leaderboard.

The board follows the Tot column of the Squabbit tournament page:
lowest total first, unposted last in Squabbit order, top 20 only,
DNF rows skipped, T-notation on ties, "-" for unposted ranks. The
graphic is the FedEx Top 20 format with the tournament photo as
its background.
"""
import asyncio
import hashlib
import io
import os

import pytest
from PIL import Image

from src import db, players_graphic
from src.cogs import players as players_cog

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")


@pytest.fixture()
def fixture_html_players():
    with open(os.path.join(FIXTURES, "squabbit_players.html")) as f:
        return f.read()


@pytest.fixture()
def db_path(tmp_path):
    return str(tmp_path / "test.db")


def run(coro):
    return asyncio.run(coro)


# Rows in leaderboard order: (rank, name, total).
ROWS = [
    ("1", "Alumec", "-13"),
    ("2", "Bdog420", "-11"),
    ("T3", "AZmonsoon", "-9"),
    ("T3", "Baron Von Chippy", "-9"),
    ("5", "Beakerman007", "-7"),
    ("-", "Andrew Storey", None),
]


def test_parse_players_page(fixture_html_players):
    # At fixture time nobody has posted: 50 players, Banana Man is
    # DNF (skipped), so the Top 20 is the first 20 non-DNF rows in
    # Squabbit order, all unposted.
    rows = players_cog.parse_players_table(fixture_html_players)
    assert len(rows) == 20
    assert rows[0] == ("-", "AZmonsoon", None)
    assert rows[1] == ("-", "Alumec", None)
    assert all(rank == "-" and total is None for rank, _, total in rows)
    assert all(name != "Banana Man" for _, name, _ in rows)


def test_parse_sorts_by_total_and_ties_ranks():
    html = (
        "<table>"
        "<tr><th>#</th><th>Name</th><th>R1</th><th>R2</th><th>R3</th>"
        "<th>Tot</th></tr>"
        "<tr><td>-</td><td>Zed</td><td>-</td><td>-</td><td>-</td><td>-</td></tr>"
        "<tr><td>-</td><td>Amy</td><td>-5</td><td>-4</td><td>-2</td><td>-11</td></tr>"
        "<tr><td>-</td><td>Bo</td><td>-3</td><td>-3</td><td>-3</td><td>-9</td></tr>"
        "<tr><td>-</td><td>Cy</td><td>-4</td><td>-3</td><td>-2</td><td>-9</td></tr>"
        "<tr><td>DNF</td><td>Dan</td><td>-6</td><td>-6</td><td>-6</td><td>-18</td></tr>"
        "<tr><td>-</td><td>Ed</td><td>E</td><td>E</td><td>E</td><td>E</td></tr>"
        "</table>"
    )
    rows = players_cog.parse_players_table(html)
    assert rows == [
        ("1", "Amy", "-11"),
        ("2", "Bo", "-9"),
        ("T2", "Cy", "-9"),
        ("4", "Ed", "E"),
        ("-", "Zed", None),
    ]


def test_parse_rejects_a_page_without_a_tot_table():
    with pytest.raises(ValueError, match="no players table"):
        players_cog.parse_players_table("<table><tr><td>hi</td></tr></table>")


def test_players_render_is_photo_backed_and_deterministic():
    png = players_graphic.render_players(ROWS)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    assert Image.open(io.BytesIO(png)).size == (1290, 1570)
    assert png == players_graphic.render_players(ROWS)
    # A posted total changes the render.
    changed = [("1", "Alumec", "-14")] + ROWS[1:]
    assert players_graphic.render_players(changed) != png
    # The photo is visible behind the table: the corners outside
    # the panel are not the flat FedEx green.
    img = Image.open(io.BytesIO(png)).convert("RGB")
    assert img.getpixel((10, 10)) != (16, 68, 44)
    assert img.getpixel((1280, 1560)) != (5, 24, 16)


def test_players_render_falls_back_without_the_photo(monkeypatch):
    monkeypatch.setattr(
        players_graphic, "_PHOTO", players_graphic._ASSETS / "no-such.jpg"
    )
    players_graphic._PHOTO_CACHE.clear()
    png = players_graphic.render_players(ROWS)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    players_graphic._PHOTO_CACHE.clear()


def test_players_render_hash():
    png, render_hash = players_cog.render_graphic(ROWS)
    assert render_hash == hashlib.sha256(png).hexdigest()


# --- refresh loop ---


class FakeMessage:
    def __init__(self, message_id):
        self.id = message_id
        self.edits = []
        self.deleted = False

    async def edit(self, *, content=None, attachments=None):
        self.edits.append({"content": content, "attachments": attachments})

    async def delete(self):
        self.deleted = True


class FakeChannel:
    def __init__(self, channel_id, message=None, missing=False):
        self.id = channel_id
        self._message = message
        self._missing = missing
        self.sent = []

    async def fetch_message(self, message_id):
        if self._missing or self._message is None:
            raise ValueError("message not found")
        return self._message

    async def send(self, *, content=None, file=None):
        sent = FakeMessage(9000 + len(self.sent))
        self.sent.append({"content": content, "file": file, "message": sent})
        return sent


class FakeBot:
    def __init__(self, path, channel):
        self.db_path = path
        self._channel = channel

    def get_channel(self, channel_id):
        return self._channel


def _patch_fetch(monkeypatch, standings):
    async def fake_fetch():
        return standings

    monkeypatch.setattr(players_cog, "fetch_players_standings", fake_fetch)


def test_refresh_edits_when_render_changes(db_path, monkeypatch):
    run(db.init_db(db_path))
    message = FakeMessage(55)
    channel = FakeChannel(44, message=message)
    bot = FakeBot(db_path, channel)
    run(
        db.add_players_post(
            db_path,
            guild_id=1,
            channel_id=44,
            message_id=55,
            render_hash="stale",
        )
    )
    _patch_fetch(monkeypatch, ROWS)
    run(players_cog.refresh_players_posts(bot))
    assert len(message.edits) == 1
    edit = message.edits[0]
    assert edit["content"] == players_cog.POST_CONTENT
    assert len(edit["attachments"]) == 1
    file = edit["attachments"][0]
    assert file.filename == players_cog.GRAPHIC_FILENAME
    # The new hash is stored, so a second tick skips the edit.
    run(players_cog.refresh_players_posts(bot))
    assert len(message.edits) == 1


def test_refresh_skips_edit_when_render_unchanged(db_path, monkeypatch):
    run(db.init_db(db_path))
    _, render_hash = players_cog.render_graphic(ROWS)
    message = FakeMessage(55)
    channel = FakeChannel(44, message=message)
    bot = FakeBot(db_path, channel)
    run(
        db.add_players_post(
            db_path,
            guild_id=1,
            channel_id=44,
            message_id=55,
            render_hash=render_hash,
        )
    )
    _patch_fetch(monkeypatch, ROWS)
    run(players_cog.refresh_players_posts(bot))
    assert message.edits == []


def test_refresh_removes_row_when_message_gone(db_path, monkeypatch):
    run(db.init_db(db_path))
    channel = FakeChannel(44, missing=True)
    bot = FakeBot(db_path, channel)
    run(
        db.add_players_post(
            db_path,
            guild_id=1,
            channel_id=44,
            message_id=55,
            render_hash="stale",
        )
    )
    _patch_fetch(monkeypatch, ROWS)
    run(players_cog.refresh_players_posts(bot))
    assert run(db.list_players_posts(db_path)) == []


def test_players_posts_round_trip(db_path):
    run(db.init_db(db_path))
    run(
        db.add_players_post(
            db_path, guild_id=1, channel_id=44, message_id=55,
            render_hash="abc",
        )
    )
    assert run(db.list_players_posts(db_path)) == [(1, 44, 55, "abc")]
    run(
        db.update_players_render_hash(
            db_path, guild_id=1, channel_id=44, message_id=55,
            render_hash="def",
        )
    )
    assert run(db.list_players_posts(db_path)) == [(1, 44, 55, "def")]
    run(
        db.remove_players_post(
            db_path, guild_id=1, channel_id=44, message_id=55
        )
    )
    assert run(db.list_players_posts(db_path)) == []
