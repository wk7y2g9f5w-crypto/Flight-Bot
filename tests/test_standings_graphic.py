"""Season standings board — same theme as the Week 1 leaderboard."""
from src import standings_graphic as standings
from src.leaderboard_graphic import MATCHUPS, MATCHUPS_WEEK2

ROWS = [
    ("1", "Vikings", "-14", "-", "-14"),
    ("T2", "Bears", "-12", "-", "-12"),
    ("T2", "Raiders", "-12", "-", "-12"),
    ("4", "Packers", "-11", "-", "-11"),
    ("5", "Colts", "-10", "-", "-10"),
    ("6", "Browns", "-8", "-", "-8"),
    ("7", "Ravens", "-7", "-", "-7"),
    ("8", "Rams", "-5", "-", "-5"),
    ("-", "49ers", "-", "-", "-"),
    ("-", "Cowboys", "-", "-", "-"),
    ("-", "Bills", "-", "-", "-"),
    ("-", "Dolphins", "-", "-", "-"),
]


def _by_name():
    return {name: (r1, r2, tot) for _, name, r1, r2, tot in ROWS}


def test_render_returns_png():
    png = standings.render_standings(ROWS)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"


def test_render_is_deterministic():
    assert standings.render_standings(ROWS) == standings.render_standings(ROWS)


def test_render_accepts_records_and_streaks():
    png = standings.render_standings(
        ROWS,
        records={"Vikings": "1-0", "Bears": "1-0"},
        streaks={"Vikings": "W1", "Bears": "W1"},
    )
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    assert png != standings.render_standings(ROWS)


def test_divisions_cover_all_twelve_teams():
    teams = [team for _, division_teams in standings.DIVISIONS
             for team in division_teams]
    assert len(teams) == 12
    assert sorted(t[0] for t in teams) == sorted(
        name for _, name, _, _, _ in ROWS
    )
    assert [len(division_teams) for _, division_teams in standings.DIVISIONS] == [3, 3, 3, 3]


def test_division_sorts_by_total_low_first():
    by_name = _by_name()
    gnc_north = standings.DIVISIONS[0][1]
    assert [t[0] for t in standings._sorted_division(
        gnc_north, by_name, {}
    )] == [
        "Vikings", "Bears", "Packers",
    ]
    # Unposted totals sit at the bottom, in listed order.
    gnc_west = standings.DIVISIONS[2][1]
    assert [t[0] for t in standings._sorted_division(
        gnc_west, by_name, {}
    )] == [
        "Rams", "Cowboys", "49ers",
    ]


def test_division_sorts_wins_before_total():
    by_name = _by_name()
    # Packers (-11) beat Vikings (-14) on W-L even though the
    # Vikings' total is lower.
    gnc_north = standings.DIVISIONS[0][1]
    records = {"Packers": "1-0", "Vikings": "0-1", "Bears": "0-1"}
    assert [t[0] for t in standings._sorted_division(
        gnc_north, by_name, records
    )] == [
        "Packers", "Vikings", "Bears",
    ]


WEEK1_TOTALS = {
    "Vikings": "E",
    "Bears": "-14",
    "Raiders": "+12",
    "Packers": "-5",
    "Colts": "-12",
    "49ers": "-6",
    "Cowboys": "-16",
    "Bills": "+6",
    "Browns": "-3",
    "Ravens": "-6",
    "Rams": "+6",
    "Dolphins": "-1",
}


def test_records_from_matchups_week1():
    # Cayden 2026-12-04: each scoreboard matchup card is one game,
    # better (lower) total wins — 6 winners, 6 losers.
    records, streaks = standings.records_from_matchups(WEEK1_TOTALS)
    winners = {"Bears", "Cowboys", "Packers", "49ers", "Ravens", "Colts"}
    losers = {"Browns", "Vikings", "Bills", "Dolphins", "Rams", "Raiders"}
    assert {t for t, r in records.items() if r == "1-0-0"} == winners
    assert {t for t, r in records.items() if r == "0-1-0"} == losers
    assert all(streaks[t] == "W1" for t in winners)
    assert all(streaks[t] == "L1" for t in losers)


def test_records_from_matchups_tie():
    # An equal total ties: both teams take a tie, no winner or loser.
    totals = dict(WEEK1_TOTALS, Bears="-3", Browns="-3")
    records, streaks = standings.records_from_matchups(totals)
    assert records["Bears"] == "0-0-1"
    assert records["Browns"] == "0-0-1"
    assert streaks["Bears"] == "T1"
    assert streaks["Browns"] == "T1"
    # The other five matchups are unaffected.
    assert records["Cowboys"] == "1-0-0"
    assert records["Raiders"] == "0-1-0"


def test_records_from_matchups_skips_unposted():
    # A matchup with an unposted total is undecided — neither team
    # gets a record for the week.
    totals = dict(WEEK1_TOTALS, Bears=None)
    records, streaks = standings.records_from_matchups(totals)
    assert "Bears" not in records
    assert "Browns" not in records
    assert "Bears" not in streaks
    assert records["Cowboys"] == "1-0-0"


def test_ties_count_parses():
    assert standings._ties("1-0-1") == 1
    assert standings._ties("0-0-2") == 2
    assert standings._ties("1-0") == 0
    assert standings._ties("0-0") == 0
    assert standings._wins("1-0-1") == 1


def test_division_sorts_ties_after_wins():
    by_name = _by_name()
    # Same wins: the team with a tie ranks above the team without
    # one, even though its total is worse.
    gnc_north = standings.DIVISIONS[0][1]
    records = {"Bears": "1-0-1", "Packers": "1-0-0", "Vikings": "0-1-0"}
    assert [t[0] for t in standings._sorted_division(
        gnc_north, by_name, records
    )] == [
        "Bears", "Packers", "Vikings",
    ]


def test_render_accepts_wlt_records():
    records, streaks = standings.records_from_matchups(WEEK1_TOTALS)
    png = standings.render_standings(ROWS, records, streaks)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    assert png != standings.render_standings(ROWS)


# Week 2 final at Cliffs, checked live 2026-12-11. Cayden ruled
# Hulk0331's posted +10 counts for the Cowboys, making them -26
# rather than the bot roster's incomplete -36.
WEEK2_TOTALS = {
    "Vikings": "-24",
    "Bears": "-10",
    "Raiders": "-22",
    "Packers": "-12",
    "Colts": "-27",
    "49ers": "-18",
    "Cowboys": "-26",
    "Bills": "-17",
    "Browns": "-17",
    "Ravens": "-7",
    "Rams": "-6",
    "Dolphins": "-29",
}

SEASON_TOTALS_AFTER_WEEK2 = {
    "Vikings": "-24",
    "Bears": "-24",
    "Raiders": "-10",
    "Packers": "-17",
    "Colts": "-39",
    "49ers": "-24",
    "Cowboys": "-42",
    "Bills": "-11",
    "Browns": "-20",
    "Ravens": "-13",
    "Rams": "E",
    "Dolphins": "-30",
}


def test_season_records_after_week2():
    records, streaks = standings.season_records([
        (WEEK1_TOTALS, MATCHUPS),
        (WEEK2_TOTALS, MATCHUPS_WEEK2),
    ])
    assert records == {
        "Bears": "1-1-0",
        "Vikings": "1-1-0",
        "Packers": "1-1-0",
        "Browns": "0-2-0",
        "Ravens": "1-1-0",
        "Colts": "2-0-0",
        "Cowboys": "1-1-0",
        "49ers": "2-0-0",
        "Rams": "0-2-0",
        "Bills": "1-1-0",
        "Dolphins": "1-1-0",
        "Raiders": "1-1-0",
    }
    assert streaks == {
        "Bears": "L1",
        "Vikings": "W1",
        "Packers": "L1",
        "Browns": "L2",
        "Ravens": "L1",
        "Colts": "W2",
        "Cowboys": "L1",
        "49ers": "W2",
        "Rams": "L2",
        "Bills": "W1",
        "Dolphins": "W1",
        "Raiders": "W1",
    }


def test_week2_division_order_uses_season_totals():
    records, _ = standings.season_records([
        (WEEK1_TOTALS, MATCHUPS),
        (WEEK2_TOTALS, MATCHUPS_WEEK2),
    ])
    by_name = {
        team: ("-", "-", total)
        for team, total in SEASON_TOTALS_AFTER_WEEK2.items()
    }
    ordered = {
        division: [
            team[0]
            for team in standings._sorted_division(teams, by_name, records)
        ]
        for division, teams in standings.DIVISIONS
    }
    assert ordered == {
        # Bears and Vikings are both 1-1 at -24; listed order breaks
        # the exact tie behind the scenes.
        "GNC NORTH": ["Bears", "Vikings", "Packers"],
        "GAC NORTH": ["Colts", "Ravens", "Browns"],
        "GNC WEST": ["49ers", "Cowboys", "Rams"],
        "GAC EAST": ["Dolphins", "Bills", "Raiders"],
    }


def test_render_accepts_later_week_subline():
    rows = [
        ("", team, "-", "-", total)
        for team, total in SEASON_TOTALS_AFTER_WEEK2.items()
    ]
    records, streaks = standings.season_records([
        (WEEK1_TOTALS, MATCHUPS),
        (WEEK2_TOTALS, MATCHUPS_WEEK2),
    ])
    png = standings.render_standings(
        rows, records, streaks, subline="WEEK 2 · CLIFFS · FINAL"
    )
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    assert png != standings.render_standings(rows, records, streaks)
