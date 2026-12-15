"""Auto-updating The Masters @ Muirfield Top 20 leaderboard.

ProTour Season 2, 3 rounds, 2026-12-16 to 2026-12-24. Same system
as the Players Championship board (src/cogs/players.py): an admin
posts the graphic with /post-masters-leaderboard, a background loop
re-renders it from the live Squabbit spectator page every 15 minutes
and edits the post in place, skipping the edit when nothing changed.
/reset-masters-leaderboard forgets this channel's tracked posts.

The only difference from Players: a column per round (R1/R2/R3/TOT).
The board follows Squabbit's Tot column -- lowest total first,
unposted totals last in Squabbit order, top 20 only, DNF rows
skipped. Scores are never computed here; they come straight from
the page.

TO GO LIVE: paste Cayden's Squabbit tournament link into MASTERS_URL
below, deploy, then run /post-masters-leaderboard in the channel.
While MASTERS_URL is empty the refresh loop does nothing and the
post command says the link is not set yet -- nothing is posted.
"""

import hashlib
import io
import logging
import os
from collections import Counter
from typing import Any

import aiohttp
import discord
from discord.ext import commands, tasks

from src import db, masters_graphic
from src.cogs.players import BROWSER_USER_AGENT, _TableParser, _parse_total

log = logging.getLogger(__name__)

# Squabbit spectator page for The Masters @ Muirfield (ProTour
# Season 2). Cayden sends the link when the tournament is ready in
# Squabbit -- paste it here, this is the only place it lives.
MASTERS_URL = ""

POST_CONTENT = "**The Masters — Muirfield · Top 20**"
GRAPHIC_FILENAME = "gga-masters-muirfield-top20.png"
FETCH_TIMEOUT_SECONDS = 10
REFRESH_MINUTES = 15
MAX_ROWS = 20
ROUND_COLUMNS = ("r1", "r2", "r3")

# (rank, name, (r1, r2, r3), total), None when not posted yet.
StandingsRow = tuple[str, str, tuple, str | None]


def _cell(cells, idx):
    if idx is None or idx >= len(cells):
        return None
    value = cells[idx].strip()
    return None if value in ("-", "") else value


def parse_masters_table(html: str) -> list[StandingsRow]:
    """Parse the Masters table into Top 20 standings with rounds.

    Raises ValueError when no table with a Tot column exists, or
    when that table has no player rows. A missing round column
    reads as unposted rather than failing the whole board.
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
        round_idxs = [
            header.index(c) if c in header else None for c in ROUND_COLUMNS
        ]
        players = []
        for cells in table[1:]:
            if len(cells) <= max(name_idx, tot_idx, rank_idx):
                continue
            name = cells[name_idx]
            if not name or name.lower() == "name":
                continue
            if cells[rank_idx].strip().upper() == "DNF":
                continue
            total = _cell(cells, tot_idx)
            players.append((
                name,
                tuple(_cell(cells, i) for i in round_idxs),
                total,
                _parse_total(total or "-"),
            ))
        if not players:
            raise ValueError("masters table has no player rows")
        players.sort(key=lambda p: (p[3] is None, p[3] if p[3] is not None else 0))
        counts = Counter(p[3] for p in players if p[3] is not None)
        standings: list[StandingsRow] = []
        last_value = None
        last_rank = 0
        for position, (name, rounds, total, value) in enumerate(
            players[:MAX_ROWS], 1
        ):
            if value is None:
                rank = "-"
            else:
                if value != last_value:
                    last_rank = position
                    last_value = value
                rank = f"T{last_rank}" if counts[value] > 1 else str(last_rank)
            standings.append((rank, name, rounds, total))
        return standings
    raise ValueError("no masters table found on the Squabbit page")


async def fetch_masters_standings() -> list[StandingsRow]:
    """Download the Squabbit tournament page and parse its table."""
    if not MASTERS_URL:
        raise ValueError("MASTERS_URL is not set yet")
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
    timeout = aiohttp.ClientTimeout(total=FETCH_TIMEOUT_SECONDS)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(
            MASTERS_URL,
            headers={"User-Agent": BROWSER_USER_AGENT},
            proxy=proxy,
        ) as response:
            response.raise_for_status()
            html = await response.text()
    return parse_masters_table(html)


def render_graphic(standings: list[StandingsRow]) -> tuple[bytes, str]:
    png = masters_graphic.render_masters(standings)
    return png, hashlib.sha256(png).hexdigest()


def _masters_file(png: bytes) -> discord.File:
    return discord.File(io.BytesIO(png), filename=GRAPHIC_FILENAME)


async def refresh_masters_posts(bot: Any) -> None:
    """Re-render and edit every posted copy in place (Players rules:
    unchanged bytes skip the edit, failures skip the tick, missing
    messages drop their row). No link yet = no-op."""
    if not MASTERS_URL:
        return
    try:
        standings = await fetch_masters_standings()
        png, render_hash = render_graphic(standings)
    except Exception:
        log.exception("masters refresh: failed to fetch or render")
        return
    for guild_id, channel_id, message_id, stored_hash in (
        await db.list_masters_posts(bot.db_path)
    ):
        if stored_hash == render_hash:
            continue
        try:
            channel = bot.get_channel(channel_id)
            message = await channel.fetch_message(message_id)
        except Exception:
            log.warning(
                "masters refresh: dropping missing post "
                "guild=%s channel=%s message=%s",
                guild_id, channel_id, message_id,
            )
            await db.remove_masters_post(
                bot.db_path, guild_id=guild_id, channel_id=channel_id,
                message_id=message_id,
            )
            continue
        try:
            await message.edit(
                content=POST_CONTENT, attachments=[_masters_file(png)]
            )
        except Exception:
            log.exception(
                "masters refresh: failed to edit message %s", message_id
            )
            continue
        await db.update_masters_render_hash(
            bot.db_path, guild_id=guild_id, channel_id=channel_id,
            message_id=message_id, render_hash=render_hash,
        )


def _is_admin(interaction) -> bool:
    perms = interaction.user.guild_permissions
    return bool(perms.administrator or perms.manage_guild)


class MastersCog(commands.Cog):
    """Posts the live Masters Top 20 and refreshes it."""

    def __init__(self, bot: Any) -> None:
        self.bot = bot
        self.refresh_masters.start()

    def cog_unload(self) -> None:
        self.refresh_masters.cancel()

    @tasks.loop(minutes=REFRESH_MINUTES)
    async def refresh_masters(self) -> None:
        await refresh_masters_posts(self.bot)

    @refresh_masters.before_loop
    async def _wait_for_bot(self) -> None:
        await self.bot.wait_until_ready()

    @discord.app_commands.command(
        name="post-masters-leaderboard",
        description=(
            "Post the live Masters Top 20 — refreshes from "
            "Squabbit every 15 minutes (admin only)."
        ),
    )
    @discord.app_commands.guild_only()
    async def post_masters_leaderboard(
        self, interaction: discord.Interaction
    ) -> None:
        if not _is_admin(interaction):
            await interaction.response.send_message(
                "Only admins can post the Masters leaderboard.",
                ephemeral=True,
            )
            return
        if interaction.channel is None or interaction.guild_id is None:
            await interaction.response.send_message(
                "Could not find this channel — try again from a server channel.",
                ephemeral=True,
            )
            return
        if not MASTERS_URL:
            await interaction.response.send_message(
                "The Masters Squabbit link is not set yet — "
                "nothing was posted.",
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True)
        log.info(
            "post-masters-leaderboard: guild=%s channel=%s user=%s",
            interaction.guild_id, interaction.channel.id, interaction.user.id,
        )
        try:
            standings = await fetch_masters_standings()
            png, render_hash = render_graphic(standings)
        except Exception:
            log.exception("post-masters-leaderboard: failed to fetch or render")
            await interaction.followup.send(
                "Could not load the Masters leaderboard right now "
                "-- nothing was posted. Try again later.",
                ephemeral=True,
            )
            return
        channel = interaction.channel
        try:
            for guild_id, channel_id, message_id, _ in (
                await db.list_masters_posts(self.bot.db_path)
            ):
                if channel_id != channel.id:
                    continue
                try:
                    old = await channel.fetch_message(message_id)
                    await old.delete()
                except Exception:
                    pass
                await db.remove_masters_post(
                    self.bot.db_path, guild_id=guild_id,
                    channel_id=channel_id, message_id=message_id,
                )
            message = await channel.send(
                content=POST_CONTENT, file=_masters_file(png)
            )
            await db.add_masters_post(
                self.bot.db_path, guild_id=interaction.guild_id,
                channel_id=channel.id, message_id=message.id,
                render_hash=render_hash,
            )
        except Exception as exc:
            log.exception("post-masters-leaderboard: failed after defer")
            if isinstance(exc, discord.Forbidden):
                error_message = (
                    "Flight Bot doesn't have permission to post in "
                    "this channel — an admin needs to allow Send "
                    "Messages and Attach Files for the bot here."
                )
            else:
                error_message = (
                    "Something went wrong while posting the Masters "
                    "leaderboard -- try again, and check the channel "
                    "in case a copy already went up."
                )
            try:
                await interaction.followup.send(error_message, ephemeral=True)
            except Exception:
                pass
            return
        log.info(
            "post-masters-leaderboard: posted message=%s channel=%s",
            message.id, channel.id,
        )
        await interaction.followup.send(
            "Masters leaderboard posted -- it refreshes from "
            "Squabbit about every 15 minutes.",
            ephemeral=True,
        )

    @discord.app_commands.command(
        name="reset-masters-leaderboard",
        description="Forget this channel's tracked Masters posts (admin only).",
    )
    @discord.app_commands.guild_only()
    async def reset_masters_leaderboard(
        self, interaction: discord.Interaction
    ) -> None:
        if not _is_admin(interaction):
            await interaction.response.send_message(
                "Only admins can reset the Masters leaderboard.",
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
        cleared = 0
        for guild_id, channel_id, message_id, _ in (
            await db.list_masters_posts(self.bot.db_path)
        ):
            if channel_id != channel.id:
                continue
            try:
                old = await channel.fetch_message(message_id)
                await old.delete()
            except Exception:
                pass
            await db.remove_masters_post(
                self.bot.db_path, guild_id=guild_id,
                channel_id=channel_id, message_id=message_id,
            )
            cleared += 1
        log.info(
            "reset-masters-leaderboard: cleared %s channel=%s",
            cleared, channel.id,
        )
        if cleared:
            await interaction.followup.send(
                f"Cleared {cleared} tracked Masters post"
                f"{'s' if cleared != 1 else ''} from this channel. "
                "Run /post-masters-leaderboard to post a fresh one.",
                ephemeral=True,
            )
        else:
            await interaction.followup.send(
                "Nothing tracked in this channel — the Masters "
                "leaderboard is already clear.",
                ephemeral=True,
            )


async def setup(bot: Any) -> None:
    await bot.add_cog(MastersCog(bot))
