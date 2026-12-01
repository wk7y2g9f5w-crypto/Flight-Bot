"""Auto-updating GGA Teams League leaderboard, rendered from Squabbit.

/post-leaderboard (admin only) posts a graphic of the Week 1 team
standings in the channel where the command is invoked. The image is
rendered from the live Squabbit spectator page (see
src/leaderboard_graphic.py) rather than patched over a static graphic:
the scores overlap the team logos, so repainting old numbers would
leave visible patches in the logos. A background loop re-renders the
graphic and edits the post in place every 15 minutes, skipping the edit
when the rendered image is unchanged. /reset-leaderboard (admin only)
forgets this channel's tracked posts, so a fresh /post-leaderboard
starts clean — use it after deleting a leaderboard post by hand.

Week 1 constants: a future week changes SQUABBIT_URL and the title in
src/leaderboard_graphic.py (LEADERBOARD_TITLE) together.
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

from src import db, leaderboard_graphic

log = logging.getLogger(__name__)

# Squabbit spectator page for the GGA Teams League Week 1 tournament.
# A future week changes this URL (and the graphic title) together.
SQUABBIT_URL = "https://app.squabbitgolf.com/w/tournament/TCjfYTziE"

LEADERBOARD_TITLE = "GGA Teams League · Week 1 — Ozarks National"

POST_CONTENT = "**GGA Teams League · Week 1 — Ozarks National**"

GRAPHIC_FILENAME = "gga-teams-league-week1.png"

FETCH_TIMEOUT_SECONDS = 10
REFRESH_MINUTES = 15

BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0 Safari/537.36"
)

# The spectator page renders three tables server-side, one per format
# view: "Round 1 Scramble", "Strokeplay" (a per-player leaderboard),
# and "Overall Team Total (Team Sum)" (columns #, Name, R1, R2, Tot).
# Each table sits inside a <div class="leaderboard-format"
# data-format="...">, and a <button class="format-chip"
# data-format="..."> names the view. The data-format ids are random
# per tournament, so the parser matches on the label text and reads
# ONLY the Overall Team Total table — the scramble and strokeplay
# views diverge from it once R2 scores post. A dash means the score
# is not posted yet. Rows arrive already ranked in Squabbit's order.
Score = str | None
StandingsRow = tuple[str, Score, Score, Score]  # (team, r1, r2, total)


class _TableParser(HTMLParser):
    """Collect every <table> on the page with its format view.

    The page renders one table per format view — "Round 1 Scramble",
    "Strokeplay", "Overall Team Total (Team Sum)" — each inside a
    <div class="leaderboard-format" data-format="...">, with a
    matching <button class="format-chip" data-format="...">LABEL</button>
    naming the view. The data-format ids are random per tournament,
    so the label text (not the id) is the stable identifier.
    """

    def __init__(self) -> None:
        super().__init__()
        # (enclosing format id or None, rows) per table, in page order.
        self.tables: list[tuple[str | None, list[list[str]]]] = []
        # format id -> chip label text.
        self.labels: dict[str, str] = {}
        self._current_table: list[list[str]] | None = None
        self._current_row: list[str] | None = None
        self._in_cell = False
        self._cell_text: list[str] = []
        # Stack of data-format ids (or None) for open <div>s.
        self._div_stack: list[str | None] = []
        self._chip_format: str | None = None
        self._chip_text: list[str] = []

    @staticmethod
    def _attrs_dict(attrs: list[tuple[str, str | None]]) -> dict[str, str]:
        return {k: v for k, v in attrs if v is not None}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attrs_dict = self._attrs_dict(attrs)
        if tag == "div":
            self._div_stack.append(attrs_dict.get("data-format"))
        elif tag == "button":
            classes = attrs_dict.get("class", "").split()
            if "format-chip" in classes and "data-format" in attrs_dict:
                self._chip_format = attrs_dict["data-format"]
                self._chip_text = []
        elif tag == "table":
            self._current_table = []
            # Innermost enclosing format div, if any.
            format_id = None
            for entry in reversed(self._div_stack):
                if entry is not None:
                    format_id = entry
                    break
            self.tables.append((format_id, self._current_table))
        elif tag == "tr" and self._current_table is not None:
            self._current_row = []
            self._current_table.append(self._current_row)
        elif tag in ("td", "th") and self._current_row is not None:
            self._in_cell = True
            self._cell_text = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "div":
            if self._div_stack:
                self._div_stack.pop()
        elif tag == "button" and self._chip_format is not None:
            self.labels[self._chip_format] = "".join(self._chip_text).strip()
            self._chip_format = None
            self._chip_text = []
        elif tag in ("td", "th") and self._in_cell:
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
        if self._chip_format is not None:
            self._chip_text.append(data)


def parse_team_table(html: str) -> list[StandingsRow]:
    """Parse the Overall Team Total table of a Squabbit spectator page.

    The page renders one table per format view; the Overall Team
    Total table is picked by its chip label, not by position — the
    scramble and strokeplay views diverge from it once R2 scores
    post. Returns the 12 team rows in Squabbit's order, as
    (team, r1, r2, total) with None for a not-yet-posted score.
    Raises ValueError when no Overall Team Total table is found or
    it has no usable rows. There is deliberately no fallback to
    another table: silently reading the wrong view is exactly the
    bug this replaced.
    """
    parser = _TableParser()
    parser.feed(html)
    rows = None
    for format_id, table_rows in parser.tables:
        label = parser.labels.get(format_id) if format_id else None
        if label and "overall team total" in label.lower():
            rows = table_rows
            break
    if rows is None:
        raise ValueError("no Overall Team Total table found on the Squabbit page")
    standings: list[StandingsRow] = []
    for cells in rows:
        if len(cells) < 5:
            continue
        name = cells[1]
        if not name or name.lower() == "name":
            continue
        standings.append(
            (
                name,
                None if cells[2] == "-" else cells[2],
                None if cells[3] == "-" else cells[3],
                None if cells[4] == "-" else cells[4],
            )
        )
    if not standings:
        raise ValueError("Overall Team Total table has no team rows")
    return standings


async def fetch_standings() -> list[StandingsRow]:
    """Download the Squabbit page and parse its team-total table."""
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
    timeout = aiohttp.ClientTimeout(total=FETCH_TIMEOUT_SECONDS)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(
            SQUABBIT_URL,
            headers={"User-Agent": BROWSER_USER_AGENT},
            proxy=proxy,
        ) as response:
            response.raise_for_status()
            html = await response.text()
    return parse_team_table(html)


def render_graphic(standings: list[StandingsRow]) -> tuple[bytes, str]:
    """Render the standings to PNG bytes plus their SHA-256 hex digest."""
    png = leaderboard_graphic.render_leaderboard(standings)
    return png, hashlib.sha256(png).hexdigest()


def _leaderboard_file(png: bytes) -> discord.File:
    return discord.File(io.BytesIO(png), filename=GRAPHIC_FILENAME)


async def refresh_leaderboard_posts(bot: Any) -> None:
    """Re-render the graphic and edit every posted copy in place.

    A refresh that renders identical bytes skips the edit. A fetch or
    render failure logs and skips the tick -- posts are never deleted
    and nobody is pinged for a failed tick. A post whose message is
    gone (deleted / no access) has its row removed.
    """
    try:
        standings = await fetch_standings()
        png, render_hash = render_graphic(standings)
    except Exception:
        log.exception("leaderboard refresh: failed to fetch or render")
        return

    for guild_id, channel_id, message_id, stored_hash in (
        await db.list_leaderboard_posts(bot.db_path)
    ):
        if stored_hash == render_hash:
            continue
        try:
            channel = bot.get_channel(channel_id)
            message = await channel.fetch_message(message_id)
        except Exception:
            log.warning(
                "leaderboard refresh: dropping missing post "
                "guild=%s channel=%s message=%s",
                guild_id,
                channel_id,
                message_id,
            )
            await db.remove_leaderboard_post(
                bot.db_path,
                guild_id=guild_id,
                channel_id=channel_id,
                message_id=message_id,
            )
            continue
        try:
            await message.edit(
                content=POST_CONTENT, attachments=[_leaderboard_file(png)]
            )
        except Exception:
            log.exception(
                "leaderboard refresh: failed to edit message %s", message_id
            )
            continue
        await db.update_leaderboard_render_hash(
            bot.db_path,
            guild_id=guild_id,
            channel_id=channel_id,
            message_id=message_id,
            render_hash=render_hash,
        )


class LeaderboardCog(commands.Cog):
    """Posts the live Squabbit leaderboard graphic and refreshes it."""

    def __init__(self, bot: Any) -> None:
        self.bot = bot
        self.refresh_leaderboard.start()

    def cog_unload(self) -> None:
        self.refresh_leaderboard.cancel()

    @tasks.loop(minutes=REFRESH_MINUTES)
    async def refresh_leaderboard(self) -> None:
        await refresh_leaderboard_posts(self.bot)

    @refresh_leaderboard.before_loop
    async def _wait_for_bot(self) -> None:
        await self.bot.wait_until_ready()

    @discord.app_commands.command(
        name="post-leaderboard",
        description=(
            "Post the live Week 1 leaderboard — it refreshes from "
            "Squabbit every 15 minutes (admin only)."
        ),
    )
    @discord.app_commands.guild_only()
    async def post_leaderboard(
        self, interaction: discord.Interaction
    ) -> None:
        perms = interaction.user.guild_permissions  # type: ignore[union-attr]
        if not (perms.administrator or perms.manage_guild):
            await interaction.response.send_message(
                "Only admins can post the leaderboard.",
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
            "post-leaderboard: guild=%s channel=%s user=%s",
            interaction.guild_id,
            interaction.channel.id,  # type: ignore[union-attr]
            interaction.user.id,
        )
        try:
            standings = await fetch_standings()
            png, render_hash = render_graphic(standings)
        except Exception:
            log.exception("post-leaderboard: failed to fetch or render")
            await interaction.followup.send(
                "Could not load the Squabbit leaderboard right now "
                "-- nothing was posted. Try again later.",
                ephemeral=True,
            )
            return

        channel = interaction.channel

        try:
            # One live copy per channel: drop this channel's old post first.
            for guild_id, channel_id, message_id, _ in (
                await db.list_leaderboard_posts(self.bot.db_path)
            ):
                if channel_id != channel.id:
                    continue
                try:
                    old = await channel.fetch_message(message_id)
                    await old.delete()
                except Exception:
                    pass
                await db.remove_leaderboard_post(
                    self.bot.db_path,
                    guild_id=guild_id,
                    channel_id=channel_id,
                    message_id=message_id,
                )

            message = await channel.send(
                content=POST_CONTENT, file=_leaderboard_file(png)
            )
            await db.add_leaderboard_post(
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
            log.exception("post-leaderboard: failed after defer")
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
                    "Something went wrong while posting the leaderboard "
                    "-- try again, and check the channel in case a copy "
                    "already went up."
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
            "post-leaderboard: posted message=%s channel=%s",
            message.id,
            channel.id,
        )
        await interaction.followup.send(
            "Leaderboard posted -- it refreshes from Squabbit "
            "about every 15 minutes.",
            ephemeral=True,
        )

    @discord.app_commands.command(
        name="reset-leaderboard",
        description=(
            "Forget this channel's tracked leaderboard posts "
            "(admin only)."
        ),
    )
    @discord.app_commands.guild_only()
    async def reset_leaderboard(
        self, interaction: discord.Interaction
    ) -> None:
        perms = interaction.user.guild_permissions  # type: ignore[union-attr]
        if not (perms.administrator or perms.manage_guild):
            await interaction.response.send_message(
                "Only admins can reset the leaderboard.",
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
            rows = await db.list_leaderboard_posts(self.bot.db_path)
        except Exception:
            log.exception("reset-leaderboard: could not list posts")
            await interaction.followup.send(
                "Could not read the tracked leaderboard posts — "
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
                await db.remove_leaderboard_post(
                    self.bot.db_path,
                    guild_id=guild_id,
                    channel_id=channel_id,
                    message_id=message_id,
                )
                cleared += 1
            except Exception:
                log.exception(
                    "reset-leaderboard: could not forget row "
                    "guild=%s channel=%s message=%s",
                    guild_id,
                    channel_id,
                    message_id,
                )
                failed += 1
        log.info(
            "reset-leaderboard: cleared %s failed %s channel=%s",
            cleared,
            failed,
            channel.id,
        )
        if failed:
            await interaction.followup.send(
                f"Cleared {cleared} tracked leaderboard post"
                f"{'s' if cleared != 1 else ''}, but {failed} "
                "could not be forgotten — try the reset again.",
                ephemeral=True,
            )
        elif cleared:
            await interaction.followup.send(
                f"Cleared {cleared} tracked leaderboard post"
                f"{'s' if cleared != 1 else ''} from this channel. "
                "Run /post-leaderboard to post a fresh one.",
                ephemeral=True,
            )
        else:
            await interaction.followup.send(
                "Nothing tracked in this channel — the leaderboard "
                "is already clear. Run /post-leaderboard to post one.",
                ephemeral=True,
            )


async def setup(bot: Any) -> None:
    await bot.add_cog(LeaderboardCog(bot))
