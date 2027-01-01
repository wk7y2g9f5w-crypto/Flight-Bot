"""/post-leaderboard — live Squabbit leaderboard graphic, refreshed
every 15 minutes."""
import asyncio
import io
import os
import re
import tempfile

import pytest

from src import db, leaderboard_graphic
from src.cogs import leaderboard as leaderboard_cog


def run(coro):
    return asyncio.run(coro)


@pytest.fixture()
def db_path():
    with tempfile.TemporaryDirectory() as tmp:
        yield os.path.join(tmp, "test.db")


@pytest.fixture()
def fixture_html():
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "fixtures", "squabbit_week1.html")) as f:
        return f.read()


# Fixture page rows in Squabbit order:
# (team, r1, r2, total, posted, penalty) with None for a not-yet-posted
# score, posted = (players posted, roster size) for R2, and penalty
# the missing-player strokes added to R2 (0 when none).
ROWS = [
    ("Vikings", "-14", None, "-14", (0, 3), 0),
    ("Bears", "-12", None, "-12", (0, 3), 0),
    ("Raiders", "-12", None, "-12", (0, 3), 0),
    ("Packers", "-11", None, "-11", (0, 3), 0),
    ("Colts", "-10", None, "-10", (0, 3), 0),
    ("Browns", "-8", None, "-8", (0, 3), 0),
    ("Ravens", "-7", None, "-7", (0, 3), 0),
    ("Rams", "-5", None, "-5", (0, 3), 0),
    ("49ers", None, None, None, (0, 3), 0),
    ("Cowboys", None, None, None, (0, 3), 0),
    ("Bills", None, None, None, (0, 3), 0),
    ("Dolphins", None, None, None, (0, 3), 0),
]


# Combined rows the parser must produce from the fixture:
# R1 from the scramble table, R2 summed per team from the
# Strokeplay individuals table. Packers: Bushido +1, gazpotts1035 -2,
# Mike Roberts E -> R2 -1, Tot -12. Rams: WaterBoy +5, Baron Von
# Chippy E, BillyB not posted -> partial R2 +5, Tot E. Vikings: none
# of the three posted R2 -> R2 stays blank. The fixture's Overall
# table says Packers R2 5 / Tot -6 — that table is ignored, so the
# parse must NOT return those numbers.
COMBINED_ROWS = [
    ("Vikings", "-14", None, "-14", (0, 3), 0),
    ("Bears", "-12", None, "-12", (0, 3), 0),
    ("Raiders", "-12", None, "-12", (0, 3), 0),
    ("Packers", "-11", "-1", "-12", (3, 3), 0),
    ("Colts", "-10", None, "-10", (0, 3), 0),
    ("Browns", "-8", None, "-8", (0, 3), 0),
    ("Ravens", "-7", None, "-7", (0, 3), 0),
    ("Rams", "-5", "+5", "E", (2, 3), 0),
    ("49ers", None, None, None, (0, 3), 0),
    ("Cowboys", None, None, None, (0, 3), 0),
    ("Bills", None, None, None, (0, 3), 0),
    ("Dolphins", None, None, None, (0, 3), 0),
]


def _team_table(rows):
    body = "".join(
        "<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>"
        for row in rows
    )
    return (
        "<table><tr><th>#</th><th>Name</th><th>R1</th>"
        "<th>R2</th><th>Tot</th></tr>" + body + "</table>"
    )


def _format_page(*sections):
    """Build a minimal Squabbit-style page.

    sections: (data-format id, chip label, table html) in page order.
    """
    chips = "".join(
        f'<button class="format-chip" data-format="{fid}">{label}</button>'
        for fid, label, _ in sections
    )
    divs = "".join(
        f'<div class="leaderboard-format" data-format="{fid}">{table}</div>'
        for fid, _, table in sections
    )
    return f"<html><body>{chips}{divs}</body></html>"


# --- parser ---


def test_parse_team_table_combines_scramble_and_strokeplay(fixture_html):
    # The fixture mirrors the live page: three format views, and the
    # Overall Team Total table is the THIRD one. R1 comes from the
    # scramble view, R2 is summed per team from the Strokeplay
    # individuals — the Overall table's Packers R2 +5 / Tot -6 must
    # NOT appear in the result.
    assert leaderboard_cog.parse_team_table(fixture_html) == COMBINED_ROWS


def test_parse_team_table_uses_scramble_order(fixture_html):
    rows = leaderboard_cog.parse_team_table(fixture_html)
    assert [r[0] for r in rows] == [
        "Vikings", "Bears", "Raiders", "Packers", "Colts", "Browns",
        "Ravens", "Rams", "49ers", "Cowboys", "Bills", "Dolphins",
    ]


def test_parse_team_table_finds_tables_by_label_when_reordered():
    # The label match, not the tables' positions, decides which
    # tables are read — Strokeplay first, scramble second.
    strokeplay = _team_table([
        ("12", "Bushido", "-11", "+1", "-10"),
        ("4", "gazpotts1035", "-11", "-2", "-13"),
        ("11", "Mike Roberts", "-11", "E", "-11"),
    ])
    scramble = _team_table([
        ("4", "Packers", "-11", "-", "-11"),
    ])
    page = _format_page(
        ("strokeplay-id", "Strokeplay", strokeplay),
        ("scramble-id", "Round 1 Scramble", scramble),
    )
    assert leaderboard_cog.parse_team_table(page) == [
        ("Packers", "-11", "-1", "-12", (3, 3), 0),
    ]


def test_parse_team_table_shows_partial_sum_when_one_of_three_posts():
    # Only Stoogetime has posted R2 for the Vikings; the other two
    # are absent, so the team shows the partial sum, not a blank.
    strokeplay = _team_table([
        ("1", "Stoogetime", "-14", "-3", "-17"),
    ])
    scramble = _team_table([
        ("1", "Vikings", "-14", "-", "-14"),
    ])
    page = _format_page(
        ("scramble-id", "Round 1 Scramble", scramble),
        ("strokeplay-id", "Strokeplay", strokeplay),
    )
    assert leaderboard_cog.parse_team_table(page) == [
        ("Vikings", "-14", "-3", "-17", (1, 3), 0),
    ]


def test_parse_team_table_ignores_unmatched_roster_name():
    # A rostered player with no Strokeplay row counts as not posted;
    # the rest of the team still sums and the parse does not fail.
    strokeplay = _team_table([
        ("12", "Bushido", "-11", "+1", "-10"),
        ("4", "gazpotts1035", "-11", "-2", "-13"),
    ])
    scramble = _team_table([
        ("4", "Packers", "-11", "-", "-11"),
    ])
    page = _format_page(
        ("scramble-id", "Round 1 Scramble", scramble),
        ("strokeplay-id", "Strokeplay", strokeplay),
    )
    rosters = {"Packers": ["Bushido", "gazpotts1035", "Nobody Here"]}
    assert leaderboard_cog.parse_team_table(page, rosters) == [
        ("Packers", "-11", "-1", "-12", (2, 3), 0),
    ]


def _bills_page(ephraim_r2):
    # The live Week 1 Bills situation (Cayden 2026-12-04): Deetz -9
    # and Almost Neo +16 posted R2; Ephraim Israel (B pot) missed the
    # deadline, so the Bills take +8 on their singles score — and the
    # penalty counts as the third entered score, so the count reads
    # 3/3.
    rows = [
        ("1", "Deetz", "-9", "-9", "-18"),
        ("35", "Almost Neo", "-9", "+16", "+7"),
    ]
    if ephraim_r2 is not None:
        rows.append(("T14", "Ephraim Israel", "-9", ephraim_r2, "-9"))
    strokeplay = _team_table(rows)
    scramble = _team_table([("T6", "Bills", "-9", "-", "-9")])
    return _format_page(
        ("scramble-id", "Round 1 Scramble", scramble),
        ("strokeplay-id", "Strokeplay", strokeplay),
    )


BILLS_ROSTER = {"Bills": ["Almost Neo", "Deetz", "Ephraim Israel"]}
BILLS_PENALTIES = {"Bills": {"Ephraim Israel": 8}}


def test_parse_team_table_applies_missing_player_penalty():
    # Ephraim never posted, so +8 lands on the Bills' R2: -9 + 16 + 8
    # = +15, total -9 + 15 = +6. The penalty counts as the third
    # entered score, so the count reads 3/3 and the team is final.
    page = _bills_page(ephraim_r2=None)
    assert leaderboard_cog.parse_team_table(
        page, BILLS_ROSTER, BILLS_PENALTIES
    ) == [("Bills", "-9", "+15", "+6", (3, 3), 8)]
    # And the live default mapping does the same with no argument.
    assert leaderboard_cog.parse_team_table(page) == [
        ("Bills", "-9", "+15", "+6", (3, 3), 8)
    ]


def test_parse_team_table_penalty_drops_when_player_posts():
    # If Ephraim posts late (+3), his score replaces the penalty:
    # R2 -9 + 16 + 3 = +10, total +1, 3/3, no penalty.
    page = _bills_page(ephraim_r2="+3")
    assert leaderboard_cog.parse_team_table(
        page, BILLS_ROSTER, BILLS_PENALTIES
    ) == [("Bills", "-9", "+10", "+1", (3, 3), 0)]


def test_parse_team_table_penalty_waits_until_sole_holdout():
    # Almost Neo hasn't posted either, so Ephraim is not the sole
    # holdout yet — the penalty waits and the Bills stay 1/3 at R2 -9.
    strokeplay = _team_table([
        ("1", "Deetz", "-9", "-9", "-18"),
    ])
    scramble = _team_table([("T6", "Bills", "-9", "-", "-9")])
    page = _format_page(
        ("scramble-id", "Round 1 Scramble", scramble),
        ("strokeplay-id", "Strokeplay", strokeplay),
    )
    assert leaderboard_cog.parse_team_table(
        page, BILLS_ROSTER, BILLS_PENALTIES
    ) == [("Bills", "-9", "-9", "-18", (1, 3), 0)]


def test_posted_count_colour_red_for_penalty():
    colour = leaderboard_graphic._posted_count_colour
    # A short count closed by a penalty still reads red; a penalized
    # 3/3 reads gold — the penalty is the third entered score.
    assert colour((2, 3), 5) == leaderboard_graphic.RED
    assert colour((3, 3), 8) == leaderboard_graphic.GOLD
    assert colour((3, 3), 0) == leaderboard_graphic.GOLD
    assert colour((1, 3), 0) == leaderboard_graphic.STATUS_LIGHT
    assert colour((0, 3), 0) == leaderboard_graphic.SUB_GRAY


def test_matchup_status_final_with_penalized_team():
    # A penalized 3/3 team counts as final, so its card reads FINAL
    # once the opponent is fully posted too. A short count closed by
    # a penalty is final as well.
    status = leaderboard_graphic._matchup_status
    full = ("-11", "-1", "-12", (3, 3), 0)
    penalized = ("-9", "+15", "+6", (3, 3), 8)
    assert status(full, penalized)[0] == "FINAL"
    assert status(penalized, full)[0] == "FINAL"
    short = ("-9", "+12", "+3", (2, 3), 5)
    assert status(full, short)[0] == "FINAL"


def test_parse_team_table_raises_without_scramble_table():
    strokeplay = _team_table([("1", "Haske", "-14", "-", "-14")])
    page = _format_page(
        ("strokeplay-id", "Strokeplay", strokeplay),
    )
    with pytest.raises(ValueError, match="no Round 1 Scramble table"):
        leaderboard_cog.parse_team_table(page)


def test_parse_team_table_raises_without_strokeplay_table():
    scramble = _team_table([("1", "Vikings", "-14", "-", "-14")])
    page = _format_page(
        ("scramble-id", "Round 1 Scramble", scramble),
    )
    with pytest.raises(ValueError, match="no Strokeplay table"):
        leaderboard_cog.parse_team_table(page)


def test_parse_team_table_rejects_empty_page():
    with pytest.raises(ValueError):
        leaderboard_cog.parse_team_table("<html><body>no tables</body></html>")


def test_parse_team_table_rejects_header_only_scramble_table():
    with pytest.raises(ValueError):
        leaderboard_cog.parse_team_table(
            _format_page(
                (
                    "scramble-id",
                    "Round 1 Scramble",
                    "<table><tr><th>#</th><th>Name</th><th>R1</th>"
                    "<th>R2</th><th>Tot</th></tr></table>",
                ),
                (
                    "strokeplay-id",
                    "Strokeplay",
                    _team_table([("1", "Haske", "-14", "-", "-14")]),
                ),
            )
        )


def test_team_rosters_cover_twelve_teams_of_three():
    rosters = leaderboard_cog.TEAM_ROSTERS
    assert len(rosters) == 12
    assert all(len(players) == 3 for players in rosters.values())
    all_players = [p for players in rosters.values() for p in players]
    assert len(all_players) == len(set(all_players)) == 36


def test_parse_team_table_reports_no_roster_as_unknown_count():
    # A team with no drafted roster has no R2 and no posted count —
    # the graphic shows no count instead of a misleading "0/3".
    scramble = _team_table([
        ("1", "Vikings", "-14", "-", "-14"),
    ])
    strokeplay = _team_table([
        ("1", "Stoogetime", "-14", "-3", "-17"),
    ])
    page = _format_page(
        ("scramble-id", "Round 1 Scramble", scramble),
        ("strokeplay-id", "Strokeplay", strokeplay),
    )
    assert leaderboard_cog.parse_team_table(page, {}) == [
        ("Vikings", "-14", None, "-14", None, 0),
    ]


# --- graphic renderer ---


def test_render_produces_png_at_original_dimensions():
    png = leaderboard_graphic.render_leaderboard(ROWS)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    from PIL import Image

    img = Image.open(io.BytesIO(png))
    assert img.size == (1290, 1613)


def test_render_is_deterministic():
    assert leaderboard_graphic.render_leaderboard(ROWS) == (
        leaderboard_graphic.render_leaderboard(ROWS)
    )


def test_render_changes_when_standings_change():
    changed = [list(r) for r in ROWS]
    changed[8] = ("49ers", "-9", None, "-9", (0, 3), 0)
    assert leaderboard_graphic.render_leaderboard(
        [tuple(r) for r in changed]
    ) != leaderboard_graphic.render_leaderboard(ROWS)


def test_render_handles_blank_teams():
    blank = [(name, None, None, None, (0, 3), 0)
             for name, _, _, _, _, _ in ROWS]
    png = leaderboard_graphic.render_leaderboard(blank)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"


def test_render_handles_partial_scores():
    partial = [("Vikings", "-14", "-2", "-16", (1, 3), 0)] + [
        (name, None, None, None, (0, 3), 0)
        for name, _, _, _, _, _ in ROWS[1:]
    ]
    png = leaderboard_graphic.render_leaderboard(partial)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"


def test_render_changes_when_only_the_count_changes():
    # A player posting (count 1/3 -> 2/3) with the same summed score
    # still repaints — otherwise the board would never show progress.
    one_posted = [("Vikings", "-14", "-2", "-16", (1, 3), 0)] + [
        (name, None, None, None, (0, 3), 0)
        for name, _, _, _, _, _ in ROWS[1:]
    ]
    two_posted = [("Vikings", "-14", "-2", "-16", (2, 3), 0)] + [
        (name, None, None, None, (0, 3), 0)
        for name, _, _, _, _, _ in ROWS[1:]
    ]
    assert leaderboard_graphic.render_leaderboard(
        one_posted
    ) != leaderboard_graphic.render_leaderboard(two_posted)


def test_matchup_status_needs_full_posting_for_final():
    # A partial R2 sum is a number, not a final score — the card must
    # not say FINAL while either team still has players to play.
    status = leaderboard_graphic._matchup_status
    full = ("-14", "-1", "-15", (3, 3), 0)
    partial = ("-14", "-1", "-15", (1, 3), 0)
    assert status(full, full)[0] == "FINAL"
    assert status(full, partial)[0] == "2ND HALF"
    assert status(partial, partial)[0] == "2ND HALF"
    assert status(("-14", "-", "-14", (0, 3), 0),
                  ("-12", "-", "-12", (0, 3), 0))[0] == "HALFTIME"
    assert status(("-", "-", "-", (0, 3), 0),
                  ("-12", "-", "-12", (0, 3), 0))[0] == "1ST HALF"


def test_render_tolerates_a_missing_team():
    # A team absent from the parse renders blank instead of killing
    # the whole refresh.
    png = leaderboard_graphic.render_leaderboard(ROWS[:11])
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
    async def fake_fetch(week=1):
        return standings

    monkeypatch.setattr(leaderboard_cog, "fetch_standings", fake_fetch)


def test_refresh_edits_when_render_changes(db_path, monkeypatch):
    run(db.init_db(db_path))
    message = FakeMessage(55)
    channel = FakeChannel(44, message=message)
    bot = FakeBot(db_path, channel)
    run(
        db.add_leaderboard_post(
            db_path,
            guild_id=1,
            channel_id=44,
            message_id=55,
            render_hash="stale",
        )
    )
    _patch_fetch(monkeypatch, ROWS)
    run(leaderboard_cog.refresh_leaderboard_posts(bot))
    assert len(message.edits) == 1
    edit = message.edits[0]
    assert edit["content"] == leaderboard_cog.POST_CONTENT
    assert leaderboard_cog.SQUABBIT_URL not in edit["content"]
    assert len(edit["attachments"]) == 1
    file = edit["attachments"][0]
    assert file.filename == leaderboard_cog.GRAPHIC_FILENAME
    # The new hash is stored, so a second tick skips the edit.
    run(leaderboard_cog.refresh_leaderboard_posts(bot))
    assert len(message.edits) == 1


def test_refresh_skips_edit_when_render_unchanged(db_path, monkeypatch):
    run(db.init_db(db_path))
    _, render_hash = leaderboard_cog.render_graphic(ROWS)
    message = FakeMessage(55)
    channel = FakeChannel(44, message=message)
    bot = FakeBot(db_path, channel)
    run(
        db.add_leaderboard_post(
            db_path,
            guild_id=1,
            channel_id=44,
            message_id=55,
            render_hash=render_hash,
        )
    )
    _patch_fetch(monkeypatch, ROWS)
    run(leaderboard_cog.refresh_leaderboard_posts(bot))
    assert message.edits == []


def test_refresh_removes_row_when_message_gone(db_path, monkeypatch):
    run(db.init_db(db_path))
    channel = FakeChannel(44, missing=True)
    bot = FakeBot(db_path, channel)
    run(
        db.add_leaderboard_post(
            db_path,
            guild_id=1,
            channel_id=44,
            message_id=55,
            render_hash="stale",
        )
    )
    _patch_fetch(monkeypatch, ROWS)
    run(leaderboard_cog.refresh_leaderboard_posts(bot))
    assert run(db.list_leaderboard_posts(db_path)) == []


def test_refresh_skips_tick_when_fetch_fails(db_path, monkeypatch):
    run(db.init_db(db_path))
    message = FakeMessage(55)
    channel = FakeChannel(44, message=message)
    bot = FakeBot(db_path, channel)
    run(
        db.add_leaderboard_post(
            db_path,
            guild_id=1,
            channel_id=44,
            message_id=55,
            render_hash="stale",
        )
    )

    async def failing_fetch():
        raise RuntimeError("squabbit down")

    monkeypatch.setattr(leaderboard_cog, "fetch_standings", failing_fetch)
    run(leaderboard_cog.refresh_leaderboard_posts(bot))
    assert message.edits == []
    # The post survives a failed tick.
    assert len(run(db.list_leaderboard_posts(db_path))) == 1


def test_refresh_loop_interval_is_fifteen_minutes():
    cog_cls = leaderboard_cog.LeaderboardCog
    loop = cog_cls.refresh_leaderboard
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
    cog = leaderboard_cog.LeaderboardCog.__new__(leaderboard_cog.LeaderboardCog)
    cog.bot = bot
    return cog


def test_post_leaderboard_attaches_graphic(db_path, monkeypatch):
    run(db.init_db(db_path))
    channel = FakeChannel(44)
    bot = FakeBot(db_path, channel)
    cog = _make_cog(bot)
    interaction = FakeInteraction(channel, perms=FakePerms(manage_guild=True))
    _patch_fetch(monkeypatch, ROWS)
    run(cog.post_leaderboard.callback(cog, interaction))
    assert len(channel.sent) == 1
    sent = channel.sent[0]
    assert sent["content"] == leaderboard_cog.POST_CONTENT
    assert leaderboard_cog.SQUABBIT_URL not in sent["content"]
    assert sent["file"] is not None
    assert sent["file"].filename == leaderboard_cog.GRAPHIC_FILENAME
    posts = run(db.list_leaderboard_posts(db_path))
    assert len(posts) == 1
    assert posts[0][0] == 999 and posts[0][1] == 44
    assert posts[0][3]  # a render hash is stored
    # The interaction is deferred before the slow fetch+render, and
    # the confirmation goes out as a followup.
    assert interaction.response.deferred is True
    assert interaction.followup.sent[0]["ephemeral"] is True


def test_post_leaderboard_refuses_non_admin(db_path, monkeypatch):
    run(db.init_db(db_path))
    channel = FakeChannel(44)
    bot = FakeBot(db_path, channel)
    cog = _make_cog(bot)
    interaction = FakeInteraction(channel, perms=FakePerms())
    _patch_fetch(monkeypatch, ROWS)
    run(cog.post_leaderboard.callback(cog, interaction))
    assert channel.sent == []
    assert run(db.list_leaderboard_posts(db_path)) == []
    assert interaction.response.sent[0]["ephemeral"] is True


def test_post_leaderboard_replaces_same_channel_copy(db_path, monkeypatch):
    run(db.init_db(db_path))
    old_message = FakeMessage(55)
    channel = FakeChannel(44, message=old_message)
    bot = FakeBot(db_path, channel)
    cog = _make_cog(bot)
    run(
        db.add_leaderboard_post(
            db_path,
            guild_id=1,
            channel_id=44,
            message_id=55,
            render_hash="old",
        )
    )
    _patch_fetch(monkeypatch, ROWS)
    run(cog.post_leaderboard.callback(cog, FakeInteraction(channel, perms=FakePerms(manage_guild=True))))
    # The old copy is replaced, leaving one live row.
    posts = run(db.list_leaderboard_posts(db_path))
    assert len(posts) == 1
    assert posts[0][2] != 55


def test_post_leaderboard_posts_nothing_when_fetch_fails(db_path, monkeypatch):
    run(db.init_db(db_path))
    channel = FakeChannel(44)
    bot = FakeBot(db_path, channel)
    cog = _make_cog(bot)
    interaction = FakeInteraction(channel, perms=FakePerms(manage_guild=True))

    async def failing_fetch():
        raise RuntimeError("squabbit down")

    monkeypatch.setattr(leaderboard_cog, "fetch_standings", failing_fetch)
    run(cog.post_leaderboard.callback(cog, interaction))
    assert channel.sent == []
    assert run(db.list_leaderboard_posts(db_path)) == []
    assert interaction.response.deferred is True
    assert interaction.followup.sent[0]["ephemeral"] is True


def test_post_leaderboard_answers_instead_of_hanging_when_send_fails(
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
    run(cog.post_leaderboard.callback(cog, interaction))
    assert interaction.response.deferred is True
    assert len(interaction.followup.sent) == 1
    assert interaction.followup.sent[0]["ephemeral"] is True
    assert run(db.list_leaderboard_posts(db_path)) == []


def test_post_leaderboard_names_the_missing_permission(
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
    run(cog.post_leaderboard.callback(cog, interaction))
    assert interaction.response.deferred is True
    assert len(interaction.followup.sent) == 1
    assert "doesn't have permission" in interaction.followup.sent[0]["content"]
    assert "try again" not in interaction.followup.sent[0]["content"]


# --- reset ---


def test_reset_leaderboard_clears_only_this_channel(db_path, monkeypatch):
    run(db.init_db(db_path))
    old_message = FakeMessage(55)
    channel = FakeChannel(44, message=old_message)
    bot = FakeBot(db_path, channel)
    cog = _make_cog(bot)
    run(
        db.add_leaderboard_post(
            db_path, guild_id=1, channel_id=44, message_id=55,
            render_hash="old",
        )
    )
    run(
        db.add_leaderboard_post(
            db_path, guild_id=1, channel_id=45, message_id=66,
            render_hash="old",
        )
    )
    run(cog.reset_leaderboard.callback(cog, FakeInteraction(channel, perms=FakePerms(manage_guild=True))))
    assert old_message.deleted is True
    posts = run(db.list_leaderboard_posts(db_path))
    assert len(posts) == 1
    assert posts[0][1] == 45


def test_reset_leaderboard_forgets_hand_deleted_post(db_path, monkeypatch):
    # The message is already gone from Discord; the row must still
    # be forgotten so the next post starts clean.
    run(db.init_db(db_path))
    channel = FakeChannel(44, missing=True)
    bot = FakeBot(db_path, channel)
    cog = _make_cog(bot)
    run(
        db.add_leaderboard_post(
            db_path, guild_id=1, channel_id=44, message_id=55,
            render_hash="old",
        )
    )
    interaction = FakeInteraction(channel, perms=FakePerms(manage_guild=True))
    run(cog.reset_leaderboard.callback(cog, interaction))
    assert run(db.list_leaderboard_posts(db_path)) == []
    assert interaction.followup.sent[0]["ephemeral"] is True


def test_reset_leaderboard_reports_nothing_when_clear(db_path, monkeypatch):
    run(db.init_db(db_path))
    channel = FakeChannel(44)
    bot = FakeBot(db_path, channel)
    cog = _make_cog(bot)
    interaction = FakeInteraction(channel, perms=FakePerms(manage_guild=True))
    run(cog.reset_leaderboard.callback(cog, interaction))
    assert "Nothing tracked" in interaction.followup.sent[0]["content"]


def test_reset_leaderboard_refuses_non_admin(db_path, monkeypatch):
    run(db.init_db(db_path))
    channel = FakeChannel(44)
    bot = FakeBot(db_path, channel)
    cog = _make_cog(bot)
    interaction = FakeInteraction(channel, perms=FakePerms())
    run(cog.reset_leaderboard.callback(cog, interaction))
    assert interaction.response.sent[0]["ephemeral"] is True
    assert interaction.followup.sent == []


@pytest.fixture()
def fixture_html_week2():
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "fixtures", "squabbit_week2.html")) as f:
        return f.read()


# --- Week 2 board ---


def test_week2_matchups_cover_twelve_teams_once():
    teams = [
        team
        for home, away in leaderboard_graphic.MATCHUPS_WEEK2
        for team in (home[0], away[0])
    ]
    assert len(teams) == 12
    assert sorted(teams) == sorted(
        name for name, _, _, _, _, _ in ROWS
    )


def test_week2_matchups_match_caydens_mockup():
    # Pairings from Cayden's Week 2 screenshot (2026-12-05), in
    # grid order: left column then right, top to bottom.
    assert [
        (home[0], away[0])
        for home, away in leaderboard_graphic.MATCHUPS_WEEK2
    ] == [
        ("Bears", "Raiders"),
        ("Vikings", "Browns"),
        ("Packers", "49ers"),
        ("Rams", "Colts"),
        ("Cowboys", "Dolphins"),
        ("Bills", "Ravens"),
    ]


def test_render_week2_board():
    blank = [(name, None, None, None, (0, 3), 0)
             for name, _, _, _, _, _ in ROWS]
    png = leaderboard_graphic.render_leaderboard(
        blank,
        matchups=leaderboard_graphic.MATCHUPS_WEEK2,
        header_text=leaderboard_graphic.HEADER_TEXT_WEEK2,
        title=leaderboard_graphic.LEADERBOARD_TITLE_WEEK2,
    )
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    from PIL import Image

    assert Image.open(io.BytesIO(png)).size == (1290, 1613)
    # Deterministic, and distinct from the Week 1 board of the
    # same (unposted) rows — different pairings, header and title.
    assert png == leaderboard_graphic.render_leaderboard(
        blank,
        matchups=leaderboard_graphic.MATCHUPS_WEEK2,
        header_text=leaderboard_graphic.HEADER_TEXT_WEEK2,
        title=leaderboard_graphic.LEADERBOARD_TITLE_WEEK2,
    )
    assert png != leaderboard_graphic.render_leaderboard(blank)


def test_short_title_fits_the_title_slot():
    # "CLIFFS" is short: fitting it to the 665px width alone would
    # scale the font huge and overflow the title slot. The height
    # cap keeps it in the band the long Week 1 title uses.
    for title in ("CLIFFS", "OZARKS NATIONAL"):
        bbox = leaderboard_graphic._title_font(title).getbbox(title)
        assert bbox[3] - bbox[1] <= 90, title


def test_render_shows_dashes_for_unposted_scores():
    # Cayden's Week 2 mockup shows "--" where nothing is posted;
    # the old blank cells read as a rendering bug. The R1 cell of
    # the first card's home team sits clear of the logo, so any ink
    # there is the "--".
    blank = [(name, None, None, None, (0, 3), 0)
             for name, _, _, _, _, _ in ROWS]
    png = leaderboard_graphic.render_leaderboard(blank)
    from PIL import Image

    img = Image.open(io.BytesIO(png)).convert("RGB")
    cell = img.crop((320, 370, 400, 425))
    ink = sum(1 for px in cell.getdata() if px != (11, 20, 39))
    assert ink > 0


def test_parse_week2_page(fixture_html_week2):
    # Week 2 (Cliffs) parses with the same two-table logic and no
    # missing-player penalty — the Bills +8 was Week 1 only. At
    # fixture time only the 49ers have posted R1 (-13).
    rows = leaderboard_cog.parse_team_table(
        fixture_html_week2, penalties={}
    )
    by_name = {r[0]: r for r in rows}
    assert by_name["49ers"] == (
        "49ers", "-13", None, "-13", (0, 3), 0,
    )
    for name, row in by_name.items():
        if name != "49ers":
            assert row == (name, None, None, None, (0, 3), 0), name
    assert len(rows) == 12


def test_week2_render_uses_cliffs_and_pairings(fixture_html_week2):
    week2_rows = leaderboard_cog.parse_team_table(
        fixture_html_week2, penalties={},
    )
    png2, _ = leaderboard_cog.render_graphic(week2_rows, week=2)
    assert png2[:8] == b"\x89PNG\r\n\x1a\n"
    # Same rows on the Week 1 board render differently — different
    # pairings, header and title.
    png1, _ = leaderboard_cog.render_graphic(week2_rows, week=1)
    assert png2 != png1


def test_refresh_edits_each_weeks_post_with_its_content(
    db_path, monkeypatch
):
    run(db.init_db(db_path))
    message1 = FakeMessage(55)
    message2 = FakeMessage(56)

    # One tracked post per week in the same channel; the channel
    # mock serves both messages by id.
    class TwoMessageChannel(FakeChannel):
        def __init__(self):
            self.sent = []
            self._messages = {55: message1, 56: message2}

        async def fetch_message(self, message_id):
            return self._messages[message_id]

    bot = FakeBot(db_path, TwoMessageChannel())
    run(
        db.add_leaderboard_post(
            db_path,
            guild_id=1,
            channel_id=44,
            message_id=55,
            render_hash="stale",
            week=1,
        )
    )
    run(
        db.add_leaderboard_post(
            db_path,
            guild_id=1,
            channel_id=44,
            message_id=56,
            render_hash="stale",
            week=2,
        )
    )

    async def fake_fetch(week=1):
        return ROWS

    monkeypatch.setattr(leaderboard_cog, "fetch_standings", fake_fetch)
    run(leaderboard_cog.refresh_leaderboard_posts(bot))
    assert len(message1.edits) == 1
    assert message1.edits[0]["content"] == leaderboard_cog.POST_CONTENT
    assert (
        message1.edits[0]["attachments"][0].filename
        == leaderboard_cog.GRAPHIC_FILENAME
    )
    assert len(message2.edits) == 1
    assert (
        message2.edits[0]["content"]
        == leaderboard_cog.POST_CONTENT_WEEK2
    )
    assert (
        message2.edits[0]["attachments"][0].filename
        == leaderboard_cog.GRAPHIC_FILENAME_WEEK2
    )


def test_init_db_adds_week_column_to_old_db(db_path):
    # A database created before Week 2 existed has no week column;
    # init_db adds it and old rows read as Week 1.
    import aiosqlite

    async def make_old_db():
        async with aiosqlite.connect(db_path) as conn:
            await conn.execute(
                """CREATE TABLE leaderboard_posts(
                     guild_id INTEGER NOT NULL,
                     channel_id INTEGER NOT NULL,
                     message_id INTEGER NOT NULL,
                     render_hash TEXT NOT NULL DEFAULT '',
                     PRIMARY KEY (guild_id, channel_id, message_id)
                   )"""
            )
            await conn.execute(
                "INSERT INTO leaderboard_posts VALUES (1, 44, 55, 'abc')"
            )
            await conn.commit()

    run(make_old_db())
    run(db.init_db(db_path))
    assert run(db.list_leaderboard_posts(db_path)) == [
        (1, 44, 55, "abc", 1),
    ]


def test_week2_rosters_carry_caydens_swaps():
    # Cayden 2026-12-06, Week 2 onward only: Raiders — Azmonsoon
    # in, SandTrap out. Cowboys correction 2026-12-11: Hulk
    # (Squabbit Hulk0331) is the third player from now on, and any
    # scores he posts count. Dolphins already carry P_Lottery.
    # Two name changes are
    # for the graphic: Mike Roberts is the Squabbit name for the
    # Packers C slot (shown as TGC Harley on the Week 1 graphic;
    # Cayden called him BigDawgMike in his Week 2 message), so
    # Week 2 Packers now match Week 1; Banana Man is the Squabbit
    # name for the Colts B slot (shown as HwSvEnY10 on the
    # graphic), already in both files.
    rosters1 = leaderboard_cog.TEAM_ROSTERS
    rosters2 = leaderboard_cog.TEAM_ROSTERS_WEEK2
    assert len(rosters2) == 12
    assert set(rosters2) == set(rosters1)
    assert all(len(players) == 3 for players in rosters2.values())
    assert rosters2["Raiders"] == ["Alumec", "Azmonsoon", "Gtimes2"]
    assert rosters1["Packers"] == ["Bushido", "gazpotts1035", "Mike Roberts"]
    assert rosters2["Packers"] == ["Bushido", "gazpotts1035", "Mike Roberts"]
    assert rosters2["Cowboys"] == ["Storey", "Bdog420.2022", "Hulk0331"]
    assert rosters1["Cowboys"] == ["Storey", "Bdog420.2022", "Hulk0331"]
    assert rosters2["Dolphins"] == ["theTank1027", "P_Lottery", "Rappinrabai89"]
    assert rosters1["Colts"] == ["Big O NC", "Banana Man", "MayorNX"]
    assert rosters2["Colts"] == ["Big O NC", "Banana Man", "MayorNX"]
    for team in rosters1:
        if team != "Raiders":
            assert rosters2[team] == rosters1[team], team
    # The week's config points at its own rosters.
    assert leaderboard_cog.WEEKS[1]["rosters"] is rosters1
    assert leaderboard_cog.WEEKS[2]["rosters"] is rosters2


def test_rosters_are_per_week():
    # The same page parses differently under each week's rosters:
    # Week 1 sums SandTrap (+18); Week 2 sums his replacement
    # Azmonsoon (-2). The Packers are the same both weeks now —
    # Mike Roberts is the Squabbit name for the Packers C slot
    # (shown as TGC Harley on the Week 1 graphic, BigDawgMike in
    # Cayden's Week 2 message), so Week 2 matches his +5 and
    # ignores the stray BigDawgMike row.
    # (The R2 values are the live Week 1 scores for the players
    # who posted; the replacements' scores are made up for the
    # test — neither has posted on Squabbit yet.)
    strokeplay = _team_table([
        ("1", "Alumec", "-12", "+3", "-9"),
        ("1", "Gtimes2", "-12", "+3", "-9"),
        ("1", "SandTrap", "-12", "+18", "+6"),
        ("1", "Azmonsoon", "-12", "-2", "-14"),
        ("1", "Bushido", "-11", "+2", "-9"),
        ("1", "gazpotts1035", "-11", "-1", "-12"),
        ("1", "Mike Roberts", "-11", "+5", "-6"),
        ("1", "BigDawgMike", "-11", "-3", "-14"),
    ])
    scramble = _team_table([
        ("1", "Raiders", "-12", "-", "-12"),
        ("1", "Packers", "-11", "-", "-11"),
    ])
    page = _format_page(
        ("scramble-id", "Round 1 Scramble", scramble),
        ("strokeplay-id", "Strokeplay", strokeplay),
    )
    assert leaderboard_cog.parse_team_table(
        page, leaderboard_cog.TEAM_ROSTERS
    ) == [
        ("Raiders", "-12", "+24", "+12", (3, 3), 0),
        ("Packers", "-11", "+6", "-5", (3, 3), 0),
    ]
    assert leaderboard_cog.parse_team_table(
        page, leaderboard_cog.TEAM_ROSTERS_WEEK2
    ) == [
        ("Raiders", "-12", "+4", "-8", (3, 3), 0),
        ("Packers", "-11", "+6", "-5", (3, 3), 0),
    ]


# --- Week 3 board ---


@pytest.fixture()
def fixture_html_week3():
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "fixtures", "squabbit_week3.html")) as f:
        return f.read()


def test_week3_matchups_match_complete_schedule():
    # Cayden's complete 12-week schedule, 2026-12-11. It still
    # says Steelers, but Cayden confirmed the team changed to the
    # Ravens, so Week 3 is Packers vs Ravens.
    assert [
        (home[0], away[0])
        for home, away in leaderboard_graphic.MATCHUPS_WEEK3
    ] == [
        ("Bears", "Rams"),
        ("Vikings", "Raiders"),
        ("Packers", "Ravens"),
        ("49ers", "Browns"),
        ("Cowboys", "Bills"),
        ("Dolphins", "Colts"),
    ]
    teams = [
        team
        for home, away in leaderboard_graphic.MATCHUPS_WEEK3
        for team in (home[0], away[0])
    ]
    assert sorted(teams) == sorted(name for name, *_ in ROWS)


def test_week3_config_and_rosters():
    config = leaderboard_cog.WEEKS[3]
    assert config["url"].endswith("/pX2uYMyE0Ia")
    assert config["matchups"] is leaderboard_graphic.MATCHUPS_WEEK3
    assert config["header_text"] == "GGA TEAMS LEAGUE · WEEK 3"
    assert config["graphic_title"] == "TE ARAI NORTH"
    assert config["penalties"] == {}
    assert config["rosters"] is leaderboard_cog.TEAM_ROSTERS_WEEK3
    assert config["rosters"] is not leaderboard_cog.TEAM_ROSTERS_WEEK2
    # Cayden 2026-12-18: SKOL permanently replaces Storey on the
    # Cowboys from Week 3 onward. Weeks 1-2 keep Storey (he played
    # them); every other Week 3 team still matches Week 2.
    assert config["rosters"]["Cowboys"] == [
        "SKOL", "Bdog420.2022", "Hulk0331",
    ]
    assert leaderboard_cog.TEAM_ROSTERS_WEEK2["Cowboys"] == [
        "Storey", "Bdog420.2022", "Hulk0331",
    ]
    assert leaderboard_cog.TEAM_ROSTERS["Cowboys"] == [
        "Storey", "Bdog420.2022", "Hulk0331",
    ]
    for team, players in leaderboard_cog.TEAM_ROSTERS_WEEK2.items():
        if team != "Cowboys":
            assert config["rosters"][team] == players, team
    assert "Storey" not in {
        player
        for players in config["rosters"].values()
        for player in players
    }
    assert "SandTrap" not in {
        player
        for players in config["rosters"].values()
        for player in players
    }


def test_week3_cowboys_count_skol_not_storey():
    # Cayden 2026-12-18: SKOL permanently replaced Storey on the
    # Cowboys from Week 3 on. SKOL's posted singles score completes
    # the Cowboys' R2 (3/3); a Storey row on the page counts for
    # nothing now.
    strokeplay = _team_table([
        ("1", "SKOL", "-", "-2", "-2"),
        ("2", "Bdog420.2022", "-14", "-4", "-18"),
        ("3", "Hulk0331", "-14", "+12", "-2"),
        ("4", "Storey", "-", "-14", "-14"),
    ])
    scramble = _team_table([
        ("1", "Cowboys", "-14", "-", "-14"),
    ])
    page = _format_page(
        ("scramble-id", "Round 1 Scramble", scramble),
        ("strokeplay-id", "Strokeplay", strokeplay),
    )
    assert leaderboard_cog.parse_team_table(
        page,
        rosters=leaderboard_cog.TEAM_ROSTERS_WEEK3,
        penalties={},
    ) == [
        ("Cowboys", "-14", "+6", "-8", (3, 3), 0),
    ]


def test_parse_and_render_week3_page(fixture_html_week3):
    # Live page captured 2026-12-11, before Week 3 starts: all 12
    # teams present, every score unposted, no penalty.
    rows = leaderboard_cog.parse_team_table(
        fixture_html_week3,
        rosters=leaderboard_cog.TEAM_ROSTERS_WEEK3,
        penalties={},
    )
    assert len(rows) == 12
    assert {row[0] for row in rows} == {name for name, *_ in ROWS}
    assert all(row[1:] == (None, None, None, (0, 3), 0) for row in rows)
    png, _ = leaderboard_cog.render_graphic(rows, week=3)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    from PIL import Image

    assert Image.open(io.BytesIO(png)).size == (1290, 1613)
    assert png != leaderboard_cog.render_graphic(rows, week=2)[0]


def test_post_leaderboard_offers_week6():
    command = leaderboard_cog.LeaderboardCog.post_leaderboard
    assert len(command.description) <= 100
    week = next(p for p in command.parameters if p.name == "week")
    assert [(choice.name, choice.value) for choice in week.choices] == [
        ("Week 1", 1),
        ("Week 2", 2),
        ("Week 3", 3),
        ("Week 4", 4),
        ("Week 5", 5),
        ("Week 6", 6),
    ]


# --- Week 4 board ---


@pytest.fixture()
def fixture_html_week4():
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "fixtures", "squabbit_week4.html")) as f:
        return f.read()


def test_week4_matchups_match_complete_schedule():
    # Cayden's complete 12-week schedule, 2026-12-11. It still
    # says Steelers, but Cayden confirmed the team changed to the
    # Ravens, so Week 4 opens with Bears vs Ravens.
    assert [
        (home[0], away[0])
        for home, away in leaderboard_graphic.MATCHUPS_WEEK4
    ] == [
        ("Bears", "Ravens"),
        ("Vikings", "Colts"),
        ("Packers", "Dolphins"),
        ("49ers", "Raiders"),
        ("Rams", "Bills"),
        ("Cowboys", "Browns"),
    ]
    teams = [
        team
        for home, away in leaderboard_graphic.MATCHUPS_WEEK4
        for team in (home[0], away[0])
    ]
    assert sorted(teams) == sorted(name for name, *_ in ROWS)


def test_week4_config_and_rosters():
    config = leaderboard_cog.WEEKS[4]
    assert config["url"].endswith("/JB9dDi0QaX4")
    assert config["url"] == leaderboard_cog.SQUABBIT_URL_WEEK4
    assert config["matchups"] is leaderboard_graphic.MATCHUPS_WEEK4
    assert config["header_text"] == "GGA TEAMS LEAGUE · WEEK 4"
    assert config["graphic_title"] == "TOBACCO ROAD"
    # Cayden 2026-12-25: C-pot no-show penalty +7 for the Week 4
    # sole holdouts Almost Neo (Bills) and WaterBoy (Rams).
    assert config["penalties"] == {
        "Bills": {"Almost Neo": 7},
        "Rams": {"WaterBoy": 7},
    }
    assert config["rosters"] is leaderboard_cog.TEAM_ROSTERS_WEEK4
    assert config["rosters"] is not leaderboard_cog.TEAM_ROSTERS_WEEK3
    # Week 4 carries Week 3's rosters forward — including SKOL on
    # the Cowboys (Cayden 2026-12-18: SKOL permanently replaced
    # Storey from Week 3 onward) — with one name change: Cayden
    # 2026-12-24, the Packers C slot follows "BigDawgMike", the
    # name the Tobacco Road Squabbit page now lists him under.
    # Weeks 1-3 keep "Mike Roberts" (their pages still show it).
    expected = {
        team: list(players)
        for team, players in leaderboard_cog.TEAM_ROSTERS_WEEK3.items()
    }
    expected["Packers"] = ["Bushido", "gazpotts1035", "BigDawgMike"]
    assert config["rosters"] == expected
    assert config["rosters"]["Packers"] == [
        "Bushido", "gazpotts1035", "BigDawgMike",
    ]
    assert config["rosters"]["Cowboys"] == [
        "SKOL", "Bdog420.2022", "Hulk0331",
    ]
    assert "Storey" not in {
        player
        for players in config["rosters"].values()
        for player in players
    }
    assert "SandTrap" not in {
        player
        for players in config["rosters"].values()
        for player in players
    }


def test_parse_and_render_week4_page(fixture_html_week4):
    # Live page captured 2026-12-18, before Week 4 starts: all 12
    # teams present, every score unposted, no penalty.
    rows = leaderboard_cog.parse_team_table(
        fixture_html_week4,
        rosters=leaderboard_cog.TEAM_ROSTERS_WEEK4,
        penalties={},
    )
    assert len(rows) == 12
    assert {row[0] for row in rows} == {name for name, *_ in ROWS}
    assert all(row[1:] == (None, None, None, (0, 3), 0) for row in rows)
    png, _ = leaderboard_cog.render_graphic(rows, week=4)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    from PIL import Image

    assert Image.open(io.BytesIO(png)).size == (1290, 1613)
    assert png != leaderboard_cog.render_graphic(rows, week=3)[0]


def _post_fixture_score(html, data_name, cell_index, text):
    """Fill one score cell in the first fixture row for data_name.

    cell_index counts the row's round cells: 0 = R1, 1 = R2. The
    pre-start Week 4 fixture has every cell "-"; the Week 4 final
    state is reached by filling the scramble R1 cells and the
    posted players' strokeplay R2 cells, leaving the two no-shows
    unposted. (The first row with a given data-name is the one the
    parsers read: scramble table first, then strokeplay; the
    Overall table is ignored.)
    """
    row_re = re.compile(
        r'<tr data-name="' + re.escape(data_name) + r'".*?</tr>', re.S
    )
    match = row_re.search(html)
    assert match, data_name
    row = match.group(0)
    cell_re = re.compile(
        r'(<td class="leaderboard-round-cell"[^>]*>)[^<]*(</td>)'
    )
    cells = list(cell_re.finditer(row))
    target = cells[cell_index]
    new_row = (
        row[: target.start()]
        + target.group(1)
        + text
        + target.group(2)
        + row[target.end() :]
    )
    return html[: match.start()] + new_row + html[match.end() :]


def test_week4_no_show_penalties_fire(fixture_html_week4):
    # The live end-of-Week-4 state (checked 2026-12-25): Almost Neo
    # (Bills) and WaterBoy (Rams), both C pot, never posted R2 while
    # their teammates did, so Cayden's C-pot penalty (+7, ruled
    # 2026-12-25) lands on each team's singles score and counts as
    # the third entered score. Bills: R1 -11; Deetz -6 and Ephraim
    # E posted, so R2 = -6 + 0 + 7 = +1, total -10. Rams: R1 -8;
    # Baron -5 and BillyB +1 posted, so R2 = -5 + 1 + 7 = +3,
    # total -5.
    html = fixture_html_week4
    html = _post_fixture_score(html, "bills", 0, "-11")
    html = _post_fixture_score(html, "rams", 0, "-8")
    html = _post_fixture_score(html, "deetz", 1, "-6")
    html = _post_fixture_score(html, "ephraim israel", 1, "E")
    html = _post_fixture_score(html, "baron von chippy", 1, "-5")
    html = _post_fixture_score(html, "billyb", 1, "+1")
    config = leaderboard_cog.WEEKS[4]
    rows = {
        row[0]: row
        for row in leaderboard_cog.parse_team_table(
            html,
            rosters=config["rosters"],
            penalties=config["penalties"],
        )
    }
    assert rows["Bills"] == ("Bills", "-11", "+1", "-10", (3, 3), 7)
    assert rows["Rams"] == ("Rams", "-8", "+3", "-5", (3, 3), 7)
    # The singles board agrees: each no-show's row shows the +7 as
    # his entered score and the subtotal matches the scoreboard R2.
    groups = {
        group[0]: group
        for group in leaderboard_cog.parse_singles(
            html,
            rosters=config["rosters"],
            penalties=config["penalties"],
        )
    }
    bills = groups["Bills"]
    assert dict(bills[1])["Almost Neo"] == "+7"
    assert bills[2] == "+1" and bills[3] == (3, 3) and bills[4] == 7
    rams = groups["Rams"]
    assert dict(rams[1])["WaterBoy"] == "+7"
    assert rams[2] == "+3" and rams[3] == (3, 3) and rams[4] == 7


def test_week4_no_show_penalty_drops_when_player_posts(
    fixture_html_week4,
):
    # If Almost Neo posts late, his real score replaces the +7:
    # Bills R2 = -6 + 0 + 2 = -4, total -15, no penalty.
    html = fixture_html_week4
    html = _post_fixture_score(html, "bills", 0, "-11")
    html = _post_fixture_score(html, "deetz", 1, "-6")
    html = _post_fixture_score(html, "ephraim israel", 1, "E")
    html = _post_fixture_score(html, "almost neo", 1, "+2")
    config = leaderboard_cog.WEEKS[4]
    rows = {
        row[0]: row
        for row in leaderboard_cog.parse_team_table(
            html,
            rosters=config["rosters"],
            penalties=config["penalties"],
        )
    }
    assert rows["Bills"] == ("Bills", "-11", "-4", "-15", (3, 3), 0)


# --- Week 5 board ---


@pytest.fixture()
def fixture_html_week5():
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "fixtures", "squabbit_week5.html")) as f:
        return f.read()


def test_week5_matchups_match_complete_schedule():
    # Cayden's complete 12-week schedule, 2026-12-11. It still
    # says Steelers, but Cayden confirmed the team changed to the
    # Ravens, so Week 5 closes with Ravens vs Browns.
    assert [
        (home[0], away[0])
        for home, away in leaderboard_graphic.MATCHUPS_WEEK5
    ] == [
        ("Bears", "Colts"),
        ("Vikings", "Packers"),
        ("49ers", "Cowboys"),
        ("Rams", "Dolphins"),
        ("Bills", "Raiders"),
        ("Ravens", "Browns"),
    ]
    teams = [
        team
        for home, away in leaderboard_graphic.MATCHUPS_WEEK5
        for team in (home[0], away[0])
    ]
    assert sorted(teams) == sorted(name for name, *_ in ROWS)


def test_week5_config_and_rosters():
    config = leaderboard_cog.WEEKS[5]
    assert config["url"].endswith("/9ks0nrqTaUL")
    assert config["url"] == leaderboard_cog.SQUABBIT_URL_WEEK5
    assert config["matchups"] is leaderboard_graphic.MATCHUPS_WEEK5
    assert config["header_text"] == "GGA TEAMS LEAGUE · WEEK 5"
    assert config["graphic_title"] == "ALPINE"
    assert config["penalties"] == {}
    assert config["rosters"] is leaderboard_cog.TEAM_ROSTERS_WEEK5
    assert config["rosters"] is not leaderboard_cog.TEAM_ROSTERS_WEEK4
    # Week 5 carries Week 4's rosters forward — SKOL on the Cowboys
    # (Cayden 2026-12-18: SKOL permanently replaced Storey from
    # Week 3 onward) and BigDawgMike on the Packers (Cayden
    # 2026-12-24: Squabbit lists him as BigDawgMike) — with one
    # change: Cayden 2026-12-31, TBONE replaces Bdog420.2022 on
    # the Cowboys from Week 5 onward (Squabbit lists him as
    # TBONE; Bdog had not posted his Week 5 single). Weeks 1-4
    # keep Bdog420.2022 (he played those weeks).
    expected = {
        team: list(players)
        for team, players in leaderboard_cog.TEAM_ROSTERS_WEEK4.items()
    }
    expected["Cowboys"] = ["SKOL", "TBONE", "Hulk0331"]
    assert config["rosters"] == expected
    assert config["rosters"]["Cowboys"] == [
        "SKOL", "TBONE", "Hulk0331",
    ]
    assert leaderboard_cog.TEAM_ROSTERS_WEEK4["Cowboys"] == [
        "SKOL", "Bdog420.2022", "Hulk0331",
    ]
    assert config["rosters"]["Packers"] == [
        "Bushido", "gazpotts1035", "BigDawgMike",
    ]
    assert "Bdog420.2022" not in {
        player
        for players in config["rosters"].values()
        for player in players
    }
    assert "Storey" not in {
        player
        for players in config["rosters"].values()
        for player in players
    }
    assert "SandTrap" not in {
        player
        for players in config["rosters"].values()
        for player in players
    }
    assert "Mike Roberts" not in {
        player
        for players in config["rosters"].values()
        for player in players
    }


def test_week5_cowboys_count_tbone_not_bdog():
    # Cayden 2026-12-31: TBONE replaced Bdog420.2022 on the Cowboys
    # from Week 5 on (Bdog had not posted his Week 5 single, so the
    # swap covers Week 5). Live state when ruled: SKOL -5 and
    # Hulk0331 +13 posted, TBONE still to post — the Cowboys sit at
    # 2/3, and a Bdog420.2022 row counts for nothing now.
    strokeplay = _team_table([
        ("1", "SKOL", "-", "-5", "-5"),
        ("2", "Hulk0331", "-", "+13", "+13"),
        ("3", "TBONE", "-", "-", "-"),
        ("4", "Bdog420.2022", "-", "-4", "-4"),
    ])
    scramble = _team_table([
        ("1", "Cowboys", "-9", "-", "-9"),
    ])
    page = _format_page(
        ("scramble-id", "Round 1 Scramble", scramble),
        ("strokeplay-id", "Strokeplay", strokeplay),
    )
    assert leaderboard_cog.parse_team_table(
        page,
        rosters=leaderboard_cog.TEAM_ROSTERS_WEEK5,
        penalties={},
    ) == [
        ("Cowboys", "-9", "+8", "-1", (2, 3), 0),
    ]


def test_parse_and_render_week5_page(fixture_html_week5):
    # Live page captured 2026-12-26, before Week 5 starts: all 12
    # teams present, every score unposted, no penalty.
    rows = leaderboard_cog.parse_team_table(
        fixture_html_week5,
        rosters=leaderboard_cog.TEAM_ROSTERS_WEEK5,
        penalties={},
    )
    assert len(rows) == 12
    assert {row[0] for row in rows} == {name for name, *_ in ROWS}
    assert all(row[1:] == (None, None, None, (0, 3), 0) for row in rows)
    png, _ = leaderboard_cog.render_graphic(rows, week=5)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    from PIL import Image

    assert Image.open(io.BytesIO(png)).size == (1290, 1613)
    assert png != leaderboard_cog.render_graphic(rows, week=4)[0]


# --- Week 6 board ---


@pytest.fixture()
def fixture_html_week6():
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "fixtures", "squabbit_week6.html")) as f:
        return f.read()


def test_week6_matchups_match_complete_schedule():
    # Cayden's complete 12-week schedule, 2026-12-11. It still
    # says Steelers, but Cayden confirmed the team changed to the
    # Ravens, so Week 6 has Vikings vs Ravens.
    assert [
        (home[0], away[0])
        for home, away in leaderboard_graphic.MATCHUPS_WEEK6
    ] == [
        ("Bears", "Packers"),
        ("Vikings", "Ravens"),
        ("49ers", "Bills"),
        ("Rams", "Cowboys"),
        ("Dolphins", "Raiders"),
        ("Browns", "Colts"),
    ]
    teams = [
        team
        for home, away in leaderboard_graphic.MATCHUPS_WEEK6
        for team in (home[0], away[0])
    ]
    assert sorted(teams) == sorted(name for name, *_ in ROWS)


def test_week6_config_and_rosters():
    config = leaderboard_cog.WEEKS[6]
    assert config["url"].endswith("/dH3CcDXlRPq")
    assert config["url"] == leaderboard_cog.SQUABBIT_URL_WEEK6
    assert config["matchups"] is leaderboard_graphic.MATCHUPS_WEEK6
    assert config["header_text"] == "GGA TEAMS LEAGUE · WEEK 6"
    assert config["graphic_title"] == "BUFFALO RIDGE"
    assert config["penalties"] == {}
    assert config["rosters"] is leaderboard_cog.TEAM_ROSTERS_WEEK6
    assert config["rosters"] is not leaderboard_cog.TEAM_ROSTERS_WEEK5
    # Week 6 carries Week 5's rosters forward unchanged — TBONE on
    # the Cowboys (Cayden 2026-12-31: TBONE replaced Bdog420.2022
    # from Week 5 onward) and BigDawgMike on the Packers (Cayden
    # 2026-12-24: Squabbit lists him as BigDawgMike).
    assert config["rosters"] == leaderboard_cog.TEAM_ROSTERS_WEEK5
    assert config["rosters"]["Cowboys"] == [
        "SKOL", "TBONE", "Hulk0331",
    ]
    assert config["rosters"]["Packers"] == [
        "Bushido", "gazpotts1035", "BigDawgMike",
    ]
    assert "Bdog420.2022" not in {
        player
        for players in config["rosters"].values()
        for player in players
    }
    assert "Storey" not in {
        player
        for players in config["rosters"].values()
        for player in players
    }
    assert "SandTrap" not in {
        player
        for players in config["rosters"].values()
        for player in players
    }
    assert "Mike Roberts" not in {
        player
        for players in config["rosters"].values()
        for player in players
    }


def test_parse_and_render_week6_page(fixture_html_week6):
    # Live page captured 2027-01-01, before Week 6 starts: all 12
    # teams present, every score unposted, no penalty. TBONE has
    # no row on the page yet, so he reads as unposted; the stray
    # Bdog420.2022 row counts for nothing (he is not rostered).
    rows = leaderboard_cog.parse_team_table(
        fixture_html_week6,
        rosters=leaderboard_cog.TEAM_ROSTERS_WEEK6,
        penalties={},
    )
    assert len(rows) == 12
    assert {row[0] for row in rows} == {name for name, *_ in ROWS}
    assert all(row[1:] == (None, None, None, (0, 3), 0) for row in rows)
    png, _ = leaderboard_cog.render_graphic(rows, week=6)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    from PIL import Image

    assert Image.open(io.BytesIO(png)).size == (1290, 1613)
    assert png != leaderboard_cog.render_graphic(rows, week=5)[0]
