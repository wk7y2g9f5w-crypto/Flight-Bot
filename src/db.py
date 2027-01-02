"""Async SQLite storage for GGA member profiles.

All queries are parameterized (``?`` placeholders) — no f-string SQL.
Each function opens its own short-lived connection, which is fine at the
scale of a Discord community bot.
"""
from datetime import datetime, timezone as dt_timezone

import aiosqlite

SCHEMA = """
CREATE TABLE IF NOT EXISTS member_profiles(
  discord_id INTEGER PRIMARY KEY,
  display_name TEXT NOT NULL,
  first_name TEXT NOT NULL DEFAULT '',
  golfplus_username TEXT NOT NULL DEFAULT '',
  timezone TEXT NOT NULL DEFAULT '',
  available_time TEXT NOT NULL DEFAULT '',
  avail_days TEXT NOT NULL DEFAULT '',
  avail_start_min INTEGER,
  avail_end_min INTEGER,
  handicap REAL,
  preferred_tour TEXT NOT NULL DEFAULT 'Both'
    CHECK(preferred_tour IN ('ProTour', 'Accessible', 'Both')),
  updated_at TEXT NOT NULL
);

-- Team League registrations: same shape as a profile, kept in its own
-- table so the crew can count exactly who signed up for the team
-- league. No timezone column — windows are Eastern Time from the start.
-- No tour column either — team registration does not ask for one.
CREATE TABLE IF NOT EXISTS team_registrations(
  discord_id INTEGER PRIMARY KEY,
  display_name TEXT NOT NULL,
  golfplus_username TEXT NOT NULL DEFAULT '',
  available_time TEXT NOT NULL DEFAULT '',
  avail_days TEXT NOT NULL DEFAULT '',
  avail_start_min INTEGER,
  avail_end_min INTEGER,
  handicap REAL,
  updated_at TEXT NOT NULL
);

-- Posted public rosters: where /post-roster put the Golf+ username
-- list, so it can be edited in place when players register or
-- unregister (live updating). One row per posted message.
CREATE TABLE IF NOT EXISTS roster_posts(
  guild_id INTEGER NOT NULL,
  channel_id INTEGER NOT NULL,
  message_id INTEGER NOT NULL,
  PRIMARY KEY (guild_id, channel_id, message_id)
);

-- Posted Squabbit leaderboards: where /post-leaderboard put the Week 1
-- team standings, so the 4-hour refresh loop can edit them in place.
-- One row per posted message. render_hash is the SHA-256 of the PNG
-- last attached, so a refresh that renders identical bytes skips the
-- edit instead of re-posting the same image. week is 1 or 2: each
-- week has its own live copy per channel.
CREATE TABLE IF NOT EXISTS leaderboard_posts(
  guild_id INTEGER NOT NULL,
  channel_id INTEGER NOT NULL,
  message_id INTEGER NOT NULL,
  render_hash TEXT NOT NULL DEFAULT '',
  week INTEGER NOT NULL DEFAULT 1,
  PRIMARY KEY (guild_id, channel_id, message_id)
);

-- Posted FedEx Cup leaderboards: where /post-fedex-leaderboard put
-- the GGAA Season 2 Top 20, so the 15-minute refresh loop can edit
-- them in place. One row per posted message. render_hash is the
-- SHA-256 of the PNG last attached, so a refresh that renders
-- identical bytes skips the edit instead of re-posting the same image.
CREATE TABLE IF NOT EXISTS fedex_posts(
  guild_id INTEGER NOT NULL,
  channel_id INTEGER NOT NULL,
  message_id INTEGER NOT NULL,
  render_hash TEXT NOT NULL DEFAULT '',
  PRIMARY KEY (guild_id, channel_id, message_id)
);

-- One row per posted Players Championship Top 20 graphic.
-- SHA-256 of the PNG last attached, so a refresh that renders
-- identical bytes skips the edit instead of re-posting the same image.
CREATE TABLE IF NOT EXISTS players_posts(
  guild_id INTEGER NOT NULL,
  channel_id INTEGER NOT NULL,
  message_id INTEGER NOT NULL,
  render_hash TEXT NOT NULL DEFAULT '',
  PRIMARY KEY (guild_id, channel_id, message_id)
);

-- One row per posted Masters @ Muirfield Top 20 graphic, same
-- shape and render-hash rule as players_posts.
CREATE TABLE IF NOT EXISTS masters_posts(
  guild_id INTEGER NOT NULL,
  channel_id INTEGER NOT NULL,
  message_id INTEGER NOT NULL,
  render_hash TEXT NOT NULL DEFAULT '',
  PRIMARY KEY (guild_id, channel_id, message_id)
);

-- One row per posted Spyglass Open Top 20 graphic, same shape
-- and render-hash rule as masters_posts.
CREATE TABLE IF NOT EXISTS spyglass_posts(
  guild_id INTEGER NOT NULL,
  channel_id INTEGER NOT NULL,
  message_id INTEGER NOT NULL,
  render_hash TEXT NOT NULL DEFAULT '',
  PRIMARY KEY (guild_id, channel_id, message_id)
);

-- One row per posted season standings board graphic, same shape
-- and render-hash rule as masters_posts.
CREATE TABLE IF NOT EXISTS standings_posts(
  guild_id INTEGER NOT NULL,
  channel_id INTEGER NOT NULL,
  message_id INTEGER NOT NULL,
  render_hash TEXT NOT NULL DEFAULT '',
  PRIMARY KEY (guild_id, channel_id, message_id)
);

-- One row per posted Singles (Round 2) board graphic, same shape
-- and render-hash rule as leaderboard_posts, week included — each
-- week has its own live copy per channel.
CREATE TABLE IF NOT EXISTS singles_posts(
  guild_id INTEGER NOT NULL,
  channel_id INTEGER NOT NULL,
  message_id INTEGER NOT NULL,
  render_hash TEXT NOT NULL DEFAULT '',
  week INTEGER NOT NULL DEFAULT 1,
  PRIMARY KEY (guild_id, channel_id, message_id)
);
"""


async def init_db(path: str) -> None:
    """Create the tables if they do not exist yet."""
    async with aiosqlite.connect(path) as conn:
        await conn.executescript(SCHEMA)
        # Databases created before the Golf+ username field existed get
        # the column added instead of being rebuilt.
        async with conn.execute("PRAGMA table_info(member_profiles)") as cur:
            columns = {row[1] for row in await cur.fetchall()}
        if "golfplus_username" not in columns:
            await conn.execute(
                "ALTER TABLE member_profiles "
                "ADD COLUMN golfplus_username TEXT NOT NULL DEFAULT ''"
            )
        # Databases created before the First Name field existed get
        # the column added instead of being rebuilt; existing profiles
        # keep an empty first name until the member re-saves.
        if "first_name" not in columns:
            await conn.execute(
                "ALTER TABLE member_profiles "
                "ADD COLUMN first_name TEXT NOT NULL DEFAULT ''"
            )
        # Databases created before structured playing times existed get
        # the new columns added instead of being rebuilt. Old profiles
        # keep their free-text available_time; the new columns are NULL
        # for them until the member re-saves.
        for column, ddl in (
            ("avail_days", "TEXT NOT NULL DEFAULT ''"),
            ("avail_start_min", "INTEGER"),
            ("avail_end_min", "INTEGER"),
        ):
            if column not in columns:
                await conn.execute(
                    f"ALTER TABLE member_profiles ADD COLUMN {column} {ddl}"
                )
        # Leaderboard posts created before Week 2 existed get the
        # week column added instead of being rebuilt; old rows are
        # Week 1 posts.
        async with conn.execute(
            "PRAGMA table_info(leaderboard_posts)"
        ) as cur:
            lb_columns = {row[1] for row in await cur.fetchall()}
        if "week" not in lb_columns:
            await conn.execute(
                "ALTER TABLE leaderboard_posts "
                "ADD COLUMN week INTEGER NOT NULL DEFAULT 1"
            )
        # Team registrations no longer collect a tour (removed
        # 2026-11-17). Databases created while the column existed get
        # the table rebuilt without it, keeping every row — a plain
        # DROP COLUMN cannot be used because the column is named in a
        # CHECK constraint.
        async with conn.execute(
            "PRAGMA table_info(team_registrations)"
        ) as cur:
            team_columns = {row[1] for row in await cur.fetchall()}
        if "preferred_tour" in team_columns:
            await conn.execute(
                "ALTER TABLE team_registrations "
                "RENAME TO team_registrations_old"
            )
            await conn.execute(
                """CREATE TABLE team_registrations(
                  discord_id INTEGER PRIMARY KEY,
                  display_name TEXT NOT NULL,
                  golfplus_username TEXT NOT NULL DEFAULT '',
                  available_time TEXT NOT NULL DEFAULT '',
                  avail_days TEXT NOT NULL DEFAULT '',
                  avail_start_min INTEGER,
                  avail_end_min INTEGER,
                  handicap REAL,
                  updated_at TEXT NOT NULL
                )"""
            )
            await conn.execute(
                """INSERT INTO team_registrations
                     (discord_id, display_name, golfplus_username,
                      available_time, avail_days, avail_start_min,
                      avail_end_min, handicap, updated_at)
                   SELECT discord_id, display_name, golfplus_username,
                      available_time, avail_days, avail_start_min,
                      avail_end_min, handicap, updated_at
                   FROM team_registrations_old"""
            )
            await conn.execute("DROP TABLE team_registrations_old")
        await conn.commit()


def _row_to_profile(row: aiosqlite.Row) -> dict:
    return {
        "discord_id": row["discord_id"],
        "display_name": row["display_name"],
        "first_name": row["first_name"],
        "golfplus_username": row["golfplus_username"],
        "timezone": row["timezone"],
        "available_time": row["available_time"],
        "avail_days": row["avail_days"],
        "avail_start_min": row["avail_start_min"],
        "avail_end_min": row["avail_end_min"],
        "handicap": row["handicap"],
        "preferred_tour": row["preferred_tour"],
        "updated_at": row["updated_at"],
    }


async def upsert_profile(
    path: str,
    *,
    discord_id: int,
    display_name: str,
    timezone: str,
    available_time: str,
    handicap,
    preferred_tour: str,
    golfplus_username: str = "",
    first_name: str = "",
    avail_days: str = "",
    avail_start_min=None,
    avail_end_min=None,
) -> None:
    """Insert a profile, or replace the stored values if one already exists.

    ``available_time`` is the display string (the Eastern Time window
    for new saves, the member's own words for old ones).
    ``avail_days`` / ``avail_start_min`` / ``avail_end_min`` hold the
    structured window in Eastern Time; they are None/empty for profiles
    saved before structured times existed. ``timezone`` is legacy: it
    holds the zone a pre-removal profile was saved in (used once to
    convert its window to Eastern); new saves store "".
    """
    now = datetime.now(dt_timezone.utc).isoformat()
    async with aiosqlite.connect(path) as conn:
        await conn.execute(
            """INSERT INTO member_profiles
                 (discord_id, display_name, first_name, golfplus_username,
                  timezone, available_time, avail_days, avail_start_min,
                  avail_end_min, handicap, preferred_tour, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(discord_id) DO UPDATE SET
                 display_name = excluded.display_name,
                 first_name = excluded.first_name,
                 golfplus_username = excluded.golfplus_username,
                 timezone = excluded.timezone,
                 available_time = excluded.available_time,
                 avail_days = excluded.avail_days,
                 avail_start_min = excluded.avail_start_min,
                 avail_end_min = excluded.avail_end_min,
                 handicap = excluded.handicap,
                 preferred_tour = excluded.preferred_tour,
                 updated_at = excluded.updated_at""",
            (
                discord_id,
                display_name,
                first_name,
                golfplus_username,
                timezone,
                available_time,
                avail_days,
                avail_start_min,
                avail_end_min,
                handicap,
                preferred_tour,
                now,
            ),
        )
        await conn.commit()


async def get_profile(path: str, discord_id: int) -> dict | None:
    """Return one member's profile, or None if they have not set one."""
    async with aiosqlite.connect(path) as conn:
        conn.row_factory = aiosqlite.Row
        async with conn.execute(
            "SELECT * FROM member_profiles WHERE discord_id = ?",
            (discord_id,),
        ) as cur:
            row = await cur.fetchone()
    return _row_to_profile(row) if row else None


async def list_profiles(
    path: str,
    *,
    tour: str | None = None,
) -> list[dict]:
    """Return all profiles, optionally filtered by tour.
    Ordered by display name."""
    query = "SELECT * FROM member_profiles"
    clauses: list[str] = []
    params: list = []
    if tour:
        clauses.append("preferred_tour = ?")
        params.append(tour)
    if clauses:
        query += " WHERE " + " AND ".join(clauses)
    query += " ORDER BY display_name COLLATE NOCASE"
    async with aiosqlite.connect(path) as conn:
        conn.row_factory = aiosqlite.Row
        async with conn.execute(query, params) as cur:
            rows = await cur.fetchall()
    return [_row_to_profile(row) for row in rows]


async def delete_profile(path: str, discord_id: int) -> None:
    """Remove one member's profile, if one exists."""
    async with aiosqlite.connect(path) as conn:
        await conn.execute(
            "DELETE FROM member_profiles WHERE discord_id = ?",
            (discord_id,),
        )
        await conn.commit()


def _row_to_team_registration(row: aiosqlite.Row) -> dict:
    return {
        "discord_id": row["discord_id"],
        "display_name": row["display_name"],
        "golfplus_username": row["golfplus_username"],
        "available_time": row["available_time"],
        "avail_days": row["avail_days"],
        "avail_start_min": row["avail_start_min"],
        "avail_end_min": row["avail_end_min"],
        "handicap": row["handicap"],
        "updated_at": row["updated_at"],
    }


async def upsert_team_registration(
    path: str,
    *,
    discord_id: int,
    display_name: str,
    available_time: str,
    handicap,
    golfplus_username: str = "",
    avail_days: str = "",
    avail_start_min=None,
    avail_end_min=None,
) -> None:
    """Insert a team registration, or replace the stored values if one
    already exists. ``available_time`` is the Eastern Time display
    string; the structured window is in Eastern Time too. Registering
    for the team never touches the member's profile."""
    now = datetime.now(dt_timezone.utc).isoformat()
    async with aiosqlite.connect(path) as conn:
        await conn.execute(
            """INSERT INTO team_registrations
                 (discord_id, display_name, golfplus_username,
                  available_time, avail_days, avail_start_min, avail_end_min,
                  handicap, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(discord_id) DO UPDATE SET
                 display_name = excluded.display_name,
                 golfplus_username = excluded.golfplus_username,
                 available_time = excluded.available_time,
                 avail_days = excluded.avail_days,
                 avail_start_min = excluded.avail_start_min,
                 avail_end_min = excluded.avail_end_min,
                 handicap = excluded.handicap,
                 updated_at = excluded.updated_at""",
            (
                discord_id,
                display_name,
                golfplus_username,
                available_time,
                avail_days,
                avail_start_min,
                avail_end_min,
                handicap,
                now,
            ),
        )
        await conn.commit()


async def insert_team_registration_bare(
    path: str, *, discord_id: int, display_name: str
) -> bool:
    """Insert a bare team registration, if the member has none.

    Used by the Register for Team button: tapping it puts the member
    on the roster under their Discord name right away, whether or
    not they fill in the form. INSERT OR IGNORE means an existing
    registration is never overwritten — their details stay intact.
    Returns True if a row was inserted.
    """
    now = datetime.now(dt_timezone.utc).isoformat()
    async with aiosqlite.connect(path) as conn:
        cur = await conn.execute(
            """INSERT OR IGNORE INTO team_registrations
                 (discord_id, display_name, golfplus_username,
                  available_time, avail_days, avail_start_min,
                  avail_end_min, handicap, updated_at)
               VALUES (?, ?, '', '', '', NULL, NULL, NULL, ?)""",
            (discord_id, display_name, now),
        )
        await conn.commit()
    return cur.rowcount == 1


async def get_team_registration(path: str, discord_id: int) -> dict | None:
    """Return one member's team registration, or None."""
    async with aiosqlite.connect(path) as conn:
        conn.row_factory = aiosqlite.Row
        async with conn.execute(
            "SELECT * FROM team_registrations WHERE discord_id = ?",
            (discord_id,),
        ) as cur:
            row = await cur.fetchone()
    return _row_to_team_registration(row) if row else None


async def list_team_registrations(path: str) -> list[dict]:
    """Return all team registrations, ordered by display name."""
    query = "SELECT * FROM team_registrations ORDER BY display_name COLLATE NOCASE"
    async with aiosqlite.connect(path) as conn:
        conn.row_factory = aiosqlite.Row
        async with conn.execute(query) as cur:
            rows = await cur.fetchall()
    return [_row_to_team_registration(row) for row in rows]


async def delete_team_registration(path: str, discord_id: int) -> None:
    """Remove one member's team registration, if one exists."""
    async with aiosqlite.connect(path) as conn:
        await conn.execute(
            "DELETE FROM team_registrations WHERE discord_id = ?",
            (discord_id,),
        )
        await conn.commit()


async def add_roster_post(
    path: str, *, guild_id: int, channel_id: int, message_id: int
) -> None:
    """Record a posted public roster message for live updating."""
    async with aiosqlite.connect(path) as conn:
        await conn.execute(
            """INSERT OR IGNORE INTO roster_posts
                 (guild_id, channel_id, message_id)
               VALUES (?, ?, ?)""",
            (guild_id, channel_id, message_id),
        )
        await conn.commit()


async def list_roster_posts(path: str, guild_id: int) -> list[tuple[int, int]]:
    """Return (channel_id, message_id) for every posted roster in a guild."""
    async with aiosqlite.connect(path) as conn:
        async with conn.execute(
            "SELECT channel_id, message_id FROM roster_posts "
            "WHERE guild_id = ?",
            (guild_id,),
        ) as cur:
            rows = await cur.fetchall()
    return [(row[0], row[1]) for row in rows]


async def remove_roster_post(
    path: str, *, guild_id: int, channel_id: int, message_id: int
) -> None:
    """Forget one posted roster (its message is gone or uneditable)."""
    async with aiosqlite.connect(path) as conn:
        await conn.execute(
            """DELETE FROM roster_posts
               WHERE guild_id = ? AND channel_id = ? AND message_id = ?""",
            (guild_id, channel_id, message_id),
        )
        await conn.commit()


async def add_leaderboard_post(
    path: str,
    *,
    guild_id: int,
    channel_id: int,
    message_id: int,
    render_hash: str = "",
    week: int = 1,
) -> None:
    """Record a posted Squabbit leaderboard for the 4-hour refresh."""
    async with aiosqlite.connect(path) as conn:
        await conn.execute(
            """INSERT OR IGNORE INTO leaderboard_posts
                 (guild_id, channel_id, message_id, render_hash, week)
               VALUES (?, ?, ?, ?, ?)""",
            (guild_id, channel_id, message_id, render_hash, week),
        )
        await conn.commit()


async def list_leaderboard_posts(
    path: str,
) -> list[tuple[int, int, int, str, int]]:
    """Return (guild_id, channel_id, message_id, render_hash, week)
    for every posted leaderboard."""
    async with aiosqlite.connect(path) as conn:
        async with conn.execute(
            "SELECT guild_id, channel_id, message_id, render_hash, week "
            "FROM leaderboard_posts"
        ) as cur:
            rows = await cur.fetchall()
    return [(row[0], row[1], row[2], row[3], row[4]) for row in rows]


async def update_leaderboard_render_hash(
    path: str,
    *,
    guild_id: int,
    channel_id: int,
    message_id: int,
    render_hash: str,
) -> None:
    """Record the PNG hash now attached to a posted leaderboard."""
    async with aiosqlite.connect(path) as conn:
        await conn.execute(
            """UPDATE leaderboard_posts SET render_hash = ?
               WHERE guild_id = ? AND channel_id = ? AND message_id = ?""",
            (render_hash, guild_id, channel_id, message_id),
        )
        await conn.commit()


async def remove_leaderboard_post(
    path: str, *, guild_id: int, channel_id: int, message_id: int
) -> None:
    """Forget one posted leaderboard (its message is gone or uneditable)."""
    async with aiosqlite.connect(path) as conn:
        await conn.execute(
            """DELETE FROM leaderboard_posts
               WHERE guild_id = ? AND channel_id = ? AND message_id = ?""",
            (guild_id, channel_id, message_id),
        )
        await conn.commit()


async def add_fedex_post(
    path: str,
    *,
    guild_id: int,
    channel_id: int,
    message_id: int,
    render_hash: str = "",
) -> None:
    """Record a posted FedEx Cup leaderboard for the 15-minute refresh."""
    async with aiosqlite.connect(path) as conn:
        await conn.execute(
            """INSERT OR IGNORE INTO fedex_posts
                 (guild_id, channel_id, message_id, render_hash)
               VALUES (?, ?, ?, ?)""",
            (guild_id, channel_id, message_id, render_hash),
        )
        await conn.commit()


async def list_fedex_posts(
    path: str,
) -> list[tuple[int, int, int, str]]:
    """Return (guild_id, channel_id, message_id, render_hash) for every
    posted FedEx Cup leaderboard."""
    async with aiosqlite.connect(path) as conn:
        async with conn.execute(
            "SELECT guild_id, channel_id, message_id, render_hash "
            "FROM fedex_posts"
        ) as cur:
            rows = await cur.fetchall()
    return [(row[0], row[1], row[2], row[3]) for row in rows]


async def update_fedex_render_hash(
    path: str,
    *,
    guild_id: int,
    channel_id: int,
    message_id: int,
    render_hash: str,
) -> None:
    """Record the PNG hash now attached to a posted FedEx Cup leaderboard."""
    async with aiosqlite.connect(path) as conn:
        await conn.execute(
            """UPDATE fedex_posts SET render_hash = ?
               WHERE guild_id = ? AND channel_id = ? AND message_id = ?""",
            (render_hash, guild_id, channel_id, message_id),
        )
        await conn.commit()


async def remove_fedex_post(
    path: str, *, guild_id: int, channel_id: int, message_id: int
) -> None:
    """Forget one posted FedEx Cup leaderboard (its message is gone or
    uneditable)."""
    async with aiosqlite.connect(path) as conn:
        await conn.execute(
            """DELETE FROM fedex_posts
               WHERE guild_id = ? AND channel_id = ? AND message_id = ?""",
            (guild_id, channel_id, message_id),
        )
        await conn.commit()


async def add_players_post(
    path: str,
    *,
    guild_id: int,
    channel_id: int,
    message_id: int,
    render_hash: str = "",
) -> None:
    """Record a posted Players Championship Top 20 for the 15-minute
    refresh."""
    async with aiosqlite.connect(path) as conn:
        await conn.execute(
            """INSERT OR IGNORE INTO players_posts
                 (guild_id, channel_id, message_id, render_hash)
               VALUES (?, ?, ?, ?)""",
            (guild_id, channel_id, message_id, render_hash),
        )
        await conn.commit()


async def list_players_posts(
    path: str,
) -> list[tuple[int, int, int, str]]:
    """Return (guild_id, channel_id, message_id, render_hash) for every
    posted Players Championship Top 20."""
    async with aiosqlite.connect(path) as conn:
        async with conn.execute(
            "SELECT guild_id, channel_id, message_id, render_hash "
            "FROM players_posts"
        ) as cur:
            rows = await cur.fetchall()
    return [(row[0], row[1], row[2], row[3]) for row in rows]


async def update_players_render_hash(
    path: str,
    *,
    guild_id: int,
    channel_id: int,
    message_id: int,
    render_hash: str,
) -> None:
    """Record the PNG hash now attached to a posted Players Top 20."""
    async with aiosqlite.connect(path) as conn:
        await conn.execute(
            """UPDATE players_posts SET render_hash = ?
               WHERE guild_id = ? AND channel_id = ? AND message_id = ?""",
            (render_hash, guild_id, channel_id, message_id),
        )
        await conn.commit()


async def remove_players_post(
    path: str, *, guild_id: int, channel_id: int, message_id: int
) -> None:
    """Forget one posted Players Championship Top 20 (its message is
    gone or uneditable)."""
    async with aiosqlite.connect(path) as conn:
        await conn.execute(
            """DELETE FROM players_posts
               WHERE guild_id = ? AND channel_id = ? AND message_id = ?""",
            (guild_id, channel_id, message_id),
        )
        await conn.commit()


async def add_masters_post(
    path: str,
    *,
    guild_id: int,
    channel_id: int,
    message_id: int,
    render_hash: str = "",
) -> None:
    """Record a posted Masters Top 20 for the 15-minute refresh."""
    async with aiosqlite.connect(path) as conn:
        await conn.execute(
            """INSERT OR IGNORE INTO masters_posts
                 (guild_id, channel_id, message_id, render_hash)
               VALUES (?, ?, ?, ?)""",
            (guild_id, channel_id, message_id, render_hash),
        )
        await conn.commit()


async def list_masters_posts(
    path: str,
) -> list[tuple[int, int, int, str]]:
    """Return (guild_id, channel_id, message_id, render_hash) for
    every posted Masters Top 20."""
    async with aiosqlite.connect(path) as conn:
        async with conn.execute(
            "SELECT guild_id, channel_id, message_id, render_hash "
            "FROM masters_posts"
        ) as cur:
            rows = await cur.fetchall()
    return [(row[0], row[1], row[2], row[3]) for row in rows]


async def update_masters_render_hash(
    path: str,
    *,
    guild_id: int,
    channel_id: int,
    message_id: int,
    render_hash: str,
) -> None:
    """Record the PNG hash now attached to a posted Masters Top 20."""
    async with aiosqlite.connect(path) as conn:
        await conn.execute(
            """UPDATE masters_posts SET render_hash = ?
               WHERE guild_id = ? AND channel_id = ? AND message_id = ?""",
            (render_hash, guild_id, channel_id, message_id),
        )
        await conn.commit()


async def remove_masters_post(
    path: str, *, guild_id: int, channel_id: int, message_id: int
) -> None:
    """Forget one posted Masters Top 20."""
    async with aiosqlite.connect(path) as conn:
        await conn.execute(
            """DELETE FROM masters_posts
               WHERE guild_id = ? AND channel_id = ? AND message_id = ?""",
            (guild_id, channel_id, message_id),
        )
        await conn.commit()


async def add_spyglass_post(
    path: str,
    *,
    guild_id: int,
    channel_id: int,
    message_id: int,
    render_hash: str = "",
) -> None:
    """Record a posted Spyglass Open Top 20 for the 15-minute refresh."""
    async with aiosqlite.connect(path) as conn:
        await conn.execute(
            """INSERT OR IGNORE INTO spyglass_posts
                 (guild_id, channel_id, message_id, render_hash)
               VALUES (?, ?, ?, ?)""",
            (guild_id, channel_id, message_id, render_hash),
        )
        await conn.commit()


async def list_spyglass_posts(
    path: str,
) -> list[tuple[int, int, int, str]]:
    """Return (guild_id, channel_id, message_id, render_hash) for
    every posted Spyglass Open Top 20."""
    async with aiosqlite.connect(path) as conn:
        async with conn.execute(
            "SELECT guild_id, channel_id, message_id, render_hash "
            "FROM spyglass_posts"
        ) as cur:
            rows = await cur.fetchall()
    return [(row[0], row[1], row[2], row[3]) for row in rows]


async def update_spyglass_render_hash(
    path: str,
    *,
    guild_id: int,
    channel_id: int,
    message_id: int,
    render_hash: str,
) -> None:
    """Record the PNG hash now attached to a posted Spyglass Open Top 20."""
    async with aiosqlite.connect(path) as conn:
        await conn.execute(
            """UPDATE spyglass_posts SET render_hash = ?
               WHERE guild_id = ? AND channel_id = ? AND message_id = ?""",
            (render_hash, guild_id, channel_id, message_id),
        )
        await conn.commit()


async def remove_spyglass_post(
    path: str, *, guild_id: int, channel_id: int, message_id: int
) -> None:
    """Forget one posted Spyglass Open Top 20."""
    async with aiosqlite.connect(path) as conn:
        await conn.execute(
            """DELETE FROM spyglass_posts
               WHERE guild_id = ? AND channel_id = ? AND message_id = ?""",
            (guild_id, channel_id, message_id),
        )
        await conn.commit()


async def add_standings_post(
    path: str,
    *,
    guild_id: int,
    channel_id: int,
    message_id: int,
    render_hash: str = "",
) -> None:
    """Record a posted season standings board for the 15-minute
    refresh."""
    async with aiosqlite.connect(path) as conn:
        await conn.execute(
            """INSERT OR IGNORE INTO standings_posts
                 (guild_id, channel_id, message_id, render_hash)
               VALUES (?, ?, ?, ?)""",
            (guild_id, channel_id, message_id, render_hash),
        )
        await conn.commit()


async def list_standings_posts(
    path: str,
) -> list[tuple[int, int, int, str]]:
    """Return (guild_id, channel_id, message_id, render_hash) for
    every posted season standings board."""
    async with aiosqlite.connect(path) as conn:
        async with conn.execute(
            "SELECT guild_id, channel_id, message_id, render_hash "
            "FROM standings_posts"
        ) as cur:
            rows = await cur.fetchall()
    return [(row[0], row[1], row[2], row[3]) for row in rows]


async def update_standings_render_hash(
    path: str,
    *,
    guild_id: int,
    channel_id: int,
    message_id: int,
    render_hash: str,
) -> None:
    """Record the PNG hash now attached to a posted standings board."""
    async with aiosqlite.connect(path) as conn:
        await conn.execute(
            """UPDATE standings_posts SET render_hash = ?
               WHERE guild_id = ? AND channel_id = ? AND message_id = ?""",
            (render_hash, guild_id, channel_id, message_id),
        )
        await conn.commit()


async def remove_standings_post(
    path: str, *, guild_id: int, channel_id: int, message_id: int
) -> None:
    """Forget one posted standings board."""
    async with aiosqlite.connect(path) as conn:
        await conn.execute(
            """DELETE FROM standings_posts
               WHERE guild_id = ? AND channel_id = ? AND message_id = ?""",
            (guild_id, channel_id, message_id),
        )
        await conn.commit()


async def add_singles_post(
    path: str,
    *,
    guild_id: int,
    channel_id: int,
    message_id: int,
    render_hash: str = "",
    week: int = 1,
) -> None:
    """Record a posted Singles (Round 2) board for the 15-minute
    refresh."""
    async with aiosqlite.connect(path) as conn:
        await conn.execute(
            """INSERT OR IGNORE INTO singles_posts
                 (guild_id, channel_id, message_id, render_hash, week)
               VALUES (?, ?, ?, ?, ?)""",
            (guild_id, channel_id, message_id, render_hash, week),
        )
        await conn.commit()


async def list_singles_posts(
    path: str,
) -> list[tuple[int, int, int, str, int]]:
    """Return (guild_id, channel_id, message_id, render_hash, week)
    for every posted Singles board."""
    async with aiosqlite.connect(path) as conn:
        async with conn.execute(
            "SELECT guild_id, channel_id, message_id, render_hash, week "
            "FROM singles_posts"
        ) as cur:
            rows = await cur.fetchall()
    return [(row[0], row[1], row[2], row[3], row[4]) for row in rows]


async def update_singles_render_hash(
    path: str,
    *,
    guild_id: int,
    channel_id: int,
    message_id: int,
    render_hash: str,
) -> None:
    """Record the PNG hash now attached to a posted Singles board."""
    async with aiosqlite.connect(path) as conn:
        await conn.execute(
            """UPDATE singles_posts SET render_hash = ?
               WHERE guild_id = ? AND channel_id = ? AND message_id = ?""",
            (render_hash, guild_id, channel_id, message_id),
        )
        await conn.commit()


async def remove_singles_post(
    path: str, *, guild_id: int, channel_id: int, message_id: int
) -> None:
    """Forget one posted Singles board."""
    async with aiosqlite.connect(path) as conn:
        await conn.execute(
            """DELETE FROM singles_posts
               WHERE guild_id = ? AND channel_id = ? AND message_id = ?""",
            (guild_id, channel_id, message_id),
        )
        await conn.commit()
