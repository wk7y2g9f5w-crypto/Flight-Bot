"""Auto-updating GGA Teams League Singles (Round 2) board.

/post-singles-board (admin only) posts a second live board for
the chosen week — the singles (R2 stroke play) leaderboard with
teammates kept together — meant to sit right underneath that
week's Teams Live Scoreboard. A background loop re-renders it
every 15 minutes and edits the post in place, skipping the edit
when the render is unchanged. /reset-singles-board forgets this
channel's tracked posts. One live copy per channel per week —
posting again replaces that week's old copy, never the other
weeks'.

The numbers come from the same Squabbit page and the same parse
the scoreboard uses (src/cogs/leaderboard.py parse_singles):
each team's singles subtotal is the sum of its posted players
only — the scoreboard's partial-sum rule — and a missing-player
penalty (the Week 1 Bills rule) shows as that player's entered
score, so this board's subtotal always equals the scoreboard's
R2 for the team. Only rostered players appear; stray Squabbit
rows count for nothing. THRU is "F" once a player's round has
posted and "—" while he is still to post — Squabbit publishes
no mid-round hole progress, so F/— is the only honest thru
(Cayden, 2026-12-18). A fetch or parse failure skips the whole
tick and leaves the old board up.
"""

import hashlib
import io
import logging
from typing import Any

import discord
from discord.ext import commands, tasks

from src import db, singles_graphic
from src.cogs import leaderboard as leaderboard_cog

log = logging.getLogger(__name__)

REFRESH_MINUTES = 15

# (week, groups) — groups are the graphic's enriched team groups
# in board order.
SinglesState = tuple[int, list]


def post_content(week: int) -> str:
    return f"**{leaderboard_cog.WEEKS[week]['title']} · Singles (Round 2)**"


def graphic_filename(week: int) -> str:
    return f"gga-teams-league-week{week}-singles.png"


def order_groups(
    groups: list[leaderboard_cog.SinglesGroup], week: int
) -> list:
    """Enrich parse_singles groups with conference/logo info and
    put them in board order.

    Teams sort by their singles subtotal (posted scores only),
    low first; teams with nothing posted yet sit at the bottom,
    and ties break on team name so the order is the same every
    tick. Players sort by score inside their team, unposted last;
    equal scores keep roster order.
    """
    info: dict[str, tuple[str, str]] = {}
    for home, away in leaderboard_cog.WEEKS[week]["matchups"]:
        for name, conf, abbr in (home, away):
            info[name] = (conf, abbr)

    def player_key(item):
        index, (_, score) = item
        value = (
            leaderboard_cog._parse_score(score)
            if score is not None
            else None
        )
        return (value is None, value if value is not None else 0, index)

    enriched = []
    for team, players, subtotal, posted, penalty in groups:
        ordered = [
            player
            for _, player in sorted(enumerate(players), key=player_key)
        ]
        conf, abbr = info.get(team, ("", ""))
        enriched.append(
            (team, conf, abbr, ordered, subtotal, posted, penalty)
        )

    def team_key(group):
        value = (
            leaderboard_cog._parse_score(group[4])
            if group[4] is not None
            else None
        )
        return (value is None, value if value is not None else 0, group[0])

    return sorted(enriched, key=team_key)


async def fetch_board_groups(week: int) -> list:
    """The week's singles groups in board order, fetched fresh
    from Squabbit through the scoreboard's own parse."""
    groups = await leaderboard_cog.fetch_singles(week)
    return order_groups(groups, week)


def render_graphic(state: SinglesState) -> tuple[bytes, str]:
    """Render the singles graphic to PNG bytes plus their SHA-256
    hex digest."""
    week, groups = state
    config = leaderboard_cog.WEEKS[week]
    png = singles_graphic.render_singles(
        groups,
        header_text=config["header_text"],
        subline=f"{config['graphic_title']} · ROUND 2 STROKE PLAY",
    )
    return png, hashlib.sha256(png).hexdigest()


def _singles_file(png: bytes, week: int) -> discord.File:
    return discord.File(io.BytesIO(png), filename=graphic_filename(week))


async def refresh_singles_posts(bot: Any) -> None:
    """Re-render and edit every posted copy in place.

    Unchanged bytes skip the edit. A fetch or render failure logs
    and skips that week's tick — the old board stays up. A post
    whose message was deleted is reposted in the same channel; a
    post whose channel is gone has its row cleared.
    """
    posts = await db.list_singles_posts(bot.db_path)
    if not posts:
        return
    by_week: dict[int, list] = {}
    for row in posts:
        by_week.setdefault(row[4], []).append(row)
    for week, week_posts in sorted(by_week.items()):
        if week not in leaderboard_cog.WEEKS:
            continue
        try:
            groups = await fetch_board_groups(week)
            png, render_hash = render_graphic((week, groups))
        except Exception:
            log.exception(
                "singles refresh: failed to fetch or render week=%s",
                week,
            )
            continue
        for guild_id, channel_id, message_id, stored_hash, _ in week_posts:
            if stored_hash == render_hash:
                continue
            channel = bot.get_channel(channel_id)
            if channel is None:
                log.warning(
                    "singles refresh: clearing post in missing channel "
                    "guild=%s channel=%s message=%s",
                    guild_id, channel_id, message_id,
                )
                await db.remove_singles_post(
                    bot.db_path, guild_id=guild_id,
                    channel_id=channel_id, message_id=message_id,
                )
                continue
            try:
                message = await channel.fetch_message(message_id)
            except Exception:
                # The board message was deleted by hand — repost a
                # fresh copy in the same channel and track that.
                log.info(
                    "singles refresh: reposting missing message "
                    "guild=%s channel=%s message=%s",
                    guild_id, channel_id, message_id,
                )
                try:
                    message = await channel.send(
                        content=post_content(week),
                        file=_singles_file(png, week),
                        allowed_mentions=discord.AllowedMentions.none(),
                    )
                except Exception:
                    log.exception(
                        "singles refresh: failed to repost in channel %s",
                        channel_id,
                    )
                    continue
                await db.remove_singles_post(
                    bot.db_path, guild_id=guild_id,
                    channel_id=channel_id, message_id=message_id,
                )
                await db.add_singles_post(
                    bot.db_path, guild_id=guild_id,
                    channel_id=channel_id, message_id=message.id,
                    render_hash=render_hash, week=week,
                )
                continue
            try:
                await message.edit(
                    content=post_content(week),
                    attachments=[_singles_file(png, week)],
                )
            except Exception:
                log.exception(
                    "singles refresh: failed to edit message %s",
                    message_id,
                )
                continue
            await db.update_singles_render_hash(
                bot.db_path, guild_id=guild_id, channel_id=channel_id,
                message_id=message_id, render_hash=render_hash,
            )


def _is_admin(interaction) -> bool:
    perms = interaction.user.guild_permissions
    return bool(perms.administrator or perms.manage_guild)


class SinglesCog(commands.Cog):
    """Posts the live Singles (Round 2) board and refreshes it."""

    def __init__(self, bot: Any) -> None:
        self.bot = bot
        self.refresh_singles.start()

    def cog_unload(self) -> None:
        self.refresh_singles.cancel()

    @tasks.loop(minutes=REFRESH_MINUTES)
    async def refresh_singles(self) -> None:
        await refresh_singles_posts(self.bot)

    @refresh_singles.before_loop
    async def _wait_for_bot(self) -> None:
        await self.bot.wait_until_ready()

    @discord.app_commands.command(
        name="post-singles-board",
        description=(
            "Post the live Singles (Round 2) board for a week — "
            "refreshes every 15 minutes (admin only)."
        ),
    )
    @discord.app_commands.describe(
        week="Which week's board to post (default Week 1).",
    )
    @discord.app_commands.choices(
        week=[
            discord.app_commands.Choice(name="Week 1", value=1),
            discord.app_commands.Choice(name="Week 2", value=2),
            discord.app_commands.Choice(name="Week 3", value=3),
            discord.app_commands.Choice(name="Week 4", value=4),
            discord.app_commands.Choice(name="Week 5", value=5),
            discord.app_commands.Choice(name="Week 6", value=6),
        ]
    )
    @discord.app_commands.guild_only()
    async def post_singles_board(
        self, interaction: discord.Interaction, week: int = 1
    ) -> None:
        if not _is_admin(interaction):
            await interaction.response.send_message(
                "Only admins can post the singles board.",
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
            "post-singles-board: guild=%s channel=%s user=%s week=%s",
            interaction.guild_id, interaction.channel.id,
            interaction.user.id, week,
        )
        try:
            groups = await fetch_board_groups(week)
            png, render_hash = render_graphic((week, groups))
        except Exception:
            log.exception("post-singles-board: failed to fetch or render")
            await interaction.followup.send(
                "Could not load the Squabbit singles right now "
                "-- nothing was posted. Try again later.",
                ephemeral=True,
            )
            return
        channel = interaction.channel
        try:
            # One live copy per channel per week: drop this
            # channel's old post for this week first. The other
            # weeks' posts stay untouched.
            for guild_id, channel_id, message_id, _, post_week in (
                await db.list_singles_posts(self.bot.db_path)
            ):
                if channel_id != channel.id or post_week != week:
                    continue
                try:
                    old = await channel.fetch_message(message_id)
                    await old.delete()
                except Exception:
                    pass
                await db.remove_singles_post(
                    self.bot.db_path, guild_id=guild_id,
                    channel_id=channel_id, message_id=message_id,
                )
            message = await channel.send(
                content=post_content(week),
                file=_singles_file(png, week),
                allowed_mentions=discord.AllowedMentions.none(),
            )
            await db.add_singles_post(
                self.bot.db_path, guild_id=interaction.guild_id,
                channel_id=channel.id, message_id=message.id,
                render_hash=render_hash, week=week,
            )
        except Exception as exc:
            log.exception("post-singles-board: failed after defer")
            if isinstance(exc, discord.Forbidden):
                error_message = (
                    "Flight Bot doesn't have permission to post in "
                    "this channel — an admin needs to allow Send "
                    "Messages and Attach Files for the bot here."
                )
            else:
                error_message = (
                    "Something went wrong while posting the singles "
                    "board -- try again, and check the channel in "
                    "case a copy already went up."
                )
            try:
                await interaction.followup.send(error_message, ephemeral=True)
            except Exception:
                pass
            return
        log.info(
            "post-singles-board: posted message=%s channel=%s week=%s",
            message.id, channel.id, week,
        )
        await interaction.followup.send(
            f"Week {week} singles board posted -- it refreshes from "
            "Squabbit about every 15 minutes.",
            ephemeral=True,
        )

    @discord.app_commands.command(
        name="reset-singles-board",
        description=(
            "Forget this channel's tracked Singles board posts "
            "(admin only)."
        ),
    )
    @discord.app_commands.guild_only()
    async def reset_singles_board(
        self, interaction: discord.Interaction
    ) -> None:
        if not _is_admin(interaction):
            await interaction.response.send_message(
                "Only admins can reset the singles board.",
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
        for guild_id, channel_id, message_id, _, _ in (
            await db.list_singles_posts(self.bot.db_path)
        ):
            if channel_id != channel.id:
                continue
            try:
                old = await channel.fetch_message(message_id)
                await old.delete()
            except Exception:
                pass
            await db.remove_singles_post(
                self.bot.db_path, guild_id=guild_id,
                channel_id=channel_id, message_id=message_id,
            )
            cleared += 1
        log.info(
            "reset-singles-board: cleared %s channel=%s",
            cleared, channel.id,
        )
        if cleared:
            await interaction.followup.send(
                f"Cleared {cleared} tracked singles board post"
                f"{'s' if cleared != 1 else ''} from this channel. "
                "Run /post-singles-board to post a fresh one.",
                ephemeral=True,
            )
        else:
            await interaction.followup.send(
                "Nothing tracked in this channel — the singles "
                "board is already clear.",
                ephemeral=True,
            )


async def setup(bot: Any) -> None:
    await bot.add_cog(SinglesCog(bot))
