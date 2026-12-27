"""After a start of Home Assistant a PC's tray app and its service are heard one after the other.

What the first one says is half of the picture. The entities of the other one were taken
out of Home Assistant on that half and made again a moment later: an automation starting
in between found no such entity.
"""

from __future__ import annotations

import asyncio
import json
from datetime import timedelta
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import (
    MockConfigEntry,
    async_fire_mqtt_message,
    async_fire_time_changed,
)
from pytest_homeassistant.typing import MqttMockHAClient

from custom_components.hass_agent import OTHER_SIDE_GRACE
from custom_components.hass_agent.const import CONF_HA_API, DOMAIN

SERIAL = "0123456789abcdef0123456789abcdef"
DEVICE = {"name": "MY-PC", "manufacturer": "v1k70rk4", "model": "HASS.Agent .NET10", "sw_version": "10.15.0"}

# The tray app: what needs the user's session.
TRAY_APP = {
    "media_player": True,
    "system_sensors": True,
    "standard_sensors": [{"key": "idle_time_seconds", "name": "Idle time"}],
    "buttons": True,
    "commands": [{"name": "lock", "display_name": "Lock"}, {"name": "screenshot", "display_name": "Screenshot"}],
}
# The service: what runs without anyone logged in.
SERVICE = {
    "online": True,
    "system_sensors": True,
    "standard_sensors": [{"key": "battery_level", "name": "Battery"}],
    "commands": [{"name": "shutdown", "display_name": "Shut down"}],
}

IDLE = "sensor.my_pc_idle_time"
BATTERY = "sensor.my_pc_battery"
LOCK = "button.my_pc_lock"
SHUTDOWN = "button.my_pc_shut_down"
PLAYER = "media_player.my_pc"
# The picture the Screenshot button fills.
PICTURE = "image.my_pc_screenshot"
SCREENSHOT = "button.my_pc_screenshot"
TRAY_APPS = (IDLE, LOCK, SCREENSHOT, PLAYER, PICTURE)
SERVICES = (BATTERY, SHUTDOWN)


@pytest.fixture
def expected_lingering_timers() -> bool:
    """The mocked MQTT client keeps a periodic timer of its own running after a test."""
    return True


async def _pc(hass: HomeAssistant, **data) -> MockConfigEntry:
    assert await async_setup_component(hass, "http", {})
    entry = MockConfigEntry(domain=DOMAIN, unique_id=SERIAL, title="MY-PC", data={"device": DEVICE, "apis": {}, **data})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


@pytest.fixture
async def pc(hass: HomeAssistant, mqtt_mock: MqttMockHAClient) -> MockConfigEntry:
    """A PC set up over MQTT that now speaks over the HA API: nothing is kept for a start."""
    return await _pc(hass)


async def _tray_app(hass: HomeAssistant, apis: dict = TRAY_APP) -> None:
    hass.bus.async_fire("hass_agent_device_update", {"serial_number": SERIAL, "device": DEVICE, "apis": apis})
    await hass.async_block_till_done(wait_background_tasks=True)


async def _service(hass: HomeAssistant, status: dict = SERVICE) -> None:
    hass.bus.async_fire("hass_agent_service_update", {"serial_number": SERIAL, "status": status})
    await hass.async_block_till_done(wait_background_tasks=True)


async def _start_again(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Home Assistant starts again: the entry is set up anew and has heard nobody yet."""
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()


def _removed(hass: HomeAssistant) -> list[str]:
    """The entity ids taken out of the registry from now on."""
    removed: list[str] = []

    @callback
    def _on_registry(event: Event) -> None:
        if event.data["action"] == "remove":
            removed.append(event.data["entity_id"])

    hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, _on_registry)
    return removed


def _is_placeholder(hass: HomeAssistant, entity_id: str) -> bool:
    state = hass.states.get(entity_id)
    return state is not None and state.state == "unavailable" and state.attributes.get("restored") is True


async def test_the_service_speaking_first_leaves_what_the_tray_app_has(hass: HomeAssistant, pc: MockConfigEntry) -> None:
    await _tray_app(hass)
    await _service(hass)
    for entity_id in (*TRAY_APPS, *SERVICES):
        assert hass.states.get(entity_id) is not None, entity_id

    await _start_again(hass, pc)
    removed = _removed(hass)

    await _service(hass)
    # The service's own are alive, the tray app's wait in the registry: an automation
    # that starts now finds them, unavailable.
    assert removed == []
    for entity_id in SERVICES:
        assert not _is_placeholder(hass, entity_id), entity_id
    for entity_id in TRAY_APPS:
        assert _is_placeholder(hass, entity_id), entity_id

    # Saying it a second time makes it no more than one voice.
    await _service(hass)
    assert removed == []

    await _tray_app(hass)
    assert removed == []
    for entity_id in (*TRAY_APPS, *SERVICES):
        assert not _is_placeholder(hass, entity_id), entity_id


async def test_the_tray_app_speaking_first_leaves_what_the_service_has(hass: HomeAssistant, pc: MockConfigEntry) -> None:
    await _tray_app(hass)
    await _service(hass)

    await _start_again(hass, pc)
    removed = _removed(hass)

    await _tray_app(hass)
    assert removed == []
    for entity_id in TRAY_APPS:
        assert not _is_placeholder(hass, entity_id), entity_id
    for entity_id in SERVICES:
        assert _is_placeholder(hass, entity_id), entity_id

    # Saying it a second time makes it no more than one voice.
    await _tray_app(hass)
    assert removed == []

    await _service(hass)
    assert removed == []
    for entity_id in (*TRAY_APPS, *SERVICES):
        assert not _is_placeholder(hass, entity_id), entity_id


async def test_a_pc_on_the_ha_api_alone_keeps_the_services_from_its_own_setup_on(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient
) -> None:
    entry = await _pc(hass, **{CONF_HA_API: True})
    await _tray_app(hass)
    await _service(hass)

    # Such an entry keeps what the tray app said last, and is set up with it: that is
    # nobody's word in this run, and says nothing about the service.
    removed = _removed(hass)
    await _start_again(hass, entry)
    assert removed == []
    assert _is_placeholder(hass, BATTERY)
    assert _is_placeholder(hass, SHUTDOWN)

    await _service(hass)
    await _tray_app(hass)
    assert removed == []
    assert not _is_placeholder(hass, BATTERY)


async def test_with_both_heard_what_nobody_names_goes_at_once(hass: HomeAssistant, pc: MockConfigEntry) -> None:
    await _tray_app(hass)
    await _service(hass)
    await _start_again(hass, pc)
    removed = _removed(hass)

    # Unticked on the PC while Home Assistant was down.
    await _service(hass, {**SERVICE, "standard_sensors": [], "system_sensors": False, "commands": []})
    assert removed == []
    await _tray_app(hass)
    assert sorted(removed) == sorted([SHUTDOWN, BATTERY])
    assert hass.states.get(BATTERY) is None
    assert hass.states.get(IDLE) is not None


async def test_over_mqtt_a_service_with_nothing_to_say_still_makes_both_heard(
    hass: HomeAssistant, pc: MockConfigEntry, mqtt_mock: MqttMockHAClient
) -> None:
    tray_app = json.dumps({"serial_number": SERIAL, "device": DEVICE, "apis": TRAY_APP})
    async_fire_mqtt_message(hass, f"hass.agent/devices/{SERIAL}", tray_app)
    async_fire_mqtt_message(hass, f"hass.agent/system/{SERIAL}/state", json.dumps(SERVICE))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(BATTERY) is not None

    await _start_again(hass, pc)
    removed = _removed(hass)

    # The retained messages of a start: the tray app's, then a service that is stopped and
    # offers nothing. Its word changes nothing by itself, and it is the second voice.
    async_fire_mqtt_message(hass, f"hass.agent/devices/{SERIAL}", tray_app)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert removed == []
    async_fire_mqtt_message(hass, f"hass.agent/system/{SERIAL}/state", json.dumps({"online": False}))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert sorted(removed) == sorted([SHUTDOWN, BATTERY])


async def test_a_pc_with_the_tray_app_alone_is_tidied_up_when_the_services_time_is_over(
    hass: HomeAssistant, pc: MockConfigEntry
) -> None:
    await _tray_app(hass)
    await _service(hass)
    await _start_again(hass, pc)
    removed = _removed(hass)

    # The service was uninstalled: only the tray app comes back.
    await _tray_app(hass)
    assert removed == []

    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=OTHER_SIDE_GRACE - 1))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert removed == []

    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=OTHER_SIDE_GRACE + 1))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert sorted(removed) == sorted([SHUTDOWN, BATTERY])
    assert hass.states.get(IDLE) is not None

    # From then on a sensor unticked in the tray app goes at once.
    await _tray_app(hass, {**TRAY_APP, "standard_sensors": [{"key": "cpu_usage", "name": "CPU usage"}]})
    assert sorted(removed) == sorted([SHUTDOWN, BATTERY, IDLE])
    assert hass.states.get("sensor.my_pc_cpu_usage") is not None


async def test_a_pc_with_the_service_alone_keeps_the_tray_apps_other_things(hass: HomeAssistant, pc: MockConfigEntry) -> None:
    await _tray_app(hass)
    await _service(hass)
    await _start_again(hass, pc)
    removed = _removed(hass)

    # Nobody is logged in on the PC: the service alone, for as long as it lasts.
    await _service(hass)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=OTHER_SIDE_GRACE + 1))
    await hass.async_block_till_done(wait_background_tasks=True)

    # Sensors and buttons can come from either side, so the ones nobody names go. The
    # media player and the picture are the tray app's alone: they stay until the tray app
    # says otherwise.
    assert sorted(removed) == sorted([LOCK, SCREENSHOT, IDLE])
    assert _is_placeholder(hass, PLAYER)
    assert _is_placeholder(hass, PICTURE)

    await _tray_app(hass, {**TRAY_APP, "media_player": False, "commands": [{"name": "lock", "display_name": "Lock"}]})
    assert sorted(removed) == sorted([LOCK, SCREENSHOT, IDLE, PLAYER, PICTURE])
    assert hass.states.get(PLAYER) is None
    assert hass.states.get(PICTURE) is None


async def test_the_wait_for_the_other_side_ends_with_the_entry(hass: HomeAssistant, pc: MockConfigEntry) -> None:
    cancelled: list[float] = []

    def _call_later(_hass, delay, _action):
        return lambda: cancelled.append(delay)

    with patch("custom_components.hass_agent.async_call_later", side_effect=_call_later) as call_later:
        await _tray_app(hass)
        waits = [call for call in call_later.call_args_list if call.args[1] == OTHER_SIDE_GRACE]
        assert len(waits) == 1
        # A second word of the same side starts no second wait.
        await _tray_app(hass)
        assert len([call for call in call_later.call_args_list if call.args[1] == OTHER_SIDE_GRACE]) == 1

        assert await hass.config_entries.async_unload(pc.entry_id)
        await hass.async_block_till_done()

    assert cancelled.count(OTHER_SIDE_GRACE) == 1


async def test_a_failed_unload_leaves_the_wait_running(hass: HomeAssistant, pc: MockConfigEntry) -> None:
    cancelled: list[float] = []

    def _call_later(_hass, delay, _action):
        return lambda: cancelled.append(delay)

    with patch("custom_components.hass_agent.async_call_later", side_effect=_call_later):
        await _tray_app(hass)
        # The entry stays as it is, so the time the service has goes on.
        with patch.object(hass.config_entries, "async_unload_platforms", AsyncMock(return_value=False)):
            assert not await hass.config_entries.async_unload(pc.entry_id)
        await hass.async_block_till_done()

    assert OTHER_SIDE_GRACE not in cancelled


async def _unload_with_the_wait_ending_on_the_way(hass: HomeAssistant, entry: MockConfigEntry, unloads: bool) -> bool:
    """Unload the entry; the time the tray app has runs out while its platforms are being unloaded."""
    waits = []

    def _call_later(_hass, delay, action):
        if delay == OTHER_SIDE_GRACE:
            waits.append(action)
        return lambda: None

    with patch("custom_components.hass_agent.async_call_later", side_effect=_call_later):
        # The service alone: the wait starts, with nothing known of the tray app.
        await _service(hass)
        assert len(waits) == 1
        unload_platforms = hass.config_entries.async_unload_platforms

        async def _slow_unload(config_entry, platforms) -> bool:
            # No work is started for an entry on its way out.
            with patch("custom_components.hass_agent.handle_apis_changed") as worker:
                waits[0](dt_util.utcnow())
                await asyncio.sleep(0)
            assert worker.call_count == 0
            return await unload_platforms(config_entry, platforms) if unloads else False

        with patch.object(hass.config_entries, "async_unload_platforms", _slow_unload):
            unloaded = await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
    return unloaded


async def test_the_wait_ending_while_the_entry_is_unloaded_removes_nothing(hass: HomeAssistant, pc: MockConfigEntry) -> None:
    await _tray_app(hass)
    await _service(hass)
    await _start_again(hass, pc)
    removed = _removed(hass)

    assert await _unload_with_the_wait_ending_on_the_way(hass, pc, unloads=True)
    assert removed == []


async def test_the_wait_ending_during_an_unload_that_fails_is_made_up_for(hass: HomeAssistant, pc: MockConfigEntry) -> None:
    await _tray_app(hass)
    await _service(hass)
    await _start_again(hass, pc)
    removed = _removed(hass)

    # The entry stays, and the service has had its time alone: tidied up as it would have been.
    assert not await _unload_with_the_wait_ending_on_the_way(hass, pc, unloads=False)
    assert sorted(removed) == sorted([LOCK, SCREENSHOT, IDLE])


async def test_while_the_entry_is_unloaded_no_sensor_or_button_leaves_the_registry(
    hass: HomeAssistant, pc: MockConfigEntry
) -> None:
    await _tray_app(hass)
    await _service(hass)
    removed = _removed(hass)

    # Both sides are known, so a shorter list would be tidied up at once. Here its work
    # is under way when the unload has begun.
    hass.data[DOMAIN][pc.entry_id]["unloading"] = True
    await _tray_app(hass, {**TRAY_APP, "standard_sensors": [], "commands": [{"name": "screenshot", "display_name": "Screenshot"}]})
    assert removed == []


async def test_a_wait_of_before_a_reload_does_nothing_to_the_entry_set_up_after_it(
    hass: HomeAssistant, pc: MockConfigEntry
) -> None:
    await _tray_app(hass)
    await _service(hass)
    await _start_again(hass, pc)

    waits = []

    def _call_later(_hass, delay, action):
        if delay == OTHER_SIDE_GRACE:
            waits.append(action)
        return lambda: None

    with patch("custom_components.hass_agent.async_call_later", side_effect=_call_later):
        # The service alone: the wait starts, with nothing known of the tray app.
        await _service(hass)
        assert len(waits) == 1
        # A cancellation that came too late for it, as when a word arrives mid-unload.
        await _start_again(hass, pc)
        await _service(hass)
        await _tray_app(hass)

    removed = _removed(hass)
    waits[0](dt_util.utcnow())
    await hass.async_block_till_done(wait_background_tasks=True)
    assert removed == []
    for entity_id in (*TRAY_APPS, *SERVICES):
        assert not _is_placeholder(hass, entity_id), entity_id


async def test_a_service_that_only_says_it_is_stopped_starts_no_wait(
    hass: HomeAssistant, pc: MockConfigEntry, mqtt_mock: MqttMockHAClient
) -> None:
    await _tray_app(hass)
    await _service(hass)
    await _start_again(hass, pc)
    removed = _removed(hass)

    # The PC is off. All the broker has kept is the service's last word: not running.
    async_fire_mqtt_message(hass, f"hass.agent/system/{SERIAL}/state", json.dumps({"online": False}))
    await hass.async_block_till_done(wait_background_tasks=True)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=OTHER_SIDE_GRACE + 1))
    await hass.async_block_till_done(wait_background_tasks=True)

    # Nobody said what the PC has: everything waits for it, unavailable.
    assert removed == []
    for entity_id in (*TRAY_APPS, *SERVICES):
        assert _is_placeholder(hass, entity_id), entity_id


async def test_over_the_ha_api_a_stopped_service_starts_no_wait_either(hass: HomeAssistant, pc: MockConfigEntry) -> None:
    await _tray_app(hass)
    await _service(hass)
    await _start_again(hass, pc)
    removed = _removed(hass)

    await _service(hass, {"online": False})
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=OTHER_SIDE_GRACE + 1))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert removed == []

    # Running again, it does stand alone.
    await _service(hass)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=2 * OTHER_SIDE_GRACE + 2))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert sorted(removed) == sorted([LOCK, SCREENSHOT, IDLE])


async def test_the_other_side_arriving_ends_the_wait(hass: HomeAssistant, pc: MockConfigEntry) -> None:
    cancelled: list[float] = []

    def _call_later(_hass, delay, _action):
        return lambda: cancelled.append(delay)

    with patch("custom_components.hass_agent.async_call_later", side_effect=_call_later):
        await _tray_app(hass)
        assert OTHER_SIDE_GRACE not in cancelled
        await _service(hass)

    assert cancelled.count(OTHER_SIDE_GRACE) == 1
