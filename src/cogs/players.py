"""Auto-updating Players Championship Top 20 leaderboard, rendered
from Squabbit.

/post-players-leaderboard (admin only) posts a graphic of the
Players Championship Top 20 at Sawgrass in the channel where the
command is invoked. The image is rendered from the live Squabbit
spectator page (see src/players_graphic.py) rather than patched
over a static graphic. A background loop re-renders the graphic
and edits the post in place every 15 minutes, skipping the edit
when the rendered image is unchanged. /reset-players-leaderboard
(admin only) forgets this channel's tracked posts, so a fresh
/post-players-leaderboard starts clean — use it after deleting a
Players post by hand.

Data source: the tournament page lists one table with columns #,
Name, R1, R2, R3, Tot — one row per player. The board follows the
Tot column: lowest total first, unposted totals last (in Squabbit
order), top 20 only. A DNF row is skipped. Ranks share a T- prefix
on ties; unposted players show "-". Totals are never computed
here — they come straight from the page.
"""

import hashlib
import io
import logging
import os
from html.parser import HTMLParser
from typing import Any

import aiohttp
import discord
from discord.ext import commands, tasks

from src import db, players_graphic

log = logging.getLogger(__name__)

# Squabbit spectator page for the Players Championship at Sawgrass
# (GGAA Season 2, S2 T3).
PLAYERS_URL = "https://app.squabbitgolf.com/w/tournament/r6XRwFlw9qJ"

POST_CONTENT = "**The Players Championship — Sawgrass · Top 20**"

GRAPHIC_FILENAME = "gga-players-sawgrass-top20.png"

FETCH_TIMEOUT_SECONDS = 10
REFRESH_MINUTES = 15
MAX_ROWS = 20

BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0 Safari/537.36"
)

# (rank, name, total), with total None when not posted yet.
StandingsRow = tuple[str, str, str | None]


class _TableParser(HTMLParser):
    """Collect every <table> on the page as a list of text-cell rows."""

    def __init__(self) -> None:
        super().__init__()
        self.tables: list[list[list[str]]] = []
        self._current_table: list[list[str]] | None = None
        self._current_row: list[str] | None = None
        self._in_cell = False
        self._cell_text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "table":
            self._current_table = []
            self.tables.append(self._current_table)
        elif tag == "tr" and self._current_table is not None:
            self._current_row = []
            self._current_table.append(self._current_row)
        elif tag in ("td", "th") and self._current_row is not None:
            self._in_cell = True
            self._cell_text = []

    def handle_endtag(self, tag: str) -> None:
        if tag in ("td", "th") and self._in_cell:
            self._in_cell = False
            if self._current_row is not None:
                self._current_row.append("".join(self._cell_text).strip())
        elif tag == "tr":
            self._current_row = None
        elif tag == "table":
            self._current_table = None

    def handle_data(self, data: str) -> None:
        if self._in_cell:
            self._cell_text.append(data)


def _parse_total(value: str) -> int | None:
    """A Tot cell as a number (E is 0), or None when not posted."""
    if value in ("-", ""):
        return None
    if value == "E":
        return 0
    try:
        return int(value)
    except ValueError:
        return None


def parse_players_table(html: str) -> list[StandingsRow]:
    """Parse the Players Championship table into Top 20 standings.

    Returns the top 20 players by Tot (lowest first, unposted last
    in Squabbit order) as (rank, name, total), with None for a
    not-yet-posted total. A DNF row is skipped. Ranks share a T-
    prefix on ties; unposted players show "-". Raises ValueError
    when no table with a Tot column exists, or when that table has
    no player rows.
    """
    parser = _TableParser()
    parser.feed(html)
    for table in parser.tables:
        if not table:
            continue
        header = [cell.lower() for cell in table[0]]
        if "tot" not in header or "name" not in header:
            continue
        name_idx = header.index("name")
        tot_idx = header.index("tot")
        rank_idx = header.index("#") if "#" in header else 0
        players: list[tuple[str, str | None, int | None]] = []
        for cells in table[1:]:
            if len(cells) <= max(name_idx, tot_idx, rank_idx):
                continue
            name = cells[name_idx]
            if not name or name.lower() == "name":
                continue
            if cells[rank_idx].strip().upper() == "DNF":
                continue
            total = cells[tot_idx]
            players.append(
                (name, None if total in ("-", "") else total,
                 _parse_total(total))
            )
        if not players:
            raise ValueError("players table has no player rows")
        # Lowest total first; unposted last, keeping Squabbit order.
        players.sort(key=lambda p: (p[2] is None, p[2] if p[2] is not None else 0))
        standings: list[StandingsRow] = []
        last_value: int | None = None
        last_rank = 0
        for position, (name, total, value) in enumerate(players[:MAX_ROWS], 1):
            if value is None:
                rank = "-"
            elif value == last_value:
                rank = f"T{last_rank}"
            else:
                rank = str(position)
                last_rank = position
                last_value = value
            standings.append((rank, name, total))
        return standings
    raise ValueError("no players table found on the Squabbit page")


async def fetch_players_standings() -> list[StandingsRow]:
    """Download the Squabbit tournament page and parse its table."""
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
    timeout = aiohttp.ClientTimeout(total=FETCH_TIMEOUT_SECONDS)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(
            PLAYERS_URL,
            headers={"User-Agent": BROWSER_USER_AGENT},
            proxy=proxy,
        ) as response:
            response.raise_for_status()
            html = await response.text()
    return parse_players_table(html)


def render_graphic(standings: list[StandingsRow]) -> tuple[bytes, str]:
    """Render the standings to PNG bytes plus their SHA-256 hex digest."""
    png = players_graphic.render_players(standings)
    return png, hashlib.sha256(png).hexdigest()


def _players_file(png: bytes) -> discord.File:
    return discord.File(io.BytesIO(png), filename=GRAPHIC_FILENAME)


async def refresh_players_posts(bot: Any) -> None:
    """Re-render the graphic and edit every posted copy in place.

    A refresh that renders identical bytes skips the edit. A fetch or
    render failure logs and skips the tick -- posts are never deleted
    and nobody is pinged for a failed tick. A post whose message is
    gone (deleted / no access) has its row removed.
    """
    try:
        standings = await fetch_players_standings()
        png, render_hash = render_graphic(standings)
    except Exception:
        log.exception("players refresh: failed to fetch or render")
        return

    for guild_id, channel_id, message_id, stored_hash in (
        await db.list_players_posts(bot.db_path)
    ):
        if stored_hash == render_hash:
            continue
        try:
            channel = bot.get_channel(channel_id)
            message = await channel.fetch_message(message_id)
        except Exception:
            log.warning(
                "players refresh: dropping missing post "
                "guild=%s channel=%s message=%s",
                guild_id,
                channel_id,
                message_id,
            )
            await db.remove_players_post(
                bot.db_path,
                guild_id=guild_id,
                channel_id=channel_id,
                message_id=message_id,
            )
            continue
        try:
            await message.edit(
                content=POST_CONTENT, attachments=[_players_file(png)]
            )
        except Exception:
            log.exception(
                "players refresh: failed to edit message %s", message_id
            )
            continue
        await db.update_players_render_hash(
            bot.db_path,
            guild_id=guild_id,
            channel_id=channel_id,
            message_id=message_id,
            render_hash=render_hash,
        )


class PlayersCog(commands.Cog):
    """Posts the live Players Championship Top 20 and refreshes it."""

    def __init__(self, bot: Any) -> None:
        self.bot = bot
        self.refresh_players.start()

    def cog_unload(self) -> None:
        self.refresh_players.cancel()

    @tasks.loop(minutes=REFRESH_MINUTES)
    async def refresh_players(self) -> None:
        await refresh_players_posts(self.bot)

    @refresh_players.before_loop
    async def _wait_for_bot(self) -> None:
        await self.bot.wait_until_ready()

    @discord.app_commands.command(
        name="post-players-leaderboard",
        description=(
            "Post the live Players Championship Top 20 — refreshes "
            "from Squabbit every 15 minutes (admin only)."
        ),
    )
    @discord.app_commands.guild_only()
    async def post_players_leaderboard(
        self, interaction: discord.Interaction
    ) -> None:
        perms = interaction.user.guild_permissions  # type: ignore[union-attr]
        if not (perms.administrator or perms.manage_guild):
            await interaction.response.send_message(
                "Only admins can post the Players leaderboard.",
                ephemeral=True,
            )
            return
        if interaction.channel is None or interaction.guild_id is None:
            await interaction.response.send_message(
                "Could not find this channel — try again from a server channel.",
                ephemeral=True,
            )
            return
        # Discord only allows 3 seconds for an interaction reply, and
        # the Squabbit fetch plus the graphic render take longer, so
        # defer first (ephemeral) and answer with a followup below.
        # Without this the command dies with "application did not
        # respond" even when the post itself would have worked.
        await interaction.response.defer(ephemeral=True)
        log.info(
            "post-players-leaderboard: guild=%s channel=%s user=%s",
            interaction.guild_id,
            interaction.channel.id,  # type: ignore[union-attr]
            interaction.user.id,
        )
        try:
            standings = await fetch_players_standings()
            png, render_hash = render_graphic(standings)
        except Exception:
            log.exception("post-players-leaderboard: failed to fetch or render")
            await interaction.followup.send(
                "Could not load the Players leaderboard right now "
                "-- nothing was posted. Try again later.",
                ephemeral=True,
            )
            return

        channel = interaction.channel

        try:
            # One live copy per channel: drop this channel's old post first.
            for guild_id, channel_id, message_id, _ in (
                await db.list_players_posts(self.bot.db_path)
            ):
                if channel_id != channel.id:
                    continue
                try:
                    old = await channel.fetch_message(message_id)
                    await old.delete()
                except Exception:
                    pass
                await db.remove_players_post(
                    self.bot.db_path,
                    guild_id=guild_id,
                    channel_id=channel_id,
                    message_id=message_id,
                )

            message = await channel.send(
                content=POST_CONTENT, file=_players_file(png)
            )
            await db.add_players_post(
                self.bot.db_path,
                guild_id=interaction.guild_id,
                channel_id=channel.id,
                message_id=message.id,
                render_hash=render_hash,
            )
        except Exception as exc:
            # Anything failing after the defer used to leave the
            # interaction stuck on "thinking" forever. Answer with an
            # error instead, so the user can just run it again.
            log.exception("post-players-leaderboard: failed after defer")
            if isinstance(exc, discord.Forbidden):
                # Retrying cannot fix a missing permission — say so
                # plainly instead of asking the user to try again.
                error_message = (
                    "Flight Bot doesn't have permission to post in "
                    "this channel — an admin needs to allow Send "
                    "Messages and Attach Files for the bot here."
                )
            else:
                error_message = (
                    "Something went wrong while posting the Players "
                    "leaderboard -- try again, and check the channel "
                    "in case a copy already went up."
                )
            try:
                await interaction.followup.send(
                    error_message,
                    ephemeral=True,
                )
            except Exception:
                pass
            return
        log.info(
            "post-players-leaderboard: posted message=%s channel=%s",
            message.id,
            channel.id,
        )
        await interaction.followup.send(
            "Players Championship leaderboard posted -- it refreshes "
            "from Squabbit about every 15 minutes.",
            ephemeral=True,
        )

    @discord.app_commands.command(
        name="reset-players-leaderboard",
        description=(
            "Forget this channel's tracked Players posts "
            "(admin only)."
        ),
    )
    @discord.app_commands.guild_only()
    async def reset_players_leaderboard(
        self, interaction: discord.Interaction
    ) -> None:
        perms = interaction.user.guild_permissions  # type: ignore[union-attr]
        if not (perms.administrator or perms.manage_guild):
            await interaction.response.send_message(
                "Only admins can reset the Players leaderboard.",
                ephemeral=True,
            )
            return
        if interaction.channel is None or interaction.guild_id is None:
            await interaction.response.send_message(
                "Could not find this channel — try again from a server channel.",
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True)
        channel = interaction.channel
        try:
            rows = await db.list_players_posts(self.bot.db_path)
        except Exception:
            log.exception("reset-players-leaderboard: could not list posts")
            await interaction.followup.send(
                "Could not read the tracked Players posts — "
                "try again.",
                ephemeral=True,
            )
            return
        cleared = 0
        failed = 0
        for guild_id, channel_id, message_id, _ in rows:
            if channel_id != channel.id:
                continue
            # The live message may already be deleted by hand — that
            # is fine, the point of the reset is to forget it.
            try:
                old = await channel.fetch_message(message_id)
                await old.delete()
            except Exception:
                pass
            try:
                await db.remove_players_post(
                    self.bot.db_path,
                    guild_id=guild_id,
                    channel_id=channel_id,
                    message_id=message_id,
                )
                cleared += 1
            except Exception:
                log.exception(
                    "reset-players-leaderboard: could not forget row "
                    "guild=%s channel=%s message=%s",
                    guild_id,
                    channel_id,
                    message_id,
                )
                failed += 1
        log.info(
            "reset-players-leaderboard: cleared %s failed %s channel=%s",
            cleared,
            failed,
            channel.id,
        )
        if failed:
            await interaction.followup.send(
                f"Cleared {cleared} tracked Players post"
                f"{'s' if cleared != 1 else ''}, but {failed} "
                "could not be forgotten — try the reset again.",
                ephemeral=True,
            )
        elif cleared:
            await interaction.followup.send(
                f"Cleared {cleared} tracked Players post"
                f"{'s' if cleared != 1 else ''} from this channel. "
                "Run /post-players-leaderboard to post a fresh one.",
                ephemeral=True,
            )
        else:
            await interaction.followup.send(
                "Nothing tracked in this channel — the Players "
                "leaderboard is already clear. Run "
                "/post-players-leaderboard to post one.",
                ephemeral=True,
            )


async def setup(bot: Any) -> None:
    await bot.add_cog(PlayersCog(bot))
