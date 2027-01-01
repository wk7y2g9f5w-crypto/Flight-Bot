"""Live season standings board (/post-standings-board).

Cayden, 2026-12-18: the standings board becomes a live board that
auto-updates when both teams in a pairing have finished their
game. Records come from the same final_matchup_totals +
season_records logic the Teams Live Scoreboard uses, so with
Week 3's Cowboys singles still incomplete, the Cowboys-Bills
matchup does not move either team's record while the other five
pairings do.
"""
import asyncio

import pytest

from src import db
from src.cogs import leaderboard as leaderboard_cog
from src.cogs import standings as standings_cog
from tests.test_standings_graphic import WEEK1_TOTALS, WEEK2_TOTALS

run = asyncio.run

# Week 3 with five pairings final and Cowboys-Bills not: the
# Cowboys have only 2 of 3 singles in, so that matchup is not
# final even though the Bills are fully posted.
WEEK3_TOTALS = {
    "Bears": "-20", "Rams": "-14",
    "Vikings": "-22", "Raiders": "-9",
    "Packers": "-15", "Ravens": "-10",
    "49ers": "-18", "Browns": "-18",
    "Cowboys": "-11", "Bills": "-17",
    "Dolphins": "-25", "Colts": "-20",
}

AFTER_WEEK2 = {
    "Bears": "1-1-0", "Vikings": "1-1-0", "Packers": "1-1-0",
    "Browns": "0-2-0", "Ravens": "1-1-0", "Colts": "2-0-0",
    "Cowboys": "1-1-0", "49ers": "2-0-0", "Rams": "0-2-0",
    "Bills": "1-1-0", "Dolphins": "1-1-0", "Raiders": "1-1-0",
}

AFTER_WEEK3_FIVE_FINAL = dict(
    AFTER_WEEK2,
    Bears="2-1-0", Rams="0-3-0",
    Vikings="2-1-0", Raiders="1-2-0",
    Packers="2-1-0", Ravens="1-2-0",
    **{"49ers": "2-0-1", "Browns": "0-2-1"},
    Dolphins="2-1-0", Colts="2-1-0",
)


def _rows(totals, partial=()):
    """Scoreboard rows for a week: scrambles in, R2 posted in full
    except for the teams named in partial (2 of 3 singles in)."""
    return [
        (
            team, "-10", "-5", total,
            (2, 3) if team in partial else (3, 3), 0,
        )
        for team, total in totals.items()
    ]


def _patch_weeks(
    monkeypatch,
    week3_partial=("Cowboys",),
    week4_final=False,
    week5_final=False,
    week6_final=False,
):
    by_week = {
        1: _rows(WEEK1_TOTALS),
        2: _rows(WEEK2_TOTALS),
        3: _rows(WEEK3_TOTALS, partial=week3_partial),
        # Week 4 (Tobacco Road) has not started: every score
        # unposted, so no Week 4 matchup is final and no record
        # moves for it — unless week4_final asks for a fully
        # posted Week 4 instead.
        4: _rows(WEEK3_TOTALS) if week4_final else [
            (team, None, None, None, (0, 3), 0) for team in WEEK1_TOTALS
        ],
        # Week 5 (Alpine) has not started either, on the same
        # terms as Week 4.
        5: _rows(WEEK3_TOTALS) if week5_final else [
            (team, None, None, None, (0, 3), 0) for team in WEEK1_TOTALS
        ],
        # Week 6 (Buffalo Ridge) has not started either, on the
        # same terms as Week 5.
        6: _rows(WEEK3_TOTALS) if week6_final else [
            (team, None, None, None, (0, 3), 0) for team in WEEK1_TOTALS
        ],
    }

    async def fake_fetch(week=1):
        return by_week[week]

    monkeypatch.setattr(leaderboard_cog, "fetch_standings", fake_fetch)


@pytest.fixture()
def db_path(tmp_path):
    path = str(tmp_path / "standings.db")
    run(db.init_db(path))
    return path


# --- standings state: the final-only gate ---


def test_week3_records_move_only_for_final_pairings(monkeypatch):
    _patch_weeks(monkeypatch)
    records, streaks, totals, latest, latest_final = run(
        standings_cog.fetch_season_standings()
    )
    # Week 6 is configured but unplayed, so it is the latest week
    # and nothing in it is final yet.
    assert latest == 6
    assert latest_final is False
    # The five final pairings moved, including the 49ers-Browns tie.
    assert records == AFTER_WEEK3_FIVE_FINAL
    # Cowboys and Bills did not move for Week 3.
    assert records["Cowboys"] == AFTER_WEEK2["Cowboys"]
    assert records["Bills"] == AFTER_WEEK2["Bills"]
    assert streaks["Cowboys"] == "L1"
    assert streaks["Bills"] == "W1"
    # Season totals behind the ordering also skip the open matchup.
    assert totals["Cowboys"] == "-42"  # Weeks 1+2 only
    assert totals["Bills"] == "-11"
    assert totals["Vikings"] == "-46"  # E + -24 + -22


def test_records_match_the_scoreboard_logic(monkeypatch):
    # Identical to what the live scoreboard computes for Week 3
    # (fetch_records over the same rows) — board and sheet agree.
    _patch_weeks(monkeypatch)
    records, *_ = run(standings_cog.fetch_season_standings())
    board = run(
        leaderboard_cog.fetch_records(3, _rows(WEEK3_TOTALS, ("Cowboys",)))
    )
    assert records == board


def test_tie_matchup_gives_both_teams_a_tie(monkeypatch):
    _patch_weeks(monkeypatch)
    records, streaks, *_ = run(standings_cog.fetch_season_standings())
    assert records["49ers"] == "2-0-1"
    assert records["Browns"] == "0-2-1"
    assert streaks["49ers"] == "T1"
    assert streaks["Browns"] == "T1"


def test_all_final_latest_week_flips_the_subline_state(monkeypatch):
    _patch_weeks(
        monkeypatch,
        week3_partial=(),
        week4_final=True,
        week5_final=True,
        week6_final=True,
    )
    *_, latest_final = run(standings_cog.fetch_season_standings())
    assert latest_final is True


def test_empty_board_state_is_all_zeroes(monkeypatch):
    async def fake_fetch(week=1):
        return [
            (team, None, None, None, (0, 3), 0) for team in WEEK1_TOTALS
        ]

    monkeypatch.setattr(leaderboard_cog, "fetch_standings", fake_fetch)
    records, streaks, totals, _, latest_final = run(
        standings_cog.fetch_season_standings()
    )
    assert set(records.values()) == {"0-0-0"}
    assert streaks == {}
    assert set(totals.values()) == {"-"}
    assert latest_final is False
    png, _ = standings_cog.render_graphic(
        (records, streaks, totals, 3, False)
    )
    assert png[:8] == b"\x89PNG\r\n\x1a\n"


def test_render_is_deterministic_and_hash_tracks_records(monkeypatch):
    _patch_weeks(monkeypatch)
    state = run(standings_cog.fetch_season_standings())
    png, digest = standings_cog.render_graphic(state)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    assert standings_cog.render_graphic(state) == (png, digest)
    changed = (dict(state[0], Bears="3-0-0"),) + state[1:]
    assert standings_cog.render_graphic(changed)[1] != digest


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


def _add_post(db_path, message_id=55, render_hash="stale"):
    run(
        db.add_standings_post(
            db_path, guild_id=1, channel_id=44,
            message_id=message_id, render_hash=render_hash,
        )
    )


def test_refresh_edits_when_render_changes(db_path, monkeypatch):
    _patch_weeks(monkeypatch)
    message = FakeMessage(55)
    channel = FakeChannel(44, message=message)
    bot = FakeBot(db_path, channel)
    _add_post(db_path)
    run(standings_cog.refresh_standings_posts(bot))
    assert len(message.edits) == 1
    edit = message.edits[0]
    assert edit["content"] == standings_cog.POST_CONTENT
    assert edit["attachments"][0].filename == standings_cog.GRAPHIC_FILENAME
    # The new hash is stored, so a second tick skips the edit.
    run(standings_cog.refresh_standings_posts(bot))
    assert len(message.edits) == 1


def test_refresh_skips_edit_when_render_unchanged(db_path, monkeypatch):
    _patch_weeks(monkeypatch)
    state = run(standings_cog.fetch_season_standings())
    _, render_hash = standings_cog.render_graphic(state)
    message = FakeMessage(55)
    channel = FakeChannel(44, message=message)
    bot = FakeBot(db_path, channel)
    _add_post(db_path, render_hash=render_hash)
    run(standings_cog.refresh_standings_posts(bot))
    assert message.edits == []
    assert channel.sent == []


def test_refresh_reposts_when_message_deleted(db_path, monkeypatch):
    _patch_weeks(monkeypatch)
    channel = FakeChannel(44, missing=True)
    bot = FakeBot(db_path, channel)
    _add_post(db_path)
    run(standings_cog.refresh_standings_posts(bot))
    assert len(channel.sent) == 1
    assert channel.sent[0]["content"] == standings_cog.POST_CONTENT
    assert channel.sent[0]["file"].filename == standings_cog.GRAPHIC_FILENAME
    posts = run(db.list_standings_posts(db_path))
    assert len(posts) == 1
    assert posts[0][2] == channel.sent[0]["message"].id
    assert posts[0][3] != "stale"


def test_refresh_clears_row_when_channel_gone(db_path, monkeypatch):
    _patch_weeks(monkeypatch)
    bot = FakeBot(db_path, None)
    _add_post(db_path)
    run(standings_cog.refresh_standings_posts(bot))
    assert run(db.list_standings_posts(db_path)) == []


def test_refresh_failed_fetch_keeps_old_board(db_path, monkeypatch):
    async def boom(week=1):
        raise ValueError("no Round 1 Scramble table found")

    monkeypatch.setattr(leaderboard_cog, "fetch_standings", boom)
    message = FakeMessage(55)
    channel = FakeChannel(44, message=message)
    bot = FakeBot(db_path, channel)
    _add_post(db_path)
    run(standings_cog.refresh_standings_posts(bot))  # no raise
    assert message.edits == []
    assert channel.sent == []
    # The tracked post survives for the next tick.
    assert run(db.list_standings_posts(db_path)) == [(1, 44, 55, "stale")]


def test_refresh_with_no_posts_is_a_noop(db_path, monkeypatch):
    async def boom(week=1):
        raise AssertionError("must not fetch when nothing is posted")

    monkeypatch.setattr(leaderboard_cog, "fetch_standings", boom)
    bot = FakeBot(db_path, FakeChannel(44))
    run(standings_cog.refresh_standings_posts(bot))  # no raise


# --- persistence + command surface ---


def test_db_posts_roundtrip(db_path):
    _add_post(db_path, render_hash="a")
    run(
        db.update_standings_render_hash(
            db_path, guild_id=1, channel_id=44, message_id=55,
            render_hash="b",
        )
    )
    assert run(db.list_standings_posts(db_path)) == [(1, 44, 55, "b")]
    run(
        db.remove_standings_post(
            db_path, guild_id=1, channel_id=44, message_id=55
        )
    )
    assert run(db.list_standings_posts(db_path)) == []


def test_command_descriptions_within_discord_cap():
    for cmd in (
        standings_cog.StandingsCog.post_standings_board,
        standings_cog.StandingsCog.reset_standings_board,
    ):
        assert len(cmd.description) <= 100, cmd.name
    assert standings_cog.StandingsCog.post_standings_board.name == (
        "post-standings-board"
    )
    assert standings_cog.StandingsCog.reset_standings_board.name == (
        "reset-standings-board"
    )
