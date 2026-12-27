"""A PC's list of sensors changing while Home Assistant runs.

The whole platform was unloaded and set up again for it: every sensor went unavailable
for a moment and lost its value until the PC's next reading, also the ones nothing had
changed about. An automation on one of them saw a change that never happened.
"""

from __future__ import annotations

import json
import logging
from unittest.mock import patch

import pytest
from homeassistant.const import EVENT_STATE_CHANGED
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import (
    MockConfigEntry,
    async_capture_events,
    async_fire_mqtt_message,
)
from pytest_homeassistant.typing import MqttMockHAClient

from custom_components.hass_agent import handle_apis_changed
from custom_components.hass_agent.const import CONF_HA_API, DOMAIN
from custom_components.hass_agent.live_entities import LiveEntities

SERIAL = "0123456789abcdef0123456789abcdef"
DEVICE = {"name": "MY-PC", "manufacturer": "v1k70rk4", "model": "HASS.Agent .NET10", "sw_version": "10.15.0"}

CPU = "sensor.my_pc_cpu_usage"
MEMORY = "sensor.my_pc_memory_usage"
LIGHT = "light.my_pc_display"
OUTPUT = "select.my_pc_audio_output"


@pytest.fixture
def expected_lingering_timers() -> bool:
    """The mocked MQTT client keeps a periodic timer of its own running after a test."""
    return True


@pytest.fixture
async def pc(hass: HomeAssistant, mqtt_mock: MqttMockHAClient) -> MockConfigEntry:
    """A PC on the HA API, its tray app and its service both heard: nothing waits for a second word."""
    assert await async_setup_component(hass, "http", {})
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=SERIAL, title="MY-PC", data={CONF_HA_API: True, "device": DEVICE, "apis": {}}
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await _service(hass, {"online": True})
    return entry


def _standard(*keys: str, **names: str) -> list[dict]:
    return [{"key": key, "name": names.get(key, key.replace("_", " ").capitalize())} for key in keys]


async def _tray_app(hass: HomeAssistant, standard: list[dict], custom: list[dict] | None = None) -> None:
    apis = {"system_sensors": True, "standard_sensors": standard, "custom_sensors": custom or []}
    hass.bus.async_fire("hass_agent_device_update", {"serial_number": SERIAL, "device": DEVICE, "apis": apis})
    await hass.async_block_till_done(wait_background_tasks=True)


async def _service(hass: HomeAssistant, status: dict) -> None:
    hass.bus.async_fire("hass_agent_service_update", {"serial_number": SERIAL, "status": status})
    await hass.async_block_till_done(wait_background_tasks=True)


async def _reading(hass: HomeAssistant, **values) -> None:
    hass.bus.async_fire("hass_agent_sensor_update", {"serial_number": SERIAL, "sensors": values})
    await hass.async_block_till_done()


def _changes_of(hass: HomeAssistant, entity_id: str) -> list:
    """The state changes of one entity from now on, as (state, restored) pairs."""
    events = async_capture_events(hass, EVENT_STATE_CHANGED)

    class _Changes(list):
        def __iter__(self):
            return iter(
                [
                    (
                        event.data["new_state"].state if event.data["new_state"] else None,
                        bool(event.data["new_state"] and event.data["new_state"].attributes.get("restored")),
                    )
                    for event in events
                    if event.data["entity_id"] == entity_id
                ]
            )

        def __eq__(self, other):
            return list(self) == other

    return _Changes()


async def test_a_new_sensor_leaves_the_others_as_they_are(hass: HomeAssistant, pc: MockConfigEntry) -> None:
    await _tray_app(hass, _standard("cpu_usage"))
    await _reading(hass, cpu_usage=12)
    assert hass.states.get(CPU).state == "12"
    changes = _changes_of(hass, CPU)

    await _tray_app(hass, _standard("cpu_usage", "memory_usage"))

    assert hass.states.get(MEMORY) is not None
    # Not unavailable for a moment, and not without its value until the next reading.
    assert changes == []
    assert hass.states.get(CPU).state == "12"


async def test_a_sensor_no_longer_listed_goes_and_the_others_stay(hass: HomeAssistant, pc: MockConfigEntry) -> None:
    await _tray_app(hass, _standard("cpu_usage", "memory_usage"))
    await _reading(hass, cpu_usage=12, memory_usage=40)
    changes = _changes_of(hass, CPU)

    await _tray_app(hass, _standard("cpu_usage"))

    assert hass.states.get(MEMORY) is None
    assert er.async_get(hass).async_get(MEMORY) is None
    assert changes == []
    assert hass.states.get(CPU).state == "12"


async def test_a_sensor_named_anew_is_the_only_one_made_again(hass: HomeAssistant, pc: MockConfigEntry) -> None:
    await _tray_app(hass, _standard("cpu_usage", "memory_usage"))
    await _reading(hass, cpu_usage=12, memory_usage=40)
    changes = _changes_of(hass, CPU)

    # The client was switched to another language: this sensor comes with a new name.
    await _tray_app(hass, _standard("cpu_usage", "memory_usage", memory_usage="Memóriahasználat"))

    # The same entity in Home Assistant, under its new name.
    assert hass.states.get(MEMORY).attributes["friendly_name"] == "MY-PC Memóriahasználat"
    assert changes == []
    assert hass.states.get(CPU).state == "12"


async def test_a_custom_sensor_described_anew_is_the_only_one_made_again(hass: HomeAssistant, pc: MockConfigEntry) -> None:
    def custom(unit: str) -> list[dict]:
        return [
            {"id": "aaaa", "type": "powershell", "name": "Queue length", "parameter": "(Get-Job).Count", "unit": unit},
            {"id": "bbbb", "type": "powershell", "name": "Free slots", "parameter": "(Get-Job).Count", "unit": "pcs"},
        ]

    await _tray_app(hass, _standard("cpu_usage"), custom("pcs"))
    await _reading(hass, cpu_usage=12, custom_sensors=[{"id": "aaaa", "value": 3}, {"id": "bbbb", "value": 5}])
    assert hass.states.get("sensor.my_pc_queue_length").attributes["unit_of_measurement"] == "pcs"
    untouched = _changes_of(hass, "sensor.my_pc_free_slots")
    cpu = _changes_of(hass, CPU)

    await _tray_app(hass, _standard("cpu_usage"), custom("jobs"))

    assert hass.states.get("sensor.my_pc_queue_length").attributes["unit_of_measurement"] == "jobs"
    assert untouched == []
    assert cpu == []
    assert hass.states.get("sensor.my_pc_free_slots").state == "5"


async def test_the_display_light_and_the_audio_select_follow_their_sensors_in_place(
    hass: HomeAssistant, pc: MockConfigEntry
) -> None:
    await _tray_app(hass, _standard("cpu_usage"))
    await _reading(hass, cpu_usage=12)
    assert hass.states.get(LIGHT) is None
    assert hass.states.get(OUTPUT) is None
    changes = _changes_of(hass, CPU)

    await _tray_app(hass, _standard("cpu_usage", "display_brightness", "audio_output_device"))
    assert hass.states.get(LIGHT) is not None
    assert hass.states.get(OUTPUT) is not None
    light = _changes_of(hass, LIGHT)

    await _tray_app(hass, _standard("cpu_usage", "display_brightness"))
    assert hass.states.get(OUTPUT) is None
    assert er.async_get(hass).async_get(OUTPUT) is None
    assert light == []

    await _tray_app(hass, _standard("cpu_usage"))
    assert hass.states.get(LIGHT) is None
    assert er.async_get(hass).async_get(LIGHT) is None
    assert changes == []


async def test_an_entity_renamed_in_home_assistant_is_not_made_a_second_time(
    hass: HomeAssistant, pc: MockConfigEntry, caplog: pytest.LogCaptureFixture
) -> None:
    await _tray_app(hass, _standard("cpu_usage"))
    await _reading(hass, cpu_usage=12)

    # Home Assistant takes the entity off and puts the same one back under the new id.
    er.async_get(hass).async_update_entity(CPU, new_entity_id="sensor.office_cpu")
    await hass.async_block_till_done()
    assert hass.states.get("sensor.office_cpu") is not None

    with caplog.at_level(logging.ERROR):
        await _tray_app(hass, _standard("cpu_usage", "memory_usage"))

    assert hass.states.get(MEMORY) is not None
    assert hass.states.get("sensor.office_cpu") is not None
    assert hass.states.get(CPU) is None
    assert "unique ID" not in caplog.text
    assert [record for record in caplog.records if record.levelno >= logging.ERROR] == []


async def test_an_entity_deleted_in_home_assistant_comes_back_with_the_next_change(
    hass: HomeAssistant, pc: MockConfigEntry
) -> None:
    await _tray_app(hass, _standard("cpu_usage"))
    er.async_get(hass).async_remove(CPU)
    await hass.async_block_till_done()
    assert hass.states.get(CPU) is None

    # The PC still names it: with the next change of the list it is there again.
    await _tray_app(hass, _standard("cpu_usage", "memory_usage"))
    assert hass.states.get(CPU) is not None
    assert hass.states.get(MEMORY) is not None


async def test_a_sensor_that_stayed_follows_who_feeds_it_now(hass: HomeAssistant, pc: MockConfigEntry) -> None:
    # The stopped service names the CPU sensor, the tray app does not: it has nobody to feed it.
    await _service(hass, {"online": False, "system_sensors": True, "standard_sensors": _standard("cpu_usage")})
    await _tray_app(hass, _standard("memory_usage"))
    assert hass.states.get(CPU).state == "unavailable"
    assert hass.states.get(MEMORY).state != "unavailable"

    # The tray app takes it on, together with another one.
    await _tray_app(hass, _standard("memory_usage", "cpu_usage", "battery_level"))
    assert hass.states.get(CPU).state != "unavailable"


async def test_a_list_that_failed_on_the_way_is_applied_when_it_comes_again(hass: HomeAssistant, pc: MockConfigEntry) -> None:
    await _tray_app(hass, _standard("cpu_usage"))
    wanted = {"system_sensors": True, "standard_sensors": _standard("cpu_usage", "memory_usage", "audio_output_device")}
    apply = LiveEntities.async_apply
    calls = 0

    async def _fails_at_the_second_platform(self) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("the platform could not take it")
        await apply(self)

    with patch.object(LiveEntities, "async_apply", _fails_at_the_second_platform):
        with pytest.raises(RuntimeError):
            await handle_apis_changed(hass, pc, wanted)
        await hass.async_block_till_done()
        # The platforms are set up side by side, so which one is the second is not fixed:
        # the new sensor, the new select or both are missing.
        assert hass.states.get(MEMORY) is None or hass.states.get(OUTPUT) is None
        assert calls == 2

        # The same lists again: not taken for done, the rest follows.
        await handle_apis_changed(hass, pc, wanted)
        await hass.async_block_till_done()
        assert hass.states.get(OUTPUT) is not None
        assert hass.states.get(MEMORY) is not None
        assert calls == 5

        # Applied now: a third time there is nothing to do.
        await handle_apis_changed(hass, pc, wanted)
        await hass.async_block_till_done()
        assert calls == 5


async def test_over_mqtt_the_services_same_word_again_tries_a_failed_list_again(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient
) -> None:
    assert await async_setup_component(hass, "http", {})
    entry = MockConfigEntry(domain=DOMAIN, unique_id=SERIAL, title="MY-PC", data={"device": DEVICE, "apis": {}})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    def tray_app(*keys: str) -> dict:
        return {"system_sensors": True, "standard_sensors": _standard(*keys)}

    service = json.dumps({"online": True, "system_sensors": True, "standard_sensors": _standard("battery_level")})
    topic = f"hass.agent/system/{SERIAL}/state"
    async_fire_mqtt_message(
        hass, f"hass.agent/devices/{SERIAL}", json.dumps({"serial_number": SERIAL, "device": DEVICE, "apis": tray_app("cpu_usage")})
    )
    async_fire_mqtt_message(hass, topic, service)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(CPU) is not None
    assert hass.states.get("sensor.my_pc_battery_level") is not None

    async def _fails(self) -> None:
        raise RuntimeError("the platform could not take it")

    # The tray app's new list arrives and fails on the way.
    wanted = tray_app("cpu_usage", "memory_usage")
    hass.data[DOMAIN][entry.entry_id]["apis"] = wanted
    with patch.object(LiveEntities, "async_apply", _fails), pytest.raises(RuntimeError):
        await handle_apis_changed(hass, entry, wanted)
    assert hass.states.get(MEMORY) is None

    # The service says what it said before. Nothing in it is new, so by itself it would
    # not be looked at: with a list still waiting, it is.
    async_fire_mqtt_message(hass, topic, service)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(MEMORY) is not None

    # Applied: the same word once more starts nothing.
    applies = []

    async def _counts(self) -> None:
        applies.append(self)

    with patch.object(LiveEntities, "async_apply", _counts):
        async_fire_mqtt_message(hass, topic, service)
        await hass.async_block_till_done(wait_background_tasks=True)
    assert applies == []


async def test_sensors_switched_off_and_on_again_are_changed_in_place_as_before(hass: HomeAssistant, pc: MockConfigEntry) -> None:
    await _tray_app(hass, _standard("cpu_usage"))

    hass.bus.async_fire(
        "hass_agent_device_update", {"serial_number": SERIAL, "device": DEVICE, "apis": {"system_sensors": False}}
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(CPU) is None

    # Set up anew: the change after it reaches the entities of this setup.
    await _tray_app(hass, _standard("cpu_usage"))
    await _reading(hass, cpu_usage=12)
    changes = _changes_of(hass, CPU)
    await _tray_app(hass, _standard("cpu_usage", "memory_usage"))
    assert hass.states.get(MEMORY) is not None
    assert hass.states.get(MEMORY).attributes.get("restored") is None
    assert changes == []
    assert hass.states.get(CPU).state == "12"


async def test_a_change_before_the_other_side_spoke_takes_an_entity_off_and_leaves_it_in_the_registry(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient
) -> None:
    assert await async_setup_component(hass, "http", {})
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=SERIAL, title="MY-PC", data={CONF_HA_API: True, "device": DEVICE, "apis": {}}
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    await _tray_app(hass, _standard("cpu_usage", "memory_usage"))
    await _tray_app(hass, _standard("cpu_usage"))

    # Nobody feeds it any more, and whether the service will name it is not known yet.
    state = hass.states.get(MEMORY)
    assert state.state == "unavailable"
    assert state.attributes.get("restored") is True
    assert er.async_get(hass).async_get(MEMORY) is not None

    # The service does name it: alive again, the same entity.
    await _service(hass, {"online": True, "system_sensors": True, "standard_sensors": _standard("memory_usage")})
    assert hass.states.get(MEMORY).attributes.get("restored") is None
