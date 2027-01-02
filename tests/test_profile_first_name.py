"""First Name in Profile Setup: the modal asks it, the submit stores
it, and the saved-profile surfaces show it.

Cayden asked (2027-01-01) for new members to be asked their first
name in profile setup. The modal had one free text-input slot (four
of Discord's five), so First Name rides first in the form.
"""
import asyncio
import os
import tempfile

import discord
import pytest

from src import db
from src.cogs import profiles as profiles_cog
from src.cogs import roster as roster_cog


def run(coro):
    return asyncio.run(coro)


@pytest.fixture()
def db_path():
    with tempfile.TemporaryDirectory() as tmp:
        yield os.path.join(tmp, "test.db")


class _FakeResponse:
    def __init__(self):
        self.sent = []

    async def send_message(self, content=None, **kwargs):
        self.sent.append((content, kwargs))


class _FakeUser:
    def __init__(self):
        self.id = 123
        self.display_name = "Alumec"


class _FakeInteraction:
    def __init__(self):
        self.user = _FakeUser()
        self.response = _FakeResponse()


def _filled_modal(**overrides):
    modal = profiles_cog.ProfileModal(tour="ProTour", existing=None)
    values = {
        "first_name_input": "Cayden",
        "username_input": "Alumec",
        "days_input": "Weeknights",
        "window_input": "6pm-9pm",
        "handicap_input": "12",
    }
    values.update(overrides)
    for attr, value in values.items():
        getattr(modal, attr)._value = value
    return modal


def test_modal_asks_first_name_first_and_required():
    modal = profiles_cog.ProfileModal(tour="ProTour", existing=None)
    assert len(modal.children) == 5
    first = modal.children[0]
    assert isinstance(first, discord.ui.TextInput)
    assert first.label == "First Name"
    assert first.required is True
    assert first.style == discord.TextStyle.short
    assert modal.first_name_input is first


def test_modal_submit_stores_first_name(db_path, monkeypatch):
    monkeypatch.setattr(profiles_cog.config, "DB_PATH", db_path)
    run(db.init_db(db_path))
    interaction = _FakeInteraction()
    asyncio.run(_filled_modal().on_submit(interaction))

    profile = run(db.get_profile(db_path, 123))
    assert profile is not None
    assert profile["first_name"] == "Cayden"
    # The saved-profile card the member sees carries the first name.
    _, kwargs = interaction.response.sent[0]
    fields = {f.name: f.value for f in kwargs["embed"].fields}
    assert fields["First Name"] == "Cayden"


def test_modal_submit_trims_first_name(db_path, monkeypatch):
    monkeypatch.setattr(profiles_cog.config, "DB_PATH", db_path)
    run(db.init_db(db_path))
    modal = _filled_modal(first_name_input="  Cayden  ")
    asyncio.run(modal.on_submit(_FakeInteraction()))
    assert run(db.get_profile(db_path, 123))["first_name"] == "Cayden"


def test_modal_submit_blank_first_name_saves_nothing(db_path, monkeypatch):
    monkeypatch.setattr(profiles_cog.config, "DB_PATH", db_path)
    run(db.init_db(db_path))
    interaction = _FakeInteraction()
    modal = _filled_modal(first_name_input="   ")
    asyncio.run(modal.on_submit(interaction))
    assert run(db.get_profile(db_path, 123)) is None
    content, kwargs = interaction.response.sent[0]
    assert "First name is empty" in content
    assert kwargs["ephemeral"] is True


def test_modal_prefills_saved_first_name_for_editing():
    modal = profiles_cog.ProfileModal(
        tour="Both", existing={"first_name": "Cayden"}
    )
    assert modal.first_name_input.default == "Cayden"


def test_roster_line_shows_first_name():
    profile = {
        "display_name": "Alumec",
        "first_name": "Cayden",
        "golfplus_username": "Alumec",
        "available_time": "Weeknights 6pm–9pm ET",
        "handicap": 12.5,
        "preferred_tour": "ProTour",
    }
    assert roster_cog.roster_line(profile) == (
        "**Alumec** (Cayden) — Golf+ Alumec | "
        "Weeknights 6pm–9pm ET | HCP 12.5 | ProTour"
    )


def test_roster_line_omits_empty_first_name():
    # Profiles saved before the field existed have no first name —
    # their roster line keeps the old shape, no empty parentheses.
    profile = {
        "display_name": "Alumec",
        "first_name": "",
        "golfplus_username": "Alumec",
        "available_time": "Weeknights 6pm–9pm ET",
        "handicap": 12.5,
        "preferred_tour": "ProTour",
    }
    assert roster_cog.roster_line(profile) == (
        "**Alumec** — Golf+ Alumec | "
        "Weeknights 6pm–9pm ET | HCP 12.5 | ProTour"
    )
