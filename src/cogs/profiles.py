"""/profile — each member records their first name, Golf+ username,
playing time (in Eastern Time), Golf+ handicap, and preferred tour.
Re-running the command updates the profile: the form is pre-filled
with the member's current values.

Flow (a Discord modal can only hold text inputs, so the tour picker is a
separate step): /profile sends an ephemeral message with a tour select and
a button. The button opens the modal for the text fields. Submitting
the modal saves everything at once.

Some members struggle with typing the command, so a crew/admin can also
post a persistent "Set Up Your Profile" button in a channel
(/post-profile-button). Tapping it sends the member the same ephemeral
setup message /profile sends — no typing, no command menu.

No timezone is collected anymore: everyone enters their playing window
in Eastern Time, and the roster reads in Eastern Time. Profiles saved
before this change stored their window in their own timezone — when
such a member re-opens the form, the stored window is converted to
Eastern once for the prefill, so nobody's playing time silently shifts.

Playing time is structured, not free text: the member enters the days
they usually play and a start–end window in Eastern Time. A modal holds
at most five text inputs, and the form uses all five (first name, Golf+
username, days, window, handicap) — nothing else can be added without
dropping a field.
"""
import discord
from discord import app_commands
from discord.ext import commands

from src import config, db
from src.availability import (
    format_clock,
    format_eastern_display,
    parse_window,
    prefill_window,
)
from src.validation import VALID_TOURS, format_handicap, parse_handicap


class ProfileModal(discord.ui.Modal):
    """The text fields of the profile form (timezone is not asked).

    ``target`` is the member the form is being filled in for — None
    means the person submitting it (the usual /profile flow); a
    crew/admin filling in someone else's profile passes that member
    here, and the save lands on their row, not the admin's.
    """

    def __init__(
        self,
        *,
        tour: str,
        existing: dict | None,
        target: discord.Member | None = None,
    ):
        title = (
            f"{target.display_name}'s GGA profile"[:45]
            if target
            else "Your GGA profile"
        )
        super().__init__(title=title)
        self.tour = tour
        self.target = target
        self.first_name_input = discord.ui.TextInput(
            label="First Name",
            placeholder="e.g. Cayden",
            default=(existing or {}).get("first_name", ""),
            required=True,
            max_length=32,
        )
        self.username_input = discord.ui.TextInput(
            label="Golf+ Username",
            placeholder="e.g. Alumec",
            default=(existing or {}).get("golfplus_username", ""),
            required=False,
            max_length=64,
        )
        self.days_input = discord.ui.TextInput(
            label="Days you usually play",
            placeholder="e.g. Weeknights",
            default=(existing or {}).get("avail_days", ""),
            required=True,
            max_length=64,
        )
        self.window_input = discord.ui.TextInput(
            label="Playing window (Eastern Time)",
            placeholder="e.g. 6pm-9pm ET",
            default=prefill_window(existing),
            required=True,
            max_length=32,
        )
        existing_handicap = (existing or {}).get("handicap")
        self.handicap_input = discord.ui.TextInput(
            label="Golf+ Handicap",
            placeholder="e.g. 12 or 12.5 (use +2 for a plus-handicap)",
            default="" if existing_handicap is None else format_handicap(existing_handicap),
            required=True,
            max_length=16,
        )
        self.add_item(self.first_name_input)
        self.add_item(self.username_input)
        self.add_item(self.days_input)
        self.add_item(self.window_input)
        self.add_item(self.handicap_input)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            first_name = self.first_name_input.value.strip()
            if not first_name:
                raise ValueError(
                    "First name is empty — enter your first name."
                )
            handicap = parse_handicap(self.handicap_input.value)
            days = self.days_input.value.strip()
            if not days:
                raise ValueError(
                    "Days are empty — enter something like Weeknights."
                )
            # The window is entered in Eastern Time — no conversion.
            start_min, end_min = parse_window(self.window_input.value)
        except ValueError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        eastern_display = format_eastern_display(
            days, format_clock(start_min), format_clock(end_min)
        )
        member_id = self.target.id if self.target else interaction.user.id
        member_name = (
            self.target.display_name
            if self.target
            else interaction.user.display_name
        )
        await db.upsert_profile(
            config.DB_PATH,
            discord_id=member_id,
            display_name=member_name,
            first_name=first_name,
            golfplus_username=self.username_input.value.strip(),
            timezone="",
            available_time=eastern_display,
            avail_days=days,
            avail_start_min=start_min,
            avail_end_min=end_min,
            handicap=handicap,
            preferred_tour=self.tour,
        )
        embed = discord.Embed(
            title=(
                f"{member_name}'s GGA profile is saved"
                if self.target
                else "Your GGA profile is saved"
            ),
            description=(
                f"Set by an admin — {member_name} can run /profile "
                "anytime to update it."
                if self.target
                else "Run /profile anytime to update it."
            ),
            colour=discord.Colour.green(),
        )
        embed.add_field(
            name="First Name",
            value=first_name,
            inline=False,
        )
        embed.add_field(
            name="Golf+ Username",
            value=self.username_input.value.strip() or "—",
            inline=False,
        )
        embed.add_field(
            name="Available playing time",
            value=eastern_display,
            inline=False,
        )
        embed.add_field(name="Golf+ Handicap", value=format_handicap(handicap), inline=True)
        embed.add_field(name="Preferred Tour", value=self.tour, inline=True)
        await interaction.response.send_message(embed=embed, ephemeral=True)


class TourSelect(discord.ui.Select):
    """Preferred-tour picker. The member's current tour is pre-selected."""

    def __init__(self, current: str | None):
        options = [
            discord.SelectOption(
                label="ProTour",
                description="No handicap — pure competition",
                default=(current == "ProTour"),
            ),
            discord.SelectOption(
                label="Accessible",
                description="Handicap-based, built for growth",
                default=(current == "Accessible"),
            ),
            discord.SelectOption(
                label="Both",
                description="Happy to play either tour",
                default=(current == "Both"),
            ),
        ]
        super().__init__(
            placeholder="Preferred Tour — ProTour, Accessible, or Both",
            options=options,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        # Shared by the profile and team setup views — both hold a
        # ``tour`` attribute that the open-modal button reads.
        view = self.view  # type: ignore[assignment]
        view.tour = self.values[0]
        await interaction.response.defer()


class ProfileSetupView(discord.ui.View):
    """Ephemeral setup message: pick a tour, then open the details modal."""

    def __init__(self, *, existing: dict | None, target=None):
        super().__init__(timeout=600)
        current = (existing or {}).get("preferred_tour")
        self.tour: str | None = current if current in VALID_TOURS else None
        self.existing = existing
        self.target = target
        self.add_item(TourSelect(current))

    @discord.ui.button(
        label="Enter first name, username, playing time & handicap",
        style=discord.ButtonStyle.primary,
    )
    async def open_modal(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if not self.tour:
            await interaction.response.send_message(
                "Pick a Preferred Tour from the menu first.",
                ephemeral=True,
            )
            return
        await interaction.response.send_modal(
            ProfileModal(
                tour=self.tour, existing=self.existing, target=self.target
            )
        )


class ProfileButtonView(discord.ui.View):
    """Persistent "Set Up Your Profile" button for a channel message.

    timeout=None plus a fixed custom_id so the button keeps working
    across bot restarts (re-registered in setup_hook). Tapping it sends
    the member the same ephemeral setup message /profile sends.
    """

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Set Up Your Profile",
        style=discord.ButtonStyle.primary,
        custom_id="gga_profile_setup_button",
    )
    async def open_setup(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await send_profile_setup(interaction)


async def send_profile_setup(interaction: discord.Interaction) -> None:
    """Send the ephemeral setup message (tour picker + open-modal button).

    Shared by /profile and the persistent setup button, so both open
    exactly the same form.
    """
    existing = await db.get_profile(config.DB_PATH, interaction.user.id)
    message = (
        "Set your GGA profile — pick your tour, then fill in the details. "
        "You can run /profile again anytime to change it."
    )
    if (
        existing
        and existing.get("avail_start_min") is None
        and existing.get("available_time")
    ):
        # Saved before structured times: the old free-text entry
        # cannot be split into days + a window, so ask them to
        # re-enter it instead of silently dropping it.
        message += (
            f"\n\nYour current playing time is saved as "
            f'"{existing["available_time"]}" — re-enter it below as '
            "days + a time window (Eastern Time)."
        )
    await interaction.response.send_message(
        message,
        view=ProfileSetupView(existing=existing),
        ephemeral=True,
    )


async def send_profile_setup_for(
    interaction: discord.Interaction, target: discord.Member
) -> None:
    """Same setup message as /profile, but for another member.

    Sent ephemerally to the admin who ran /setup-profile-for; the
    form is pre-filled from the target's profile and the save lands
    on their row, not the admin's.
    """
    existing = await db.get_profile(config.DB_PATH, target.id)
    message = (
        f"Set up {target.display_name}'s GGA profile — pick their tour, "
        "then fill in the details. This saves to their profile, not yours."
    )
    if (
        existing
        and existing.get("avail_start_min") is None
        and existing.get("available_time")
    ):
        # Saved before structured times: the old free-text entry
        # cannot be split into days + a window, so ask the admin to
        # re-enter it instead of silently dropping it.
        message += (
            f"\n\nTheir current playing time is saved as "
            f'"{existing["available_time"]}" — re-enter it below as '
            "days + a time window (Eastern Time)."
        )
    await interaction.response.send_message(
        message,
        view=ProfileSetupView(existing=existing, target=target),
        ephemeral=True,
    )


class ProfilesCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(
        name="profile",
        description="Set or update your first name, Golf+ username, playing time, handicap, and tour.",
    )
    async def profile(self, interaction: discord.Interaction) -> None:
        await send_profile_setup(interaction)

    @app_commands.command(
        name="setup-profile-for",
        description="Set up another member's GGA profile (crew/admin only).",
    )
    @app_commands.guild_only()
    async def setup_profile_for(
        self, interaction: discord.Interaction, member: discord.Member
    ) -> None:
        perms = interaction.user.guild_permissions  # type: ignore[union-attr]
        if not (perms.administrator or perms.manage_guild):
            await interaction.response.send_message(
                "Only crew/admins can set up profiles for other members.",
                ephemeral=True,
            )
            return
        if member.bot:
            await interaction.response.send_message(
                "Bots don't need a GGA profile.",
                ephemeral=True,
            )
            return
        await send_profile_setup_for(interaction, member)

    @app_commands.command(
        name="post-profile-button",
        description="Post the 'Set Up Your Profile' button in this channel (crew/admin only).",
    )
    @app_commands.guild_only()
    async def post_profile_button(
        self, interaction: discord.Interaction
    ) -> None:
        perms = interaction.user.guild_permissions  # type: ignore[union-attr]
        if not (perms.administrator or perms.manage_guild):
            await interaction.response.send_message(
                "Only crew/admins can post the profile button.",
                ephemeral=True,
            )
            return
        if interaction.channel is None:
            await interaction.response.send_message(
                "Could not find this channel — try again from a server channel.",
                ephemeral=True,
            )
            return
        embed = discord.Embed(
            title="Set up your GGA profile",
            description=(
                "Tap the button below and fill in your first name, Golf+ "
                "username, playing time (Eastern Time), handicap, and "
                "preferred tour. It takes about a minute, and you can "
                "update it anytime."
            ),
            colour=discord.Colour.green(),
        )
        await interaction.channel.send(embed=embed, view=ProfileButtonView())
        await interaction.response.send_message(
            "Profile button posted in this channel.",
            ephemeral=True,
        )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(ProfilesCog(bot))
