"""Auto-updating FedEx Cup points leaderboard, rendered from Squabbit.

/post-fedex-leaderboard (admin only) posts a graphic of the GGAA
Season 2 FedEx Cup Top 20 in the channel where the command is
invoked. The image is rendered from the live Squabbit league page
(see src/fedex_graphic.py). A background loop re-renders the graphic
and edits the post in place every 15 minutes, skipping the edit when
the rendered image is unchanged. /reset-fedex-leaderboard (admin
only) forgets this channel's tracked posts, so a fresh
/post-fedex-leaderboard starts clean — use it after deleting a FedEx
post by hand.

Data source: FEDEX_URL is the Squabbit league page for ProTour
Season 2 (supplied by the user 2026-12-26). Its Leaderboard tab is a
season points table headed "# / Name / Tot", where Tot holds the
points (decimals included, e.g. 54.7) and ranks may be tied ("T3").
The parser prefers a table with a points-like header column ("Pts",
"Points", or "FedEx") and only falls back to the league page's
#/Name/Tot shape when no points header exists — see
parse_fedex_table. Points are never computed here.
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

from src import db, fedex_graphic

log = logging.getLogger(__name__)

# Squabbit league page for ProTour Season 2 — its Leaderboard tab is
# the FedEx Cup points table. See the module docstring.
FEDEX_URL = "https://app.squabbitgolf.com/w/league/usFIwmsORwD"

POST_CONTENT = "**FedEx Cup — GGAA Season 2 · Top 20**"

GRAPHIC_FILENAME = "gga-fedex-cup-top20.png"

FETCH_TIMEOUT_SECONDS = 10
REFRESH_MINUTES = 15
MAX_ROWS = 20

BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0 Safari/537.36"
)

# (rank, name, points), with points None when not posted yet.
StandingsRow = tuple[str | None, str, str | None]

_POINTS_HEADERS = {"pts", "points", "fedex", "fedex pts", "fedex points"}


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


def _table_rows(
    table: list[list[str]], pts_idx: int, name_idx: int
) -> list[StandingsRow]:
    """Build (rank, name, points) rows from a table's data rows.

    Rank and points keep the page's own text ("T3", "54.7"); a blank
    or "-" rank/points cell becomes None.
    """
    standings: list[StandingsRow] = []
    for cells in table[1:]:
        if len(cells) <= max(pts_idx, name_idx):
            continue
        name = cells[name_idx]
        if not name or name.lower() == "name":
            continue
        rank = cells[0]
        points = cells[pts_idx]
        standings.append(
            (
                None if rank in ("-", "") else rank,
                name,
                None if points in ("-", "") else points,
            )
        )
    return standings


def _is_points_value(cell: str) -> bool:
    """Whether a cell can be a league-page points value.

    Points are blank/"-" when not posted yet, else a non-negative
    number (decimals allowed). Score-shaped values — "E", negatives,
    "+3" — fail, which keeps tournament Tot columns (scores, not
    points) from qualifying as a points table.
    """
    cell = cell.strip()
    if cell in ("-", ""):
        return True
    if cell.startswith("+"):
        return False
    try:
        return float(cell) >= 0
    except ValueError:
        return False


def parse_fedex_table(html: str) -> list[StandingsRow]:
    """Parse the first points table of a Squabbit page.

    Returns the top 20 rows in the page's order, as (rank, name,
    points) with None for a not-yet-posted points value. Raises
    ValueError when no points table exists on the page, or when the
    points table has no player rows.

    A table with a points-like header ("Pts", "Points", "FedEx", ...)
    always wins. Only when no such table exists does the parser fall
    back to the league page's shape — a "# / Name / Tot" table whose
    Tot column holds points — and then only if every Tot value is a
    plausible points value (see _is_points_value), so a tournament
    page's score-Tot table never qualifies.
    """
    parser = _TableParser()
    parser.feed(html)
    tables = [table for table in parser.tables if table]

    def _column(table: list[list[str]], names: set[str]) -> int | None:
        for idx, cell in enumerate(table[0]):
            if cell.lower() in names:
                return idx
        return None

    for table in tables:
        pts_idx = _column(table, _POINTS_HEADERS)
        if pts_idx is None:
            continue
        name_idx = _column(table, {"name"})
        standings = _table_rows(table, pts_idx, 1 if name_idx is None else name_idx)
        if not standings:
            raise ValueError("points table has no player rows")
        return standings[:MAX_ROWS]

    for table in tables:
        header = [cell.lower() for cell in table[0]]
        if "tot" not in header:
            continue
        name_idx = _column(table, {"name"})
        if name_idx is None:
            continue
        tot_idx = header.index("tot")
        # Every player row's Tot value must look like points before
        # the table is trusted as the league points table.
        plausible = True
        for cells in table[1:]:
            if len(cells) <= max(tot_idx, name_idx):
                continue
            name = cells[name_idx]
            if not name or name.lower() == "name":
                continue
            if not _is_points_value(cells[tot_idx]):
                plausible = False
                break
        if not plausible:
            continue
        standings = _table_rows(table, tot_idx, name_idx)
        if not standings:
            raise ValueError("points table has no player rows")
        return standings[:MAX_ROWS]

    raise ValueError("no FedEx points table found on the Squabbit page")


async def fetch_fedex_standings() -> list[StandingsRow]:
    """Download the Squabbit league page and parse its points table."""
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
    timeout = aiohttp.ClientTimeout(total=FETCH_TIMEOUT_SECONDS)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(
            FEDEX_URL,
            headers={"User-Agent": BROWSER_USER_AGENT},
            proxy=proxy,
        ) as response:
            response.raise_for_status()
            html = await response.text()
    return parse_fedex_table(html)


def render_graphic(standings: list[StandingsRow]) -> tuple[bytes, str]:
    """Render the standings to PNG bytes plus their SHA-256 hex digest."""
    png = fedex_graphic.render_fedex(standings)
    return png, hashlib.sha256(png).hexdigest()


def _fedex_file(png: bytes) -> discord.File:
    return discord.File(io.BytesIO(png), filename=GRAPHIC_FILENAME)


async def refresh_fedex_posts(bot: Any) -> None:
    """Re-render the graphic and edit every posted copy in place.

    A refresh that renders identical bytes skips the edit. A fetch or
    render failure logs and skips the tick -- posts are never deleted
    and nobody is pinged for a failed tick. A post whose message is
    gone (deleted / no access) has its row removed.
    """
    try:
        standings = await fetch_fedex_standings()
        png, render_hash = render_graphic(standings)
    except Exception:
        log.exception("fedex refresh: failed to fetch or render")
        return

    for guild_id, channel_id, message_id, stored_hash in (
        await db.list_fedex_posts(bot.db_path)
    ):
        if stored_hash == render_hash:
            continue
        try:
            channel = bot.get_channel(channel_id)
            message = await channel.fetch_message(message_id)
        except Exception:
            log.warning(
                "fedex refresh: dropping missing post "
                "guild=%s channel=%s message=%s",
                guild_id,
                channel_id,
                message_id,
            )
            await db.remove_fedex_post(
                bot.db_path,
                guild_id=guild_id,
                channel_id=channel_id,
                message_id=message_id,
            )
            continue
        try:
            await message.edit(
                content=POST_CONTENT, attachments=[_fedex_file(png)]
            )
        except Exception:
            log.exception(
                "fedex refresh: failed to edit message %s", message_id
            )
            continue
        await db.update_fedex_render_hash(
            bot.db_path,
            guild_id=guild_id,
            channel_id=channel_id,
            message_id=message_id,
            render_hash=render_hash,
        )


class FedexCog(commands.Cog):
    """Posts the live FedEx Cup leaderboard graphic and refreshes it."""

    def __init__(self, bot: Any) -> None:
        self.bot = bot
        self.refresh_fedex.start()

    def cog_unload(self) -> None:
        self.refresh_fedex.cancel()

    @tasks.loop(minutes=REFRESH_MINUTES)
    async def refresh_fedex(self) -> None:
        await refresh_fedex_posts(self.bot)

    @refresh_fedex.before_loop
    async def _wait_for_bot(self) -> None:
        await self.bot.wait_until_ready()

    @discord.app_commands.command(
        name="post-fedex-leaderboard",
        description=(
            "Post the FedEx Cup Top 20 — refreshes from Squabbit "
            "every 15 minutes (admin only)."
        ),
    )
    @discord.app_commands.guild_only()
    async def post_fedex_leaderboard(
        self, interaction: discord.Interaction
    ) -> None:
        perms = interaction.user.guild_permissions  # type: ignore[union-attr]
        if not (perms.administrator or perms.manage_guild):
            await interaction.response.send_message(
                "Only admins can post the FedEx Cup leaderboard.",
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
            "post-fedex-leaderboard: guild=%s channel=%s user=%s",
            interaction.guild_id,
            interaction.channel.id,  # type: ignore[union-attr]
            interaction.user.id,
        )
        try:
            standings = await fetch_fedex_standings()
            png, render_hash = render_graphic(standings)
        except Exception:
            log.exception("post-fedex-leaderboard: failed to fetch or render")
            await interaction.followup.send(
                "Could not load the FedEx Cup leaderboard right now "
                "-- nothing was posted. Try again later.",
                ephemeral=True,
            )
            return

        channel = interaction.channel

        try:
            # One live copy per channel: drop this channel's old post first.
            for guild_id, channel_id, message_id, _ in (
                await db.list_fedex_posts(self.bot.db_path)
            ):
                if channel_id != channel.id:
                    continue
                try:
                    old = await channel.fetch_message(message_id)
                    await old.delete()
                except Exception:
                    pass
                await db.remove_fedex_post(
                    self.bot.db_path,
                    guild_id=guild_id,
                    channel_id=channel_id,
                    message_id=message_id,
                )

            message = await channel.send(
                content=POST_CONTENT, file=_fedex_file(png)
            )
            await db.add_fedex_post(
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
            log.exception("post-fedex-leaderboard: failed after defer")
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
                    "Something went wrong while posting the FedEx Cup "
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
            "post-fedex-leaderboard: posted message=%s channel=%s",
            message.id,
            channel.id,
        )
        await interaction.followup.send(
            "FedEx Cup leaderboard posted -- it refreshes from "
            "Squabbit about every 15 minutes.",
            ephemeral=True,
        )

    @discord.app_commands.command(
        name="reset-fedex-leaderboard",
        description=(
            "Forget this channel's tracked FedEx Cup posts "
            "(admin only)."
        ),
    )
    @discord.app_commands.guild_only()
    async def reset_fedex_leaderboard(
        self, interaction: discord.Interaction
    ) -> None:
        perms = interaction.user.guild_permissions  # type: ignore[union-attr]
        if not (perms.administrator or perms.manage_guild):
            await interaction.response.send_message(
                "Only admins can reset the FedEx Cup leaderboard.",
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
            rows = await db.list_fedex_posts(self.bot.db_path)
        except Exception:
            log.exception("reset-fedex-leaderboard: could not list posts")
            await interaction.followup.send(
                "Could not read the tracked FedEx Cup posts — "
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
                await db.remove_fedex_post(
                    self.bot.db_path,
                    guild_id=guild_id,
                    channel_id=channel_id,
                    message_id=message_id,
                )
                cleared += 1
            except Exception:
                log.exception(
                    "reset-fedex-leaderboard: could not forget row "
                    "guild=%s channel=%s message=%s",
                    guild_id,
                    channel_id,
                    message_id,
                )
                failed += 1
        log.info(
            "reset-fedex-leaderboard: cleared %s failed %s channel=%s",
            cleared,
            failed,
            channel.id,
        )
        if failed:
            await interaction.followup.send(
                f"Cleared {cleared} tracked FedEx Cup post"
                f"{'s' if cleared != 1 else ''}, but {failed} "
                "could not be forgotten — try the reset again.",
                ephemeral=True,
            )
        elif cleared:
            await interaction.followup.send(
                f"Cleared {cleared} tracked FedEx Cup post"
                f"{'s' if cleared != 1 else ''} from this channel. "
                "Run /post-fedex-leaderboard to post a fresh one.",
                ephemeral=True,
            )
        else:
            await interaction.followup.send(
                "Nothing tracked in this channel — the FedEx Cup "
                "board is already clear. Run /post-fedex-leaderboard "
                "to post one.",
                ephemeral=True,
            )


async def setup(bot: Any) -> None:
    await bot.add_cog(FedexCog(bot))
