"""Auto-updating GGA Teams League season standings board.

/post-standings-board (admin only) posts the season standings
graphic (src/standings_graphic.py) in the channel where the command
is invoked; a background loop re-renders it every 15 minutes and
edits the post in place, skipping the edit when the render is
unchanged. /reset-standings-board forgets this channel's tracked
post. One live copy per channel — posting again replaces the old
copy rather than duplicating it.

The numbers come from the exact logic the Teams Live Scoreboard
uses (src/cogs/leaderboard.py fetch_records' source):
standings_graphic.final_matchup_totals gates every week to FINAL
matchups only — both scrambles in and both teams fully posted in
R2, with the Week 1 Bills missing-player penalty closing that
round — and standings_graphic.season_records accumulates them.
A record therefore moves the moment its matchup goes final, not
when the whole week ends, and this board can never disagree with
the scoreboard or the standings sheet. Season totals behind the
division ordering accumulate over those same final matchups.
A fetch or parse failure skips the whole tick and leaves the old
board up.
"""

import hashlib
import io
import logging
from typing import Any

import discord
from discord.ext import commands, tasks

from src import db, leaderboard_graphic, standings_graphic
from src.cogs import leaderboard as leaderboard_cog

log = logging.getLogger(__name__)

POST_CONTENT = "**GGA Teams League · Season Standings**"
GRAPHIC_FILENAME = "gga-teams-season-standings.png"
REFRESH_MINUTES = 15

# (records, streaks, season_totals, latest_week, latest_week_final)
SeasonStandings = tuple[dict, dict, dict, int, bool]


async def fetch_season_standings() -> SeasonStandings:
    """Current season standings from FINAL matchups only.

    Every configured week is fetched fresh from Squabbit and run
    through final_matchup_totals + season_records — the same source
    the live scoreboard's records use. season_totals maps team ->
    formatted season total summed over final matchups only ("-"
    when a team has no final matchup yet); it only orders tied
    records inside a division, it is not drawn on the board.
    latest_week_final is True when every matchup of the latest
    week is final.
    """
    weeks = []
    totals_value: dict[str, int] = {}
    latest_week = max(leaderboard_cog.WEEKS)
    latest_week_final = False
    for week in sorted(leaderboard_cog.WEEKS):
        config = leaderboard_cog.WEEKS[week]
        rows = await leaderboard_cog.fetch_standings(week)
        matchups = config["matchups"]
        final_totals = standings_graphic.final_matchup_totals(
            rows, matchups
        )
        weeks.append((final_totals, matchups))
        for team, total in final_totals.items():
            value = leaderboard_graphic._parse_score(total)
            if value is not None:
                totals_value[team] = totals_value.get(team, 0) + value
        if week == latest_week:
            latest_week_final = len(final_totals) == 12
    records, streaks = standings_graphic.season_records(weeks)
    season_totals = {
        team: (
            leaderboard_cog._format_score(totals_value[team])
            if team in totals_value
            else "-"
        )
        for _, division_teams in standings_graphic.DIVISIONS
        for team, *_ in division_teams
    }
    return records, streaks, season_totals, latest_week, latest_week_final


def render_graphic(state: SeasonStandings) -> tuple[bytes, str]:
    """Render the standings graphic to PNG bytes plus their SHA-256
    hex digest."""
    records, streaks, season_totals, latest_week, latest_week_final = state
    rows = [
        ("", team, "-", "-", season_totals.get(team, "-"))
        for _, division_teams in standings_graphic.DIVISIONS
        for team, *_ in division_teams
    ]
    course = leaderboard_cog.WEEKS[latest_week]["graphic_title"]
    subline = (
        f"WEEK {latest_week} · {course} · "
        f"{'FINAL' if latest_week_final else 'IN PROGRESS'}"
    )
    png = standings_graphic.render_standings(
        rows, records, streaks, subline=subline
    )
    return png, hashlib.sha256(png).hexdigest()


def _standings_file(png: bytes) -> discord.File:
    return discord.File(io.BytesIO(png), filename=GRAPHIC_FILENAME)


async def refresh_standings_posts(bot: Any) -> None:
    """Re-render and edit every posted copy in place.

    Unchanged bytes skip the edit. A fetch or render failure logs
    and skips the whole tick — the old board stays up. A post whose
    message was deleted is reposted in the same channel; a post
    whose channel is gone has its row cleared.
    """
    posts = await db.list_standings_posts(bot.db_path)
    if not posts:
        return
    try:
        state = await fetch_season_standings()
        png, render_hash = render_graphic(state)
    except Exception:
        log.exception("standings refresh: failed to fetch or render")
        return
    for guild_id, channel_id, message_id, stored_hash in posts:
        if stored_hash == render_hash:
            continue
        channel = bot.get_channel(channel_id)
        if channel is None:
            log.warning(
                "standings refresh: clearing post in missing channel "
                "guild=%s channel=%s message=%s",
                guild_id, channel_id, message_id,
            )
            await db.remove_standings_post(
                bot.db_path, guild_id=guild_id, channel_id=channel_id,
                message_id=message_id,
            )
            continue
        try:
            message = await channel.fetch_message(message_id)
        except Exception:
            # The board message was deleted by hand — repost a fresh
            # copy in the same channel and track that instead.
            log.info(
                "standings refresh: reposting missing message "
                "guild=%s channel=%s message=%s",
                guild_id, channel_id, message_id,
            )
            try:
                message = await channel.send(
                    content=POST_CONTENT,
                    file=_standings_file(png),
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            except Exception:
                log.exception(
                    "standings refresh: failed to repost in channel %s",
                    channel_id,
                )
                continue
            await db.remove_standings_post(
                bot.db_path, guild_id=guild_id, channel_id=channel_id,
                message_id=message_id,
            )
            await db.add_standings_post(
                bot.db_path, guild_id=guild_id, channel_id=channel_id,
                message_id=message.id, render_hash=render_hash,
            )
            continue
        try:
            await message.edit(
                content=POST_CONTENT, attachments=[_standings_file(png)]
            )
        except Exception:
            log.exception(
                "standings refresh: failed to edit message %s", message_id
            )
            continue
        await db.update_standings_render_hash(
            bot.db_path, guild_id=guild_id, channel_id=channel_id,
            message_id=message_id, render_hash=render_hash,
        )


def _is_admin(interaction) -> bool:
    perms = interaction.user.guild_permissions
    return bool(perms.administrator or perms.manage_guild)


class StandingsCog(commands.Cog):
    """Posts the live season standings board and refreshes it."""

    def __init__(self, bot: Any) -> None:
        self.bot = bot
        self.refresh_standings.start()

    def cog_unload(self) -> None:
        self.refresh_standings.cancel()

    @tasks.loop(minutes=REFRESH_MINUTES)
    async def refresh_standings(self) -> None:
        await refresh_standings_posts(self.bot)

    @refresh_standings.before_loop
    async def _wait_for_bot(self) -> None:
        await self.bot.wait_until_ready()

    @discord.app_commands.command(
        name="post-standings-board",
        description=(
            "Post the live season standings board — updates as "
            "matchups go final (admin only)."
        ),
    )
    @discord.app_commands.guild_only()
    async def post_standings_board(
        self, interaction: discord.Interaction
    ) -> None:
        if not _is_admin(interaction):
            await interaction.response.send_message(
                "Only admins can post the standings board.",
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
        log.info(
            "post-standings-board: guild=%s channel=%s user=%s",
            interaction.guild_id, interaction.channel.id, interaction.user.id,
        )
        try:
            state = await fetch_season_standings()
            png, render_hash = render_graphic(state)
        except Exception:
            log.exception("post-standings-board: failed to fetch or render")
            await interaction.followup.send(
                "Could not load the season standings right now "
                "-- nothing was posted. Try again later.",
                ephemeral=True,
            )
            return
        channel = interaction.channel
        try:
            # One live copy per channel: drop this channel's old
            # post first, then post the fresh one.
            for guild_id, channel_id, message_id, _ in (
                await db.list_standings_posts(self.bot.db_path)
            ):
                if channel_id != channel.id:
                    continue
                try:
                    old = await channel.fetch_message(message_id)
                    await old.delete()
                except Exception:
                    pass
                await db.remove_standings_post(
                    self.bot.db_path, guild_id=guild_id,
                    channel_id=channel_id, message_id=message_id,
                )
            message = await channel.send(
                content=POST_CONTENT,
                file=_standings_file(png),
                allowed_mentions=discord.AllowedMentions.none(),
            )
            await db.add_standings_post(
                self.bot.db_path, guild_id=interaction.guild_id,
                channel_id=channel.id, message_id=message.id,
                render_hash=render_hash,
            )
        except Exception as exc:
            log.exception("post-standings-board: failed after defer")
            if isinstance(exc, discord.Forbidden):
                error_message = (
                    "Flight Bot doesn't have permission to post in "
                    "this channel — an admin needs to allow Send "
                    "Messages and Attach Files for the bot here."
                )
            else:
                error_message = (
                    "Something went wrong while posting the standings "
                    "board -- try again, and check the channel in "
                    "case a copy already went up."
                )
            try:
                await interaction.followup.send(error_message, ephemeral=True)
            except Exception:
                pass
            return
        log.info(
            "post-standings-board: posted message=%s channel=%s",
            message.id, channel.id,
        )
        await interaction.followup.send(
            "Season standings board posted -- it refreshes from "
            "Squabbit about every 15 minutes as matchups go final.",
            ephemeral=True,
        )

    @discord.app_commands.command(
        name="reset-standings-board",
        description="Forget this channel's tracked standings board post (admin only).",
    )
    @discord.app_commands.guild_only()
    async def reset_standings_board(
        self, interaction: discord.Interaction
    ) -> None:
        if not _is_admin(interaction):
            await interaction.response.send_message(
                "Only admins can reset the standings board.",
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
            await db.list_standings_posts(self.bot.db_path)
        ):
            if channel_id != channel.id:
                continue
            try:
                old = await channel.fetch_message(message_id)
                await old.delete()
            except Exception:
                pass
            await db.remove_standings_post(
                self.bot.db_path, guild_id=guild_id,
                channel_id=channel_id, message_id=message_id,
            )
            cleared += 1
        log.info(
            "reset-standings-board: cleared %s channel=%s",
            cleared, channel.id,
        )
        if cleared:
            await interaction.followup.send(
                f"Cleared {cleared} tracked standings board post"
                f"{'s' if cleared != 1 else ''} from this channel. "
                "Run /post-standings-board to post a fresh one.",
                ephemeral=True,
            )
        else:
            await interaction.followup.send(
                "Nothing tracked in this channel — the standings "
                "board is already clear.",
                ephemeral=True,
            )


async def setup(bot: Any) -> None:
    await bot.add_cog(StandingsCog(bot))
