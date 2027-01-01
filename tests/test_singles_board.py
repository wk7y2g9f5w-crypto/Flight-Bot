"""Live Singles (Round 2) board (/post-singles-board).

Cayden, 2026-12-18: a separate board underneath the Teams Live
Scoreboard for the week's singles round — teammates stay together
under their team, with a THRU column. Squabbit publishes no
mid-round hole progress, so THRU is "F" once a player's round has
posted and "—" while he is still to post. Subtotals are the
scoreboard's partial sums (posted players only), so the two
boards can never disagree.
"""
import asyncio
import io
import os

import pytest
from PIL import Image

from src import db, singles_graphic
from src.cogs import leaderboard as leaderboard_cog
from src.cogs import singles as singles_cog

run = asyncio.run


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
    chips = "".join(
        f'<button class="format-chip" data-format="{fid}">{label}</button>'
        for fid, label, _ in sections
    )
    divs = "".join(
        f'<div class="leaderboard-format" data-format="{fid}">{table}</div>'
        for fid, _, table in sections
    )
    return f"<html><body>{chips}{divs}</body></html>"


def _page(strokeplay_rows, scramble_rows=()):
    sections = []
    if scramble_rows:
        sections.append(
            ("f1", "Round 1 Scramble", _team_table(scramble_rows))
        )
    sections.append(("f2", "Strokeplay", _team_table(strokeplay_rows)))
    return _format_page(*sections)


@pytest.fixture()
def db_path(tmp_path):
    path = str(tmp_path / "singles.db")
    run(db.init_db(path))
    return path


# --- parse: grouping, strays, partial sums ---


def test_parse_singles_groups_rostered_players_only():
    page = _page([
        ("1", "SKOL", "-", "-2", "-2"),
        ("2", "Bdog420.2022", "-", "-4", "-4"),
        ("3", "Hulk0331", "-", "+12", "+12"),
        ("4", "Storey", "-", "-14", "-14"),  # off the roster now
        ("5", "SandTrap", "-", "-20", "-20"),  # stray, never rostered
    ])
    groups = {
        team: (players, subtotal, posted, penalty)
        for team, players, subtotal, posted, penalty
        in leaderboard_cog.parse_singles(
            page, rosters=leaderboard_cog.TEAM_ROSTERS_WEEK3, penalties={}
        )
    }
    players, subtotal, posted, penalty = groups["Cowboys"]
    assert players == [
        ("SKOL", "-2"), ("Bdog420.2022", "-4"), ("Hulk0331", "+12"),
    ]
    assert subtotal == "+6"
    assert posted == (3, 3)
    assert penalty == 0
    # Nobody else posted: every other team is fully unposted.
    for team, (players, subtotal, posted, _) in groups.items():
        if team != "Cowboys":
            assert subtotal is None and posted == (0, 3), team
            assert all(score is None for _, score in players), team


def test_parse_singles_week5_cowboys_tbone_not_bdog():
    # Cayden 2026-12-31: TBONE replaced Bdog420.2022 on the Cowboys
    # from Week 5 on. Live state when ruled: SKOL -5 and Hulk0331
    # +13 posted, TBONE still to post — a Bdog420.2022 row counts
    # for nothing now.
    page = _page([
        ("1", "SKOL", "-", "-5", "-5"),
        ("2", "Hulk0331", "-", "+13", "+13"),
        ("3", "TBONE", "-", "-", "-"),
        ("4", "Bdog420.2022", "-", "-4", "-4"),  # off the roster now
    ])
    groups = {
        team: (players, subtotal, posted, penalty)
        for team, players, subtotal, posted, penalty
        in leaderboard_cog.parse_singles(
            page, rosters=leaderboard_cog.TEAM_ROSTERS_WEEK5, penalties={}
        )
    }
    players, subtotal, posted, penalty = groups["Cowboys"]
    assert players == [
        ("SKOL", "-5"), ("TBONE", None), ("Hulk0331", "+13"),
    ]
    assert subtotal == "+8"
    assert posted == (2, 3)
    assert penalty == 0


def test_parse_singles_week6_page_tbone_unposted_bdog_ignored():
    # The real Week 6 page (Buffalo Ridge), captured 2027-01-01
    # before the week starts: nobody has posted. TBONE has no row
    # on the page yet, so he reads as unposted; the stray
    # Bdog420.2022 row counts for nothing (Cayden 2026-12-31: he
    # is off the Cowboys roster from Week 5 onward).
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "fixtures", "squabbit_week6.html")) as f:
        page = f.read()
    groups = {
        team: (players, subtotal, posted, penalty)
        for team, players, subtotal, posted, penalty
        in leaderboard_cog.parse_singles(
            page, rosters=leaderboard_cog.TEAM_ROSTERS_WEEK6, penalties={}
        )
    }
    assert len(groups) == 12
    players, subtotal, posted, penalty = groups["Cowboys"]
    assert players == [
        ("SKOL", None), ("TBONE", None), ("Hulk0331", None),
    ]
    assert subtotal is None and posted == (0, 3) and penalty == 0
    players, subtotal, posted, penalty = groups["Raiders"]
    assert players == [
        ("Alumec", None), ("Azmonsoon", None), ("Gtimes2", None),
    ]
    assert subtotal is None and posted == (0, 3) and penalty == 0
    for team, (players, subtotal, posted, _) in groups.items():
        assert subtotal is None and posted == (0, 3), team
        assert all(score is None for _, score in players), team


def test_parse_singles_partial_subtotal_counts_posted_only():
    page = _page([
        ("1", "Dislord", "-", "-6", "-6"),
        ("2", "Mkey44", "-", "+2", "+2"),
        # Tom Hiensch has not posted.
    ])
    groups = {
        team: group
        for team, *group in leaderboard_cog.parse_singles(
            page, rosters=leaderboard_cog.TEAM_ROSTERS_WEEK3, penalties={}
        )
    }
    players, subtotal, posted, _ = groups["Bears"]
    assert players == [
        ("Dislord", "-6"), ("Mkey44", "+2"), ("Tom Hiensch", None),
    ]
    assert subtotal == "-4"  # posted players only
    assert posted == (2, 3)


def test_parse_singles_missing_strokeplay_table_raises():
    with pytest.raises(ValueError, match="no Strokeplay table"):
        leaderboard_cog.parse_singles(
            "<html><body></body></html>",
            rosters=leaderboard_cog.TEAM_ROSTERS_WEEK3,
            penalties={},
        )


def _full_week3_page():
    """Every Week 3 player posted, with deterministic scores, plus
    a stray SandTrap row that must count for nothing."""
    strokeplay = []
    scramble = []
    for i, (team, players) in enumerate(
        leaderboard_cog.TEAM_ROSTERS_WEEK3.items()
    ):
        scramble.append((str(i + 1), team, "-10", "-", "-10"))
        for j, player in enumerate(players):
            value = (i * 3 + j) % 9 - 4  # -4..+4, includes E
            text = leaderboard_cog._format_score(value)
            strokeplay.append(("-", player, "-", text, text))
    strokeplay.append(("-", "SandTrap", "-", "-20", "-20"))
    return _page(strokeplay, scramble)


def test_parse_singles_subtotals_match_scoreboard_r2():
    page = _full_week3_page()
    team_rows = {
        team: r2
        for team, _r1, r2, _tot, _posted, _pen in leaderboard_cog
        .parse_team_table(
            page, rosters=leaderboard_cog.TEAM_ROSTERS_WEEK3, penalties={}
        )
    }
    for team, _players, subtotal, posted, _pen in leaderboard_cog \
            .parse_singles(
                page, rosters=leaderboard_cog.TEAM_ROSTERS_WEEK3,
                penalties={},
            ):
        assert subtotal == team_rows[team], team
        assert posted == (3, 3), team


# --- the Week 1 Bills penalty, mirrored ---


def _bills_page(ephraim_row, deetz="-2"):
    strokeplay = [
        ("1", "Almost Neo", "-", "-3", "-3"),
        ("2", "Deetz", "-", deetz, deetz),
    ]
    if ephraim_row is not None:
        strokeplay.append(ephraim_row)
    scramble = [("1", "Bills", "-10", "-", "-10")]
    return _page(strokeplay, scramble)


def test_week1_penalty_shows_as_the_players_entered_score():
    # Ephraim Israel never posted; the other two Bills are in, so
    # his +8 penalty fires — on the singles board his row shows the
    # penalty as his entered score, exactly as the scoreboard folds
    # it into the Bills' R2.
    page = _bills_page(ephraim_row=None)
    team_rows = leaderboard_cog.parse_team_table(page)
    bills_r2 = next(r2 for team, _r1, r2, *_ in team_rows if team == "Bills")
    groups = {
        team: group
        for team, *group in leaderboard_cog.parse_singles(page)
    }
    players, subtotal, posted, penalty = groups["Bills"]
    assert players == [
        ("Almost Neo", "-3"), ("Deetz", "-2"), ("Ephraim Israel", "+8"),
    ]
    assert penalty == 8
    assert posted == (3, 3)
    assert subtotal == bills_r2 == "+3"


def test_week1_penalty_waits_until_he_is_the_sole_holdout():
    # Deetz is also still out, so Ephraim is not a no-show yet:
    # no penalty, his row stays unposted.
    page = _bills_page(ephraim_row=None, deetz="-")
    groups = {
        team: group
        for team, *group in leaderboard_cog.parse_singles(page)
    }
    players, subtotal, posted, penalty = groups["Bills"]
    assert players == [
        ("Almost Neo", "-3"), ("Deetz", None), ("Ephraim Israel", None),
    ]
    assert penalty == 0
    assert posted == (1, 3)
    assert subtotal == "-3"


def test_week1_posted_score_replaces_the_penalty():
    page = _bills_page(
        ephraim_row=("3", "Ephraim Israel", "-", "+1", "+1")
    )
    groups = {
        team: group
        for team, *group in leaderboard_cog.parse_singles(page)
    }
    players, subtotal, posted, penalty = groups["Bills"]
    assert ("Ephraim Israel", "+1") in players
    assert penalty == 0
    assert posted == (3, 3)
    assert subtotal == "-4"


def test_week3_fixture_groups_all_unposted():
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "fixtures", "squabbit_week3.html")) as f:
        page = f.read()
    groups = leaderboard_cog.parse_singles(
        page, rosters=leaderboard_cog.TEAM_ROSTERS_WEEK3, penalties={}
    )
    assert len(groups) == 12
    for _team, players, subtotal, posted, _pen in groups:
        assert subtotal is None
        assert posted == (0, 3)
        assert all(score is None for _, score in players)
    cowboys = next(g for g in groups if g[0] == "Cowboys")
    assert [name for name, _ in cowboys[1]] == [
        "SKOL", "Bdog420.2022", "Hulk0331",
    ]


# --- ordering ---


def _group(team, players, subtotal, posted):
    return (team, players, subtotal, posted, 0)


def test_order_groups_teams_by_subtotal_unposted_last():
    groups = [
        _group("Rams", [("A", "+1")], "+1", (1, 3)),
        _group("Bears", [("B", "-6")], "-6", (1, 3)),
        _group("Colts", [("C", None)], None, (0, 3)),
        _group("49ers", [("D", "-6")], "-6", (1, 3)),
    ]
    ordered = singles_cog.order_groups(groups, 3)
    # -6 tie breaks on team name; the scoreless team sits last.
    assert [g[0] for g in ordered] == ["49ers", "Bears", "Rams", "Colts"]


def test_order_groups_players_by_score_unposted_last():
    groups = [
        _group(
            "Bears",
            [("Mkey44", "+2"), ("Tom Hiensch", None),
             ("Dislord", "-6"), ("Extra", "-6")],
            "-4", (3, 4),
        )
    ]
    ordered = singles_cog.order_groups(groups, 3)
    players = ordered[0][3]
    # Equal scores keep roster order; the unposted player is last.
    assert players == [
        ("Dislord", "-6"), ("Extra", "-6"),
        ("Mkey44", "+2"), ("Tom Hiensch", None),
    ]
    # Conference/logo info is attached from the week's matchups.
    assert ordered[0][1] == "GNC NORTH"
    assert ordered[0][2] == "CHI"


# --- THRU + rendering ---


def test_thru_text_is_f_only_once_posted():
    assert singles_graphic.thru_text("-2") == "F"
    assert singles_graphic.thru_text("E") == "F"
    assert singles_graphic.thru_text("+8") == "F"
    assert singles_graphic.thru_text(None) == "—"


def _red_pixels(img, x0, x1, y0, y1):
    """Count red-dominant pixels (the UNDER_PAR text) in a region.

    Gold (240,180,0), white, gray and the navy cards never satisfy
    r > 150 with r-g and r-b both > 80, so a zero count really
    means no red was drawn there.
    """
    count = 0
    for y in range(y0, y1):
        for x in range(x0, x1):
            r, g, b = img.getpixel((x, y))
            if r > 150 and r - g > 80 and r - b > 80:
                count += 1
    return count


def _score_region(img, card_index, row_index):
    x0, y0 = singles_graphic.card_origin(card_index)
    top = y0 + singles_graphic.ROWS_TOP + row_index * singles_graphic.ROW_H
    return _red_pixels(
        img,
        x0 + singles_graphic.SCORE_X - 50,
        x0 + singles_graphic.SCORE_X + 50,
        top,
        top + singles_graphic.ROW_H,
    )


def test_render_red_only_on_under_par_scores():
    groups = [
        (
            "Bears", "GNC NORTH", "CHI",
            [("Under Par", "-5"), ("Even Par", "E"), ("Over Par", "+3")],
            "-2", (3, 3), 0,
        ),
        (
            "Bills", "GAC EAST", "BUF",
            [("In Early", "-2"), ("Also In", "+1"), ("Still Out", None)],
            "-1", (2, 3), 0,
        ),
    ]
    img = Image.open(
        io.BytesIO(
            singles_graphic.render_singles(
                groups, "GGA TEAMS LEAGUE · WEEK 3",
                "TE ARAI NORTH · ROUND 2 STROKE PLAY",
            )
        )
    ).convert("RGB")
    assert _score_region(img, 0, 0) > 50  # -5 drawn in red
    assert _score_region(img, 0, 1) == 0  # E stays white
    assert _score_region(img, 0, 2) == 0  # +3 stays white
    assert _score_region(img, 1, 0) > 50  # -2 drawn in red
    assert _score_region(img, 1, 2) == 0  # unposted "--" stays muted


def test_render_is_deterministic_and_hash_tracks_scores():
    groups = singles_cog.order_groups(
        leaderboard_cog.parse_singles(
            _full_week3_page(),
            rosters=leaderboard_cog.TEAM_ROSTERS_WEEK3, penalties={},
        ),
        3,
    )
    png, digest = singles_cog.render_graphic((3, groups))
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    assert singles_cog.render_graphic((3, groups)) == (png, digest)
    changed = [
        (team, conf, abbr,
         [(name, "-9" if (team, name) == ("Bears", "Dislord") else score)
          for name, score in players],
         subtotal, posted, penalty)
        for team, conf, abbr, players, subtotal, posted, penalty in groups
    ]
    assert singles_cog.render_graphic((3, changed))[1] != digest


def test_empty_board_renders():
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "fixtures", "squabbit_week3.html")) as f:
        page = f.read()
    groups = singles_cog.order_groups(
        leaderboard_cog.parse_singles(
            page, rosters=leaderboard_cog.TEAM_ROSTERS_WEEK3, penalties={}
        ),
        3,
    )
    png, _ = singles_cog.render_graphic((3, groups))
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    # Twelve scoreless teams order by name.
    assert [g[0] for g in groups] == sorted(g[0] for g in groups)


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

    async def send(self, *, content=None, file=None, **kwargs):
        sent = FakeMessage(9000 + len(self.sent))
        self.sent.append({"content": content, "file": file, "message": sent})
        return sent


class FakeBot:
    def __init__(self, path, channel):
        self.db_path = path
        self._channel = channel

    def get_channel(self, channel_id):
        return self._channel


def _board_groups():
    return singles_cog.order_groups(
        leaderboard_cog.parse_singles(
            _full_week3_page(),
            rosters=leaderboard_cog.TEAM_ROSTERS_WEEK3, penalties={},
        ),
        3,
    )


def _patch_fetch(monkeypatch, groups=None):
    async def fake_fetch(week):
        return _board_groups() if groups is None else groups

    monkeypatch.setattr(singles_cog, "fetch_board_groups", fake_fetch)


def _add_post(db_path, message_id=55, render_hash="stale", week=3):
    run(
        db.add_singles_post(
            db_path, guild_id=1, channel_id=44,
            message_id=message_id, render_hash=render_hash, week=week,
        )
    )


def test_refresh_edits_when_render_changes(db_path, monkeypatch):
    _patch_fetch(monkeypatch)
    message = FakeMessage(55)
    channel = FakeChannel(44, message=message)
    bot = FakeBot(db_path, channel)
    _add_post(db_path)
    run(singles_cog.refresh_singles_posts(bot))
    assert len(message.edits) == 1
    edit = message.edits[0]
    assert edit["content"] == singles_cog.post_content(3)
    assert edit["attachments"][0].filename == singles_cog.graphic_filename(3)
    # The new hash is stored, so a second tick skips the edit.
    run(singles_cog.refresh_singles_posts(bot))
    assert len(message.edits) == 1


def test_refresh_skips_edit_when_render_unchanged(db_path, monkeypatch):
    _patch_fetch(monkeypatch)
    _, render_hash = singles_cog.render_graphic((3, _board_groups()))
    message = FakeMessage(55)
    channel = FakeChannel(44, message=message)
    bot = FakeBot(db_path, channel)
    _add_post(db_path, render_hash=render_hash)
    run(singles_cog.refresh_singles_posts(bot))
    assert message.edits == []
    assert channel.sent == []


def test_refresh_reposts_when_message_deleted(db_path, monkeypatch):
    _patch_fetch(monkeypatch)
    channel = FakeChannel(44, missing=True)
    bot = FakeBot(db_path, channel)
    _add_post(db_path)
    run(singles_cog.refresh_singles_posts(bot))
    assert len(channel.sent) == 1
    assert channel.sent[0]["content"] == singles_cog.post_content(3)
    assert channel.sent[0]["file"].filename == (
        singles_cog.graphic_filename(3)
    )
    posts = run(db.list_singles_posts(db_path))
    assert len(posts) == 1
    assert posts[0][2] == channel.sent[0]["message"].id
    assert posts[0][3] != "stale"
    assert posts[0][4] == 3


def test_refresh_clears_row_when_channel_gone(db_path, monkeypatch):
    _patch_fetch(monkeypatch)
    bot = FakeBot(db_path, None)
    _add_post(db_path)
    run(singles_cog.refresh_singles_posts(bot))
    assert run(db.list_singles_posts(db_path)) == []


def test_refresh_failed_fetch_keeps_old_board(db_path, monkeypatch):
    async def boom(week):
        raise ValueError("no Strokeplay table found")

    monkeypatch.setattr(singles_cog, "fetch_board_groups", boom)
    message = FakeMessage(55)
    channel = FakeChannel(44, message=message)
    bot = FakeBot(db_path, channel)
    _add_post(db_path)
    run(singles_cog.refresh_singles_posts(bot))  # no raise
    assert message.edits == []
    assert channel.sent == []
    # The tracked post survives for the next tick.
    assert run(db.list_singles_posts(db_path)) == [(1, 44, 55, "stale", 3)]


def test_refresh_with_no_posts_is_a_noop(db_path, monkeypatch):
    async def boom(week):
        raise AssertionError("must not fetch when nothing is posted")

    monkeypatch.setattr(singles_cog, "fetch_board_groups", boom)
    bot = FakeBot(db_path, FakeChannel(44))
    run(singles_cog.refresh_singles_posts(bot))  # no raise


# --- persistence + command surface ---


def test_db_posts_roundtrip(db_path):
    _add_post(db_path, render_hash="a")
    run(
        db.update_singles_render_hash(
            db_path, guild_id=1, channel_id=44, message_id=55,
            render_hash="b",
        )
    )
    assert run(db.list_singles_posts(db_path)) == [(1, 44, 55, "b", 3)]
    run(
        db.remove_singles_post(
            db_path, guild_id=1, channel_id=44, message_id=55
        )
    )
    assert run(db.list_singles_posts(db_path)) == []


def test_command_descriptions_within_discord_cap():
    for cmd in (
        singles_cog.SinglesCog.post_singles_board,
        singles_cog.SinglesCog.reset_singles_board,
    ):
        assert len(cmd.description) <= 100, cmd.name
    assert singles_cog.SinglesCog.post_singles_board.name == (
        "post-singles-board"
    )
    assert singles_cog.SinglesCog.reset_singles_board.name == (
        "reset-singles-board"
    )


def test_post_content_and_filename_per_week():
    assert singles_cog.post_content(3) == (
        "**GGA Teams League · Week 3 — Te Arai North · Singles (Round 2)**"
    )
    assert singles_cog.graphic_filename(3) == (
        "gga-teams-league-week3-singles.png"
    )
