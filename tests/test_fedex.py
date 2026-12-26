"""/post-fedex-leaderboard — live FedEx Cup Top 20 graphic, refreshed
every 15 minutes."""
import asyncio
import io
import os
import tempfile

import pytest

from src import db, fedex_graphic
from src.cogs import fedex as fedex_cog


def run(coro):
    return asyncio.run(coro)


@pytest.fixture()
def db_path():
    with tempfile.TemporaryDirectory() as tmp:
        yield os.path.join(tmp, "test.db")


@pytest.fixture()
def fixture_html():
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "fixtures", "squabbit_fedex.html")) as f:
        return f.read()


@pytest.fixture()
def league_html():
    # The real ProTour Season 2 league page (captured 2026-12-26):
    # a # / Name / Tot season points table — Tot holds the points,
    # decimals included, ranks may be tied ("T3").
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "fixtures", "squabbit_fedex_league.html")) as f:
        return f.read()


# Top 20 of the captured league page, in page order.
LEAGUE_ROWS = [
    ("1", "G00dkn1ght", "54.7"),
    ("2", "Risky Dmart", "50.7"),
    ("T3", "Haske", "26"),
    ("T3", "Deetz", "26"),
    ("5", "Fullerbigjay", "24.7"),
    ("6", "TruRob", "24"),
    ("7", "theTank1027", "23"),
    ("8", "Alumec", "19"),
    ("9", "Bushido", "15.3"),
    ("T10", "Tom Hiensch", "14"),
    ("T10", "Ephraim Israel", "14"),
    ("12", "gazpotts1035", "12.3"),
    ("13", "BillyB", "12"),
    ("T14", "Khariah Rivera", "11"),
    ("T14", "BigDawgMike", "11"),
    ("T14", "AZmonsoon", "11"),
    ("T14", "Dislord", "11"),
    ("18", "therick1313", "10"),
    ("19", "GoofyNr1", "9.3"),
    ("T20", "Bullhorns", "9"),
]


# Fixture page rows in Squabbit order: (rank, name, points), with
# None for a not-yet-posted points value. The fixture page holds 22
# rows; the parser keeps only the top 20.
ROWS = [
    ("1", "Alumec", "450"),
    ("2", "Andrew Storey", "420"),
    ("3", "Anthony Dimuzio", "400"),
    ("4", "AZmonsoon", "380"),
    ("5", "Bananaman", "360"),
    ("6", "Baron Von Chippy", "340"),
    ("7", "Bdog420.2022", None),
    ("8", "Beakerman007", "300"),
    ("9", "Big O NC", "280"),
    ("10", "BigE", "260"),
    ("11", "Bill Whitacre", "240"),
    ("12", "BillyB", "220"),
    ("13", "Bushido", "200"),
    ("14", "Capt D", "180"),
    ("15", "Cchapman34", "160"),
    ("16", "Cmdrgrimjack", "140"),
    ("17", "Coach99 Gaming", "120"),
    ("18", "Deetz", "100"),
    ("19", "Desparaux", "80"),
    ("20", "Dislord", "60"),
]


# --- parser ---


def test_parse_fedex_table_finds_points_table(fixture_html):
    # The fixture holds a non-points table first (a Tot table) and
    # then the points table. Only the points table is the FedEx board.
    assert fedex_cog.parse_fedex_table(fixture_html) == ROWS


def test_parse_fedex_table_truncates_to_top_20(fixture_html):
    rows = fedex_cog.parse_fedex_table(fixture_html)
    assert len(rows) == 20
    assert rows[-1][1] == "Dislord"
    assert "Eggsiethered" not in [name for _, name, _ in rows]


def test_parse_fedex_table_rejects_empty_page():
    with pytest.raises(ValueError):
        fedex_cog.parse_fedex_table("<html><body>no tables</body></html>")


def test_parse_fedex_table_rejects_page_without_points_table():
    with pytest.raises(ValueError):
        fedex_cog.parse_fedex_table(
            "<table><tr><th>#</th><th>Name</th><th>Tot</th></tr>"
            "<tr><td>1</td><td>Alumec</td><td>-5</td></tr></table>"
        )


def test_parse_fedex_table_rejects_header_only_table():
    with pytest.raises(ValueError):
        fedex_cog.parse_fedex_table(
            "<table><tr><th>#</th><th>Name</th><th>Pts</th></tr></table>"
        )


def test_fedex_url_is_the_real_league_page():
    assert fedex_cog.FEDEX_URL == (
        "https://app.squabbitgolf.com/w/league/usFIwmsORwD"
    )


# --- league page (# / Name / Tot points table) ---


def test_parse_fedex_league_table_uses_tot_as_points(league_html):
    assert fedex_cog.parse_fedex_table(league_html) == LEAGUE_ROWS


def test_parse_fedex_league_decimals_and_tied_ranks(league_html):
    rows = fedex_cog.parse_fedex_table(league_html)
    # Decimal points survive verbatim, tied ranks keep their "T".
    assert rows[0] == ("1", "G00dkn1ght", "54.7")
    assert rows[1] == ("2", "Risky Dmart", "50.7")
    assert rows[2][0] == rows[3][0] == "T3"
    assert rows[2][2] == rows[3][2] == "26"
    assert {rows[2][1], rows[3][1]} == {"Haske", "Deetz"}
    # The page holds 56 players; the board keeps the top 20, and
    # nobody below the cut (or unposted, shown "-") leaks in.
    assert len(rows) == 20
    assert all(points is not None for _, _, points in rows)


def test_parse_fedex_table_rejects_score_shaped_tot_table():
    # A tournament Tot column holds scores ("E", "+3", negatives) —
    # never points — so the Tot fallback must not accept it.
    with pytest.raises(ValueError):
        fedex_cog.parse_fedex_table(
            "<table><tr><th>#</th><th>Name</th><th>Tot</th></tr>"
            "<tr><td>1</td><td>Alumec</td><td>E</td></tr>"
            "<tr><td>2</td><td>Deetz</td><td>+3</td></tr></table>"
        )


def test_parse_fedex_table_points_header_wins_over_tot_table():
    # Even a points-plausible Tot table loses to a real points
    # header when both are on the page.
    html = (
        "<table><tr><th>#</th><th>Name</th><th>Tot</th></tr>"
        "<tr><td>1</td><td>League Leader</td><td>99.5</td></tr></table>"
        "<table><tr><th>#</th><th>Name</th><th>Pts</th></tr>"
        "<tr><td>1</td><td>Alumec</td><td>450</td></tr></table>"
    )
    assert fedex_cog.parse_fedex_table(html) == [("1", "Alumec", "450")]


# --- graphic renderer ---


def test_render_produces_png_at_expected_dimensions():
    png = fedex_graphic.render_fedex(ROWS)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    from PIL import Image

    img = Image.open(io.BytesIO(png))
    assert img.size == (1290, 1570)


def test_render_is_deterministic():
    assert fedex_graphic.render_fedex(ROWS) == fedex_graphic.render_fedex(ROWS)


def test_render_changes_when_points_change():
    changed = [list(r) for r in ROWS]
    changed[0] = ("1", "Alumec", "451")
    assert fedex_graphic.render_fedex(
        [tuple(r) for r in changed]
    ) != fedex_graphic.render_fedex(ROWS)


def test_render_handles_blank_points():
    blank = [(rank, name, None) for rank, name, _ in ROWS]
    png = fedex_graphic.render_fedex(blank)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"


def test_render_handles_decimal_points_and_tied_ranks():
    # League-page rows: decimal points render as-is and "T3" ranks
    # survive; changing a decimal changes the render.
    png = fedex_graphic.render_fedex(LEAGUE_ROWS)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    changed = [("1", "G00dkn1ght", "54.8")] + LEAGUE_ROWS[1:]
    assert fedex_graphic.render_fedex(changed) != png


def test_render_truncates_to_top_20():
    extra = ROWS + [("21", "Eggsiethered", "40"), ("22", "Ephraim Israel", "20")]
    assert fedex_graphic.render_fedex(extra) == fedex_graphic.render_fedex(ROWS)


def test_render_handles_fewer_than_20_rows():
    png = fedex_graphic.render_fedex(ROWS[:5])
    assert png[:8] == b"\x89PNG\r\n\x1a\n"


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

    monkeypatch.setattr(fedex_cog, "fetch_fedex_standings", fake_fetch)


def test_refresh_edits_when_render_changes(db_path, monkeypatch):
    run(db.init_db(db_path))
    message = FakeMessage(55)
    channel = FakeChannel(44, message=message)
    bot = FakeBot(db_path, channel)
    run(
        db.add_fedex_post(
            db_path,
            guild_id=1,
            channel_id=44,
            message_id=55,
            render_hash="stale",
        )
    )
    _patch_fetch(monkeypatch, ROWS)
    run(fedex_cog.refresh_fedex_posts(bot))
    assert len(message.edits) == 1
    edit = message.edits[0]
    assert edit["content"] == fedex_cog.POST_CONTENT
    assert fedex_cog.FEDEX_URL not in edit["content"]
    assert len(edit["attachments"]) == 1
    file = edit["attachments"][0]
    assert file.filename == fedex_cog.GRAPHIC_FILENAME
    # The new hash is stored, so a second tick skips the edit.
    run(fedex_cog.refresh_fedex_posts(bot))
    assert len(message.edits) == 1


def test_refresh_skips_edit_when_render_unchanged(db_path, monkeypatch):
    run(db.init_db(db_path))
    _, render_hash = fedex_cog.render_graphic(ROWS)
    message = FakeMessage(55)
    channel = FakeChannel(44, message=message)
    bot = FakeBot(db_path, channel)
    run(
        db.add_fedex_post(
            db_path,
            guild_id=1,
            channel_id=44,
            message_id=55,
            render_hash=render_hash,
        )
    )
    _patch_fetch(monkeypatch, ROWS)
    run(fedex_cog.refresh_fedex_posts(bot))
    assert message.edits == []


def test_refresh_removes_row_when_message_gone(db_path, monkeypatch):
    run(db.init_db(db_path))
    channel = FakeChannel(44, missing=True)
    bot = FakeBot(db_path, channel)
    run(
        db.add_fedex_post(
            db_path,
            guild_id=1,
            channel_id=44,
            message_id=55,
            render_hash="stale",
        )
    )
    _patch_fetch(monkeypatch, ROWS)
    run(fedex_cog.refresh_fedex_posts(bot))
    assert run(db.list_fedex_posts(db_path)) == []


def test_refresh_skips_tick_when_fetch_fails(db_path, monkeypatch):
    run(db.init_db(db_path))
    message = FakeMessage(55)
    channel = FakeChannel(44, message=message)
    bot = FakeBot(db_path, channel)
    run(
        db.add_fedex_post(
            db_path,
            guild_id=1,
            channel_id=44,
            message_id=55,
            render_hash="stale",
        )
    )

    async def failing_fetch():
        raise RuntimeError("squabbit down")

    monkeypatch.setattr(fedex_cog, "fetch_fedex_standings", failing_fetch)
    run(fedex_cog.refresh_fedex_posts(bot))
    assert message.edits == []
    # The post survives a failed tick.
    assert len(run(db.list_fedex_posts(db_path))) == 1


def test_refresh_loop_interval_is_fifteen_minutes():
    cog_cls = fedex_cog.FedexCog
    loop = cog_cls.refresh_fedex
    assert loop.minutes == 15.0


# --- command ---


class FakeGuild:
    id = 1


class FakePerms:
    def __init__(self, administrator=False, manage_guild=False):
        self.administrator = administrator
        self.manage_guild = manage_guild


class FakeUser:
    def __init__(self, perms=None):
        self.id = 123
        self.guild_permissions = perms or FakePerms()


class FakeResponse:
    def __init__(self):
        self.sent = []
        self.deferred = False

    async def send_message(self, content, *, ephemeral=False):
        self.sent.append({"content": content, "ephemeral": ephemeral})

    async def defer(self, *, ephemeral=False):
        self.deferred = True


class FakeFollowup:
    def __init__(self):
        self.sent = []

    async def send(self, content, *, ephemeral=False):
        self.sent.append({"content": content, "ephemeral": ephemeral})


class FakeInteraction:
    def __init__(self, channel, perms=None, guild_id=999):
        self.user = FakeUser(perms)
        self.response = FakeResponse()
        self.followup = FakeFollowup()
        self.channel = channel
        self.guild_id = guild_id


def _make_cog(bot):
    # Bypass __init__ (which starts the refresh loop) so the cog can
    # be exercised without a running bot.
    cog = fedex_cog.FedexCog.__new__(fedex_cog.FedexCog)
    cog.bot = bot
    return cog


def test_post_fedex_leaderboard_attaches_graphic(db_path, monkeypatch):
    run(db.init_db(db_path))
    channel = FakeChannel(44)
    bot = FakeBot(db_path, channel)
    cog = _make_cog(bot)
    interaction = FakeInteraction(channel, perms=FakePerms(manage_guild=True))
    _patch_fetch(monkeypatch, ROWS)
    run(cog.post_fedex_leaderboard.callback(cog, interaction))
    assert len(channel.sent) == 1
    sent = channel.sent[0]
    assert sent["content"] == fedex_cog.POST_CONTENT
    assert fedex_cog.FEDEX_URL not in sent["content"]
    assert sent["file"] is not None
    assert sent["file"].filename == fedex_cog.GRAPHIC_FILENAME
    posts = run(db.list_fedex_posts(db_path))
    assert len(posts) == 1
    assert posts[0][0] == 999 and posts[0][1] == 44
    assert posts[0][3]  # a render hash is stored
    # The interaction is deferred before the slow fetch+render, and
    # the confirmation goes out as a followup.
    assert interaction.response.deferred is True
    assert interaction.followup.sent[0]["ephemeral"] is True


def test_post_fedex_leaderboard_refuses_non_admin(db_path, monkeypatch):
    run(db.init_db(db_path))
    channel = FakeChannel(44)
    bot = FakeBot(db_path, channel)
    cog = _make_cog(bot)
    interaction = FakeInteraction(channel, perms=FakePerms())
    _patch_fetch(monkeypatch, ROWS)
    run(cog.post_fedex_leaderboard.callback(cog, interaction))
    assert channel.sent == []
    assert run(db.list_fedex_posts(db_path)) == []
    assert interaction.response.sent[0]["ephemeral"] is True


def test_post_fedex_leaderboard_replaces_same_channel_copy(db_path, monkeypatch):
    run(db.init_db(db_path))
    old_message = FakeMessage(55)
    channel = FakeChannel(44, message=old_message)
    bot = FakeBot(db_path, channel)
    cog = _make_cog(bot)
    run(
        db.add_fedex_post(
            db_path,
            guild_id=1,
            channel_id=44,
            message_id=55,
            render_hash="old",
        )
    )
    _patch_fetch(monkeypatch, ROWS)
    run(cog.post_fedex_leaderboard.callback(cog, FakeInteraction(channel, perms=FakePerms(manage_guild=True))))
    # The old copy is replaced, leaving one live row.
    posts = run(db.list_fedex_posts(db_path))
    assert len(posts) == 1
    assert posts[0][2] != 55


def test_post_fedex_leaderboard_posts_nothing_when_fetch_fails(db_path, monkeypatch):
    run(db.init_db(db_path))
    channel = FakeChannel(44)
    bot = FakeBot(db_path, channel)
    cog = _make_cog(bot)
    interaction = FakeInteraction(channel, perms=FakePerms(manage_guild=True))

    async def failing_fetch():
        raise RuntimeError("squabbit down")

    monkeypatch.setattr(fedex_cog, "fetch_fedex_standings", failing_fetch)
    run(cog.post_fedex_leaderboard.callback(cog, interaction))
    assert channel.sent == []
    assert run(db.list_fedex_posts(db_path)) == []
    assert interaction.response.deferred is True
    assert interaction.followup.sent[0]["ephemeral"] is True


def test_post_fedex_leaderboard_answers_instead_of_hanging_when_send_fails(
    db_path, monkeypatch
):
    # A failure after the defer (e.g. the bot cannot send in the
    # channel) used to leave the interaction stuck on "thinking".
    # It must answer with an error followup instead.
    run(db.init_db(db_path))

    class FailingChannel(FakeChannel):
        async def send(self, *, content=None, file=None):
            raise RuntimeError("cannot send here")

    channel = FailingChannel(44)
    bot = FakeBot(db_path, channel)
    cog = _make_cog(bot)
    interaction = FakeInteraction(channel, perms=FakePerms(manage_guild=True))
    _patch_fetch(monkeypatch, ROWS)
    run(cog.post_fedex_leaderboard.callback(cog, interaction))
    assert interaction.response.deferred is True
    assert len(interaction.followup.sent) == 1
    assert interaction.followup.sent[0]["ephemeral"] is True
    assert run(db.list_fedex_posts(db_path)) == []


def test_post_fedex_leaderboard_names_the_missing_permission(
    db_path, monkeypatch
):
    # A 403 on send cannot be fixed by retrying — the error must say
    # the bot lacks permission instead of asking to try again.
    import discord
    from unittest.mock import Mock

    run(db.init_db(db_path))

    class ForbiddenChannel(FakeChannel):
        async def send(self, *, content=None, file=None):
            raise discord.Forbidden(
                Mock(status=403),
                {"message": "Missing Permissions", "code": 50013},
            )

    channel = ForbiddenChannel(44)
    bot = FakeBot(db_path, channel)
    cog = _make_cog(bot)
    interaction = FakeInteraction(channel, perms=FakePerms(manage_guild=True))
    _patch_fetch(monkeypatch, ROWS)
    run(cog.post_fedex_leaderboard.callback(cog, interaction))
    assert interaction.response.deferred is True
    assert len(interaction.followup.sent) == 1
    assert "doesn't have permission" in interaction.followup.sent[0]["content"]
    assert "try again" not in interaction.followup.sent[0]["content"]


# --- reset ---


def test_reset_fedex_leaderboard_clears_only_this_channel(db_path, monkeypatch):
    run(db.init_db(db_path))
    old_message = FakeMessage(55)
    channel = FakeChannel(44, message=old_message)
    bot = FakeBot(db_path, channel)
    cog = _make_cog(bot)
    run(
        db.add_fedex_post(
            db_path, guild_id=1, channel_id=44, message_id=55,
            render_hash="old",
        )
    )
    run(
        db.add_fedex_post(
            db_path, guild_id=1, channel_id=45, message_id=66,
            render_hash="old",
        )
    )
    run(cog.reset_fedex_leaderboard.callback(cog, FakeInteraction(channel, perms=FakePerms(manage_guild=True))))
    assert old_message.deleted is True
    posts = run(db.list_fedex_posts(db_path))
    assert len(posts) == 1
    assert posts[0][1] == 45


def test_reset_fedex_leaderboard_forgets_hand_deleted_post(db_path, monkeypatch):
    # The message is already gone from Discord; the row must still
    # be forgotten so the next post starts clean.
    run(db.init_db(db_path))
    channel = FakeChannel(44, missing=True)
    bot = FakeBot(db_path, channel)
    cog = _make_cog(bot)
    run(
        db.add_fedex_post(
            db_path, guild_id=1, channel_id=44, message_id=55,
            render_hash="old",
        )
    )
    interaction = FakeInteraction(channel, perms=FakePerms(manage_guild=True))
    run(cog.reset_fedex_leaderboard.callback(cog, interaction))
    assert run(db.list_fedex_posts(db_path)) == []
    assert interaction.followup.sent[0]["ephemeral"] is True


def test_reset_fedex_leaderboard_reports_nothing_when_clear(db_path, monkeypatch):
    run(db.init_db(db_path))
    channel = FakeChannel(44)
    bot = FakeBot(db_path, channel)
    cog = _make_cog(bot)
    interaction = FakeInteraction(channel, perms=FakePerms(manage_guild=True))
    run(cog.reset_fedex_leaderboard.callback(cog, interaction))
    assert "Nothing tracked" in interaction.followup.sent[0]["content"]


def test_reset_fedex_leaderboard_refuses_non_admin(db_path, monkeypatch):
    run(db.init_db(db_path))
    channel = FakeChannel(44)
    bot = FakeBot(db_path, channel)
    cog = _make_cog(bot)
    interaction = FakeInteraction(channel, perms=FakePerms())
    run(cog.reset_fedex_leaderboard.callback(cog, interaction))
    assert interaction.response.sent[0]["ephemeral"] is True
    assert interaction.followup.sent == []
