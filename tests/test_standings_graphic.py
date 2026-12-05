"""Season standings board — same theme as the Week 1 leaderboard."""
from src import standings_graphic as standings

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
