"""The cover of what a PC plays, over the HA API: handed to the player, kept off the bus.

As an event the recorder took it for one to store: a warning in Home Assistant's log for
every cover over 32 KB ("Event data for hass_agent_media_thumbnail exceed maximum size"),
and a row in the database for every smaller one.
"""

from __future__ import annotations

import base64
from datetime import timedelta
from http import HTTPStatus

import pytest
from homeassistant.const import MATCH_ALL
from homeassistant.core import HomeAssistant
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import (
    MockConfigEntry,
    async_capture_events,
    async_fire_time_changed,
)

from custom_components.hass_agent.const import (
    CONF_HA_API,
    CONF_USER_ID,
    DOMAIN,
    MAX_THUMBNAIL_BYTES,
)

SERIAL = "0123456789abcdef0123456789abcdef"
OTHER = "ffffffffffffffffffffffffffffffff"
DEVICE = {"name": "MY-PC", "manufacturer": "v1k70rk4", "model": "HASS.Agent .NET10", "sw_version": "10.14.1"}
PLAYER = "media_player.my_pc"

# The start of a JPEG and of a PNG, with something after it: the player tells the kind of a
# cover by its first bytes and hands the rest on as it is.
JPEG = b"\xff\xd8\xff\xe0" + b"the cover of a record" * 40
PNG = b"\x89PNG\r\n\x1a\n" + b"the cover of another record" * 40


@pytest.fixture
def expected_lingering_timers() -> bool:
    """The mocked MQTT client keeps a periodic timer of its own running after a test."""
    return True


async def _user_client(hass, hass_ws_client, name: str):
    user = await hass.auth.async_create_user(name, group_ids=["system-users"])
    refresh = await hass.auth.async_create_refresh_token(user, "https://example.com/")
    token = hass.auth.async_create_access_token(refresh)
    return await hass_ws_client(hass, access_token=token), user


async def _pc(hass: HomeAssistant, user_id: str, serial: str = SERIAL, name: str = "MY-PC") -> MockConfigEntry:
    """An HA API PC with a user of its own, whose tray app is up and reports a playing player."""
    entry = await _set_up(hass, user_id, serial, name)
    await _player(hass, entry)
    return entry


async def _set_up(hass: HomeAssistant, user_id: str, serial: str = SERIAL, name: str = "MY-PC") -> MockConfigEntry:
    """The PC as it is right after Home Assistant started: set up, its player not there yet."""
    assert await async_setup_component(hass, "http", {})
    device = {**DEVICE, "name": name}
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=serial,
        title=name,
        data={CONF_HA_API: True, CONF_USER_ID: user_id, "device": device, "apis": {}},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=3))
    await hass.async_block_till_done()
    return entry


async def _player(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """The PC says it has a media player, which brings the entity, and that it plays."""
    hass.bus.async_fire(
        "hass_agent_device_update",
        {"serial_number": entry.unique_id, "device": entry.data["device"], "apis": {"media_player": True}},
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    hass.data[DOMAIN][entry.entry_id]["app_online"] = True
    async_dispatcher_send(hass, f"hass_agent_media_state_{entry.entry_id}", {"state": "playing", "volume": 20})
    await hass.async_block_till_done()


async def _send(client, serial: str, **thumbnail: str | None) -> dict:
    await client.send_json_auto_id({"type": "hass_agent/media_thumbnail", "serial_number": serial, **thumbnail})
    return await client.receive_json()


async def _cover(hass_client, entity_id: str = PLAYER) -> tuple[int, str | None, bytes]:
    client = await hass_client()
    response = await client.get(f"/api/media_player_proxy/{entity_id}")
    return response.status, response.headers.get("Content-Type"), await response.read()


def _has_cover(hass: HomeAssistant, entity_id: str = PLAYER) -> bool:
    return "entity_picture" in hass.states.get(entity_id).attributes


async def test_a_cover_goes_to_the_player_and_not_on_the_bus(
    hass: HomeAssistant, mqtt_mock, hass_ws_client, hass_client
) -> None:
    client, user = await _user_client(hass, hass_ws_client, "pc-user")
    await _pc(hass, user.id)
    assert not _has_cover(hass)
    events = async_capture_events(hass, MATCH_ALL)

    result = await _send(client, SERIAL, thumbnail=base64.b64encode(JPEG).decode())
    await hass.async_block_till_done()

    assert result["success"]
    assert _has_cover(hass)
    assert await _cover(hass_client) == (HTTPStatus.OK, "image/jpeg", JPEG)
    # The cover went to the player alone: no event carries it, so the recorder has nothing
    # to store or to warn about. What is on the bus is the player's new state.
    encoded = base64.b64encode(JPEG).decode()
    assert all(encoded not in str(event.data) for event in events)
    assert {event.event_type for event in events} == {"state_changed"}

    # The next track's cover replaces it.
    assert (await _send(client, SERIAL, thumbnail=base64.b64encode(PNG).decode()))["success"]
    await hass.async_block_till_done()
    assert await _cover(hass_client) == (HTTPStatus.OK, "image/png", PNG)


@pytest.mark.parametrize("nothing", [{}, {"thumbnail": None}, {"thumbnail": ""}], ids=["left out", "null", "empty"])
async def test_a_message_without_a_cover_takes_the_cover_off(
    hass: HomeAssistant, mqtt_mock, hass_ws_client, nothing: dict
) -> None:
    client, user = await _user_client(hass, hass_ws_client, "pc-user")
    await _pc(hass, user.id)
    assert (await _send(client, SERIAL, thumbnail=base64.b64encode(JPEG).decode()))["success"]
    await hass.async_block_till_done()
    assert _has_cover(hass)

    result = await _send(client, SERIAL, **nothing)
    await hass.async_block_till_done()

    assert result["success"]
    assert not _has_cover(hass)


async def test_a_pc_cannot_send_a_cover_for_another_pc(hass: HomeAssistant, mqtt_mock, hass_ws_client) -> None:
    client, user = await _user_client(hass, hass_ws_client, "pc-user")
    await _pc(hass, user.id)
    await _pc(hass, "someone-else", serial=OTHER, name="OTHER-PC")

    result = await _send(client, OTHER, thumbnail=base64.b64encode(JPEG).decode())
    await hass.async_block_till_done()

    assert result["error"]["code"] == "unauthorized"
    assert not _has_cover(hass, "media_player.other_pc")
    assert not _has_cover(hass)


@pytest.mark.parametrize(
    "thumbnail",
    [
        "not base64 !!",
        base64.b64encode(JPEG + bytes(MAX_THUMBNAIL_BYTES + 1 - len(JPEG))).decode(),
        base64.b64encode(JPEG + bytes(MAX_THUMBNAIL_BYTES * 2)).decode(),
    ],
    ids=["not base64", "one byte too large", "far too large"],
)
async def test_a_cover_that_cannot_be_read_is_refused_and_the_last_one_stays(
    hass: HomeAssistant, mqtt_mock, hass_ws_client, hass_client, thumbnail: str
) -> None:
    client, user = await _user_client(hass, hass_ws_client, "pc-user")
    await _pc(hass, user.id)
    assert (await _send(client, SERIAL, thumbnail=base64.b64encode(JPEG).decode()))["success"]
    await hass.async_block_till_done()

    result = await _send(client, SERIAL, thumbnail=thumbnail)
    await hass.async_block_till_done()

    assert result["error"]["code"] == "invalid_format"
    assert await _cover(hass_client) == (HTTPStatus.OK, "image/jpeg", JPEG)


async def test_the_largest_cover_the_client_sends_is_taken(
    hass: HomeAssistant, mqtt_mock, hass_ws_client, hass_client
) -> None:
    client, user = await _user_client(hass, hass_ws_client, "pc-user")
    await _pc(hass, user.id)
    largest = b"\xff\xd8\xff" + bytes(MAX_THUMBNAIL_BYTES - 3)

    result = await _send(client, SERIAL, thumbnail=base64.b64encode(largest).decode())
    await hass.async_block_till_done()

    assert result["success"]
    assert await _cover(hass_client) == (HTTPStatus.OK, "image/jpeg", largest)


@pytest.mark.parametrize("how", ["command", "event"])
async def test_a_cover_that_comes_before_the_player_is_there_is_the_player_s_when_it_is(
    hass: HomeAssistant, mqtt_mock, hass_ws_client, hass_client, how: str
) -> None:
    # The PC sends a cover once, right after it connects, and not again while the same
    # thing plays. A player that was still being added then would stay without a cover.
    client, user = await _user_client(hass, hass_ws_client, "pc-user")
    entry = await _set_up(hass, user.id)
    assert hass.states.get(PLAYER) is None
    encoded = base64.b64encode(JPEG).decode()

    if how == "command":
        result = await _send(client, SERIAL, thumbnail=encoded)
    else:
        await client.send_json_auto_id(
            {
                "type": "hass_agent/fire",
                "event_type": "hass_agent_media_thumbnail",
                "event_data": {"serial_number": SERIAL, "thumbnail": encoded},
            }
        )
        result = await client.receive_json()
    await hass.async_block_till_done()
    assert result["success"]

    await _player(hass, entry)

    assert _has_cover(hass)
    assert await _cover(hass_client) == (HTTPStatus.OK, "image/jpeg", JPEG)


async def test_a_cover_taken_off_before_the_player_is_there_stays_off(
    hass: HomeAssistant, mqtt_mock, hass_ws_client
) -> None:
    client, user = await _user_client(hass, hass_ws_client, "pc-user")
    entry = await _set_up(hass, user.id)
    assert (await _send(client, SERIAL, thumbnail=base64.b64encode(JPEG).decode()))["success"]
    assert (await _send(client, SERIAL))["success"]
    await hass.async_block_till_done()

    await _player(hass, entry)

    assert not _has_cover(hass)


async def test_the_subscription_names_the_commands_that_take_a_picture(
    hass: HomeAssistant, mqtt_mock, hass_ws_client
) -> None:
    client, user = await _user_client(hass, hass_ws_client, "pc-user")
    await _pc(hass, user.id)

    await client.send_json_auto_id({"type": "hass_agent/subscribe", "serial_number": SERIAL})
    answer = await client.receive_json()

    # A client goes by this list: the cover is sent with the command only when it is here.
    assert answer["success"]
    assert answer["result"] == {"commands": ["hass_agent/media_thumbnail", "hass_agent/screenshot"]}


async def test_an_older_client_s_event_still_sets_the_cover(
    hass: HomeAssistant, mqtt_mock, hass_ws_client, hass_client
) -> None:
    client, user = await _user_client(hass, hass_ws_client, "pc-user")
    await _pc(hass, user.id)

    await client.send_json_auto_id(
        {
            "type": "hass_agent/fire",
            "event_type": "hass_agent_media_thumbnail",
            "event_data": {"serial_number": SERIAL, "thumbnail": base64.b64encode(JPEG).decode()},
        }
    )
    assert (await client.receive_json())["success"]
    await hass.async_block_till_done()

    assert await _cover(hass_client) == (HTTPStatus.OK, "image/jpeg", JPEG)
