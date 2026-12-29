"""A side of a PC whose HA API connection closed without a goodbye: a crash, or a kill.

Over the HA API there is no broker with a Last Will. A tray app that was gone was noticed
only when its heartbeats stopped, and a service that was gone was not noticed at all.
"""

from __future__ import annotations

import asyncio
import json
from datetime import timedelta

import pytest
from homeassistant.auth.models import User
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import CoreState, HomeAssistant
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import (
    MockConfigEntry,
    async_fire_mqtt_message,
    async_fire_time_changed,
)
from pytest_homeassistant.typing import (
    MockHAClientWebSocket,
    MqttMockHAClient,
    WebSocketGenerator,
)

from custom_components.hass_agent.const import CONF_HA_API, CONF_USER_ID, DOMAIN
from custom_components.hass_agent.ws_commands import (
    CONNECTION_LOST_GRACE,
    SIDE_CONNECTIONS_KEY,
)

SERIAL = "0123456789abcdef0123456789abcdef"
OTHER = "ffffffffffffffffffffffffffffffff"
DEVICE = {"name": "MY-PC", "manufacturer": "v1k70rk4", "model": "HASS.Agent .NET10", "sw_version": "10.15.0"}
AVAILABILITY_TOPIC = f"hass.agent/devices/{SERIAL}/availability"
SERVICE_TOPIC = f"hass.agent/system/{SERIAL}/state"
SERVICE_STATUS = {"online": True, "commands": [["restart", "Restart", None]], "system_sensors": False}


@pytest.fixture
def expected_lingering_timers() -> bool:
    """The mocked MQTT client keeps a periodic timer of its own running after a test."""
    return True


async def _pc(hass: HomeAssistant, ha_api: bool) -> MockConfigEntry:
    assert await async_setup_component(hass, "http", {})
    data = {"device": DEVICE, "apis": {}}
    if ha_api:
        data[CONF_HA_API] = True
    entry = MockConfigEntry(domain=DOMAIN, unique_id=SERIAL, title="MY-PC", data=data)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


@pytest.fixture
async def ha_api_pc(hass: HomeAssistant, mqtt_mock: MqttMockHAClient) -> MockConfigEntry:
    """A PC on the HA API alone."""
    return await _pc(hass, ha_api=True)


@pytest.fixture
async def mqtt_pc(hass: HomeAssistant, mqtt_mock: MqttMockHAClient) -> MockConfigEntry:
    """An MQTT PC, which the integration also listens to on the HA API (the failover)."""
    return await _pc(hass, ha_api=False)


async def _connect_as(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, name: str, admin: bool = True
) -> tuple[MockHAClientWebSocket, User]:
    """A connection of the PC's, as its tray app or its service makes one, and the user it is made with."""
    user = await hass.auth.async_create_user(name, group_ids=["system-admin" if admin else "system-users"])
    refresh = await hass.auth.async_create_refresh_token(user, "https://example.com/")
    return await hass_ws_client(hass, access_token=hass.auth.async_create_access_token(refresh)), user


async def _connect(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, name: str, admin: bool = True
) -> MockHAClientWebSocket:
    return (await _connect_as(hass, hass_ws_client, name, admin))[0]


async def _fire(hass: HomeAssistant, client: MockHAClientWebSocket, event_type: str, data: dict) -> dict:
    await client.send_json_auto_id(
        {"type": "hass_agent/fire", "event_type": event_type, "event_data": {"serial_number": SERIAL, **data}}
    )
    result = await client.receive_json()
    await hass.async_block_till_done()
    return result


async def _service_says(hass: HomeAssistant, client: MockHAClientWebSocket, online: bool = True) -> None:
    result = await _fire(hass, client, "hass_agent_service_update", {"status": {**SERVICE_STATUS, "online": online}})
    assert result["success"] is True


async def _heartbeat(hass: HomeAssistant, client: MockHAClientWebSocket) -> None:
    assert (await _fire(hass, client, "hass_agent_availability", {"online": True}))["success"] is True


async def _close(hass: HomeAssistant, client: MockHAClientWebSocket, side: str) -> None:
    """The connection ends with no word before it, and Home Assistant has seen that it did."""
    live = hass.data[DOMAIN][SIDE_CONNECTIONS_KEY].live[(SERIAL, side)]
    before = len(live)
    await client.close()
    for _ in range(200):
        if len(live) < before:
            break
        await asyncio.sleep(0.01)
    assert len(live) == before - 1, "Home Assistant did not see the connection close"
    await hass.async_block_till_done()


async def _time_passes(hass: HomeAssistant, seconds: float) -> None:
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=seconds))
    await hass.async_block_till_done()


def _service(hass: HomeAssistant, entry: MockConfigEntry) -> dict:
    return hass.data[DOMAIN][entry.entry_id]["service"]


def _app_online(hass: HomeAssistant, entry: MockConfigEntry) -> bool:
    return bool(hass.data[DOMAIN][entry.entry_id].get("app_online", True))


def _waits(hass: HomeAssistant) -> dict:
    return hass.data[DOMAIN][SIDE_CONNECTIONS_KEY].waits


async def test_a_service_that_is_gone_without_a_word_is_away(
    hass: HomeAssistant, ha_api_pc: MockConfigEntry, hass_ws_client: WebSocketGenerator
) -> None:
    client = await _connect(hass, hass_ws_client, "service")
    await _service_says(hass, client)
    assert _service(hass, ha_api_pc)["online"] is True

    await _close(hass, client, "service")
    # Not at once: a lost connection is made again, and that takes the client ten seconds.
    await _time_passes(hass, CONNECTION_LOST_GRACE - 2)
    assert _service(hass, ha_api_pc)["online"] is True

    await _time_passes(hass, CONNECTION_LOST_GRACE + 1)
    # As the service says it itself when it stops: not running, and what it offers is kept.
    assert _service(hass, ha_api_pc) == {**SERVICE_STATUS, "online": False}
    assert _waits(hass) == {}


async def test_a_tray_app_that_is_gone_without_a_word_is_away_before_its_heartbeats_are_missed(
    hass: HomeAssistant, ha_api_pc: MockConfigEntry, hass_ws_client: WebSocketGenerator
) -> None:
    client = await _connect(hass, hass_ws_client, "tray")
    await _heartbeat(hass, client)
    assert _app_online(hass, ha_api_pc)

    await _close(hass, client, "tray_app")
    await _time_passes(hass, CONNECTION_LOST_GRACE - 2)
    assert _app_online(hass, ha_api_pc)

    await _time_passes(hass, CONNECTION_LOST_GRACE + 1)
    assert not _app_online(hass, ha_api_pc)
    # The timer of its last heartbeat has nothing left to do.
    assert hass.data[DOMAIN][ha_api_pc.entry_id]["availability_timeout"] is None


async def test_the_tray_app_that_announced_itself_counts_as_the_tray_app(
    hass: HomeAssistant, ha_api_pc: MockConfigEntry, hass_ws_client: WebSocketGenerator
) -> None:
    client = await _connect(hass, hass_ws_client, "tray")
    result = await _fire(hass, client, "hass_agent_device_update", {"device": DEVICE, "apis": {}})
    assert result["success"] is True

    await _close(hass, client, "tray_app")
    await _time_passes(hass, CONNECTION_LOST_GRACE + 1)

    assert not _app_online(hass, ha_api_pc)


async def test_a_side_that_is_back_on_a_new_connection_in_time_stays(
    hass: HomeAssistant, ha_api_pc: MockConfigEntry, hass_ws_client: WebSocketGenerator
) -> None:
    client = await _connect(hass, hass_ws_client, "service")
    await _service_says(hass, client)
    await _close(hass, client, "service")
    await _time_passes(hass, 10)

    # The reconnect: the same service, on a new connection.
    again = await _connect(hass, hass_ws_client, "service-again")
    await _service_says(hass, again)
    assert _waits(hass) == {}

    await _time_passes(hass, CONNECTION_LOST_GRACE * 3)
    assert _service(hass, ha_api_pc)["online"] is True


async def test_an_old_connection_that_closes_after_the_new_one_is_up_changes_nothing(
    hass: HomeAssistant, ha_api_pc: MockConfigEntry, hass_ws_client: WebSocketGenerator
) -> None:
    """A connection the PC gave up is seen closing here later, when its new one already runs."""
    old = await _connect(hass, hass_ws_client, "tray-old")
    await _heartbeat(hass, old)
    new = await _connect(hass, hass_ws_client, "tray-new")
    await _heartbeat(hass, new)

    await _close(hass, old, "tray_app")

    assert _waits(hass) == {}
    await _time_passes(hass, CONNECTION_LOST_GRACE + 1)
    assert _app_online(hass, ha_api_pc)

    # And when the last one goes as well, the tray app is away.
    await _close(hass, new, "tray_app")
    await _time_passes(hass, CONNECTION_LOST_GRACE * 2 + 2)
    assert not _app_online(hass, ha_api_pc)


async def test_the_service_closing_says_nothing_of_the_tray_app(
    hass: HomeAssistant, ha_api_pc: MockConfigEntry, hass_ws_client: WebSocketGenerator
) -> None:
    tray = await _connect(hass, hass_ws_client, "tray")
    await _heartbeat(hass, tray)
    service = await _connect(hass, hass_ws_client, "service")
    await _service_says(hass, service)

    await _close(hass, service, "service")
    await _time_passes(hass, CONNECTION_LOST_GRACE + 1)

    assert _service(hass, ha_api_pc)["online"] is False
    assert _app_online(hass, ha_api_pc)
    assert hass.data[DOMAIN][ha_api_pc.entry_id]["available"] is True


async def test_one_pc_that_is_gone_says_nothing_of_another(
    hass: HomeAssistant, ha_api_pc: MockConfigEntry, hass_ws_client: WebSocketGenerator
) -> None:
    other = MockConfigEntry(
        domain=DOMAIN, unique_id=OTHER, title="OTHER-PC", data={CONF_HA_API: True, "device": {**DEVICE, "name": "OTHER-PC"}, "apis": {}}
    )
    other.add_to_hass(hass)
    assert await hass.config_entries.async_setup(other.entry_id)
    await hass.async_block_till_done()
    # The other PC's service and tray app are there, heard on the bus.
    hass.bus.async_fire("hass_agent_service_update", {"serial_number": OTHER, "status": SERVICE_STATUS})
    hass.bus.async_fire("hass_agent_availability", {"serial_number": OTHER, "online": True})
    await hass.async_block_till_done()

    service = await _connect(hass, hass_ws_client, "service")
    await _service_says(hass, service)
    tray = await _connect(hass, hass_ws_client, "tray")
    await _heartbeat(hass, tray)
    await _close(hass, service, "service")
    await _close(hass, tray, "tray_app")
    await _time_passes(hass, CONNECTION_LOST_GRACE + 1)

    assert _service(hass, ha_api_pc)["online"] is False
    assert not _app_online(hass, ha_api_pc)
    assert _service(hass, other) == SERVICE_STATUS
    assert _app_online(hass, other)


async def test_a_tray_app_that_moved_to_the_broker_is_left_alone(
    hass: HomeAssistant, mqtt_pc: MockConfigEntry, hass_ws_client: WebSocketGenerator
) -> None:
    """After a failover the app goes back to MQTT and closes its HA API connection."""
    client = await _connect(hass, hass_ws_client, "tray")
    await _heartbeat(hass, client)
    async_fire_mqtt_message(hass, AVAILABILITY_TOPIC, "online")
    await hass.async_block_till_done()

    await _close(hass, client, "tray_app")
    await _time_passes(hass, CONNECTION_LOST_GRACE + 1)

    assert _app_online(hass, mqtt_pc)


async def test_a_service_that_moved_to_the_broker_is_left_alone(
    hass: HomeAssistant, mqtt_pc: MockConfigEntry, hass_ws_client: WebSocketGenerator
) -> None:
    client = await _connect(hass, hass_ws_client, "service")
    await _service_says(hass, client)
    async_fire_mqtt_message(hass, SERVICE_TOPIC, json.dumps(SERVICE_STATUS))
    await hass.async_block_till_done()

    await _close(hass, client, "service")
    await _time_passes(hass, CONNECTION_LOST_GRACE + 1)

    assert _service(hass, mqtt_pc)["online"] is True


async def test_a_service_back_on_the_ha_api_after_the_broker_is_watched_again(
    hass: HomeAssistant, mqtt_pc: MockConfigEntry, hass_ws_client: WebSocketGenerator
) -> None:
    async_fire_mqtt_message(hass, SERVICE_TOPIC, json.dumps(SERVICE_STATUS))
    await hass.async_block_till_done()
    # The broker is gone, and the service fails over to the HA API.
    client = await _connect(hass, hass_ws_client, "service")
    await _service_says(hass, client)

    await _close(hass, client, "service")
    await _time_passes(hass, CONNECTION_LOST_GRACE + 1)

    assert _service(hass, mqtt_pc)["online"] is False


async def test_a_connection_that_may_not_speak_for_the_pc_does_not_count(
    hass: HomeAssistant, ha_api_pc: MockConfigEntry, hass_ws_client: WebSocketGenerator
) -> None:
    """Anybody with a login can open a connection and name a PC: closing it must not take the PC's service down."""
    hass.bus.async_fire("hass_agent_service_update", {"serial_number": SERIAL, "status": SERVICE_STATUS})
    await hass.async_block_till_done()
    stranger = await _connect(hass, hass_ws_client, "stranger", admin=False)
    result = await _fire(hass, stranger, "hass_agent_service_update", {"status": {"online": True}})
    assert result["error"]["code"] == "unauthorized"

    await stranger.close()
    await hass.async_block_till_done()
    await _time_passes(hass, CONNECTION_LOST_GRACE + 1)

    assert _service(hass, ha_api_pc) == SERVICE_STATUS
    assert SIDE_CONNECTIONS_KEY not in hass.data[DOMAIN] or not hass.data[DOMAIN][SIDE_CONNECTIONS_KEY].live


async def test_a_connection_of_a_user_who_was_replaced_does_not_keep_the_side(
    hass: HomeAssistant, ha_api_pc: MockConfigEntry, hass_ws_client: WebSocketGenerator
) -> None:
    """Another user was approved for the PC: the old user's connection is open, and counts for nothing."""
    old, old_user = await _connect_as(hass, hass_ws_client, "old-user", admin=False)
    hass.config_entries.async_update_entry(ha_api_pc, data={**ha_api_pc.data, CONF_USER_ID: old_user.id})
    await _service_says(hass, old)

    new, new_user = await _connect_as(hass, hass_ws_client, "new-user", admin=False)
    hass.config_entries.async_update_entry(ha_api_pc, data={**ha_api_pc.data, CONF_USER_ID: new_user.id})
    await _service_says(hass, new)
    assert _service(hass, ha_api_pc)["online"] is True

    await _close(hass, new, "service")
    await _time_passes(hass, CONNECTION_LOST_GRACE + 1)

    assert _service(hass, ha_api_pc) == {**SERVICE_STATUS, "online": False}
    # The old connection is still open, and nothing it sends is taken any more.
    assert (await _fire(hass, old, "hass_agent_service_update", {"status": SERVICE_STATUS}))["error"]["code"] == "unauthorized"


async def test_a_connection_whose_user_is_still_the_pcs_keeps_the_side(
    hass: HomeAssistant, ha_api_pc: MockConfigEntry, hass_ws_client: WebSocketGenerator
) -> None:
    first, first_user = await _connect_as(hass, hass_ws_client, "first-user", admin=False)
    hass.config_entries.async_update_entry(ha_api_pc, data={**ha_api_pc.data, CONF_USER_ID: first_user.id})
    await _service_says(hass, first)
    second = await _connect(hass, hass_ws_client, "administrator")
    await _service_says(hass, second)

    # The administrator's connection closes: the first user's still keeps the side.
    await _close(hass, second, "service")
    assert _waits(hass) == {}
    await _time_passes(hass, CONNECTION_LOST_GRACE + 1)
    assert _service(hass, ha_api_pc)["online"] is True


async def test_a_side_that_said_goodbye_and_then_closed_is_told_nothing_twice(
    hass: HomeAssistant, ha_api_pc: MockConfigEntry, hass_ws_client: WebSocketGenerator
) -> None:
    client = await _connect(hass, hass_ws_client, "service")
    await _service_says(hass, client)
    await _service_says(hass, client, online=False)
    said = _service(hass, ha_api_pc)

    await _close(hass, client, "service")
    await _time_passes(hass, CONNECTION_LOST_GRACE + 1)

    # The very status it sent, not one made here in its place.
    assert _service(hass, ha_api_pc) is said


async def test_connections_closing_while_home_assistant_stops_take_no_pc_down(
    hass: HomeAssistant, ha_api_pc: MockConfigEntry, hass_ws_client: WebSocketGenerator
) -> None:
    client = await _connect(hass, hass_ws_client, "service")
    await _service_says(hass, client)

    hass.set_state(CoreState.stopping)
    await _close(hass, client, "service")

    assert _waits(hass) == {}
    assert _service(hass, ha_api_pc)["online"] is True


async def test_a_wait_does_not_outlive_home_assistant(
    hass: HomeAssistant, ha_api_pc: MockConfigEntry, hass_ws_client: WebSocketGenerator
) -> None:
    client = await _connect(hass, hass_ws_client, "service")
    await _service_says(hass, client)
    await _close(hass, client, "service")
    assert len(_waits(hass)) == 1

    hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
    await hass.async_block_till_done()

    assert _waits(hass) == {}
    await _time_passes(hass, CONNECTION_LOST_GRACE + 1)
    assert _service(hass, ha_api_pc)["online"] is True


async def test_a_pc_that_is_not_set_up_is_nobodys_to_take_down(
    hass: HomeAssistant, ha_api_pc: MockConfigEntry, hass_ws_client: WebSocketGenerator
) -> None:
    """The entry is unloaded while the wait runs: nothing is left to act on the word."""
    client = await _connect(hass, hass_ws_client, "service")
    await _service_says(hass, client)
    await _close(hass, client, "service")

    assert await hass.config_entries.async_unload(ha_api_pc.entry_id)
    await hass.async_block_till_done()
    await _time_passes(hass, CONNECTION_LOST_GRACE + 1)

    assert ha_api_pc.entry_id not in hass.data[DOMAIN]
    assert _waits(hass) == {}
