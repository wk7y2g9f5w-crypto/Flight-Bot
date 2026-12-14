"""W-L-T records under team names on the live Teams scoreboard.

Cayden, 2026-12-14: the current record from the standings sheet,
right under each team name. Records come from the standings logic
itself (season_records over FINAL matchups only), so a live game
shows the record a team entered the week with and the record moves
only when its matchup goes final.
"""
import asyncio

from src import leaderboard_graphic, standings_graphic
from src.cogs import leaderboard as cog
from tests.test_standings_graphic import WEEK1_TOTALS, WEEK2_TOTALS

AFTER_WEEK2 = {
    "Bears": "1-1-0", "Vikings": "1-1-0", "Packers": "1-1-0",
    "Browns": "0-2-0", "Ravens": "1-1-0", "Colts": "2-0-0",
    "Cowboys": "1-1-0", "49ers": "2-0-0", "Rams": "0-2-0",
    "Bills": "1-1-0", "Dolphins": "1-1-0", "Raiders": "1-1-0",
}


def _rows(totals, posted=(3, 3)):
    """Scoreboard rows with the given totals, fully posted by default."""
    return [
        (team, "-10", "-5", total, posted, 0)
        for team, total in totals.items()
    ]


def _patch_weeks(monkeypatch, by_week):
    async def fake_fetch(week=1):
        return by_week[week]

    monkeypatch.setattr(cog, "fetch_standings", fake_fetch)


def test_final_matchup_totals_only_counts_final_cards():
    rows = _rows(WEEK1_TOTALS)
    # Bears-Browns still live: Bears only 2 of 3 posted in R2.
    rows = [
        (t, r1, r2, tot, (2, 3) if t == "Bears" else p, pen)
        for t, r1, r2, tot, p, pen in rows
    ]
    totals = standings_graphic.final_matchup_totals(
        rows, leaderboard_graphic.MATCHUPS
    )
    assert "Bears" not in totals and "Browns" not in totals
    assert totals["Cowboys"] == WEEK1_TOTALS["Cowboys"]
    assert len(totals) == 10


def test_penalty_closed_round_counts_as_final():
    rows = [
        (t, r1, r2, tot, (3, 3), 8 if t == "Bills" else 0)
        for t, r1, r2, tot, _p, _pen in _rows(WEEK1_TOTALS)
    ]
    totals = standings_graphic.final_matchup_totals(
        rows, leaderboard_graphic.MATCHUPS
    )
    assert totals["Bills"] == WEEK1_TOTALS["Bills"]


def test_week3_live_records_are_the_standings_sheet_records(monkeypatch):
    _patch_weeks(monkeypatch, {1: _rows(WEEK1_TOTALS), 2: _rows(WEEK2_TOTALS)})
    # Week 3 in progress: scrambles in, nobody posted R2.
    live = [
        (team, "-12", None, "-12", (0, 3), 0) for team in WEEK1_TOTALS
    ]
    records = asyncio.run(cog.fetch_records(3, live))
    assert records == AFTER_WEEK2
    # And identical to what the standings sheet computes directly.
    sheet, _ = standings_graphic.season_records([
        (WEEK1_TOTALS, leaderboard_graphic.MATCHUPS),
        (WEEK2_TOTALS, leaderboard_graphic.MATCHUPS_WEEK2),
    ])
    assert records == sheet


def test_record_moves_only_when_the_matchup_goes_final(monkeypatch):
    _patch_weeks(monkeypatch, {1: _rows(WEEK1_TOTALS), 2: _rows(WEEK2_TOTALS)})
    # Week 3 Bears-Rams final (Bears win); everything else live.
    rows = []
    for team in WEEK1_TOTALS:
        if team in ("Bears", "Rams"):
            rows.append((team, "-12", "-8" if team == "Bears" else "-2",
                         "-20" if team == "Bears" else "-14", (3, 3), 0))
        else:
            rows.append((team, "-12", None, "-12", (0, 3), 0))
    records = asyncio.run(cog.fetch_records(3, rows))
    assert records["Bears"] == "2-1-0"
    assert records["Rams"] == "0-3-0"
    # Nobody else moved.
    for team, record in AFTER_WEEK2.items():
        if team not in ("Bears", "Rams"):
            assert records[team] == record


def test_week1_starts_at_zero_and_ties_show(monkeypatch):
    live = [(team, None, None, None, (0, 3), 0) for team in WEEK1_TOTALS]
    records = asyncio.run(cog.fetch_records(1, live))
    assert set(records.values()) == {"0-0-0"}
    tied = _rows(dict(WEEK1_TOTALS, Bears="-3", Browns="-3"))
    records = asyncio.run(cog.fetch_records(1, tied))
    assert records["Bears"] == "0-0-1"
    assert records["Browns"] == "0-0-1"


def test_render_shows_records_and_hash_tracks_them():
    rows = [(team, "-12", None, "-12", (0, 3), 0) for team in WEEK1_TOTALS]
    png, digest = cog.render_graphic(rows, week=3, records=AFTER_WEEK2)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    # Deterministic: same scores + records, same bytes and hash.
    assert cog.render_graphic(rows, week=3, records=AFTER_WEEK2) == (png, digest)
    # Records are actually drawn: no records, and one changed record,
    # both render (and hash) differently.
    assert cog.render_graphic(rows, week=3)[1] != digest
    changed = dict(AFTER_WEEK2, Bears="2-1-0", Rams="0-3-0")
    assert cog.render_graphic(rows, week=3, records=changed)[1] != digest
    # A team missing from the map falls back to 0-0-0, no crash.
    partial = {k: v for k, v in AFTER_WEEK2.items() if k != "Colts"}
    assert cog.render_graphic(rows, week=3, records=partial)[0][:8] == (
        b"\x89PNG\r\n\x1a\n"
    )
