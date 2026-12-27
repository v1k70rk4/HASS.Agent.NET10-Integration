"""The volume and mute entities of the audio devices chosen in the tray app."""

from __future__ import annotations

import json

import pytest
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
from custom_components.hass_agent.audio_devices import (
    MAX_AUDIO_DEVICES,
    audio_device_key,
    normalize_audio_devices,
)
from custom_components.hass_agent.const import CONF_HA_API, DOMAIN

SERIAL = "0123456789abcdef0123456789abcdef"
DEVICE = {"name": "MY-PC", "manufacturer": "v1k70rk4", "model": "HASS.Agent .NET10", "sw_version": "10.14.2"}

SPEAKERS = "{0.0.0.00000000}.{6c2a8a0e-1111-4c4f-9d5e-0123456789ab}"
HEADSET = "{0.0.0.00000000}.{aaaaaaaa-2222-4c4f-9d5e-0123456789ab}"
MICROPHONE = "{0.0.1.00000000}.{bbbbbbbb-3333-4c4f-9d5e-0123456789ab}"
SPEAKERS_KEY = "6c2a8a0e11114c4f9d5e0123456789ab"
MICROPHONE_KEY = "bbbbbbbb33334c4f9d5e0123456789ab"

CHOSEN = [
    {"id": SPEAKERS, "name": "Speakers (Realtek)", "kind": "output"},
    {"id": MICROPHONE, "name": "Microphone (USB)", "kind": "input"},
]


@pytest.fixture
def expected_lingering_timers() -> bool:
    """The mocked MQTT client keeps a periodic timer of its own running after a test."""
    return True


def _apis(devices: list | None, system_sensors: bool = True) -> dict:
    apis: dict = {"system_sensors": system_sensors, "standard_sensors": [{"key": "cpu_usage", "name": "CPU usage"}]}
    if devices is not None:
        apis["audio_devices"] = devices
    return apis


async def _pc(hass: HomeAssistant, **data) -> MockConfigEntry:
    assert await async_setup_component(hass, "http", {})
    entry = MockConfigEntry(domain=DOMAIN, unique_id=SERIAL, title="MY-PC", data={"device": DEVICE, "apis": {}, **data})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


@pytest.fixture
async def ha_api_pc(hass: HomeAssistant, mqtt_mock: MqttMockHAClient) -> MockConfigEntry:
    """A PC on the HA API alone."""
    return await _pc(hass, **{CONF_HA_API: True})


@pytest.fixture
async def mqtt_pc(hass: HomeAssistant, mqtt_mock: MqttMockHAClient) -> MockConfigEntry:
    """A PC on MQTT, with its tray app online."""
    entry = await _pc(hass)
    async_fire_mqtt_message(hass, f"hass.agent/devices/{SERIAL}/availability", "online")
    await hass.async_block_till_done()
    return entry


def _audio_ids(hass: HomeAssistant, entry: MockConfigEntry) -> set[str]:
    return {
        item.unique_id
        for item in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        if item.domain in ("number", "switch")
    }


def _entity(hass: HomeAssistant, domain: str, key: str) -> str:
    entity_id = er.async_get(hass).async_get_entity_id(domain, DOMAIN, f"{domain}_{SERIAL}_audio_{key}")
    assert entity_id is not None
    return entity_id


async def _sensors(hass: HomeAssistant, sensors: dict) -> None:
    hass.bus.async_fire("hass_agent_sensor_update", {"serial_number": SERIAL, "sensors": sensors})
    await hass.async_block_till_done()


def test_the_chosen_devices_are_read_strictly() -> None:
    assert normalize_audio_devices(CHOSEN) == (
        (SPEAKERS, "Speakers (Realtek)", "output"),
        (MICROPHONE, "Microphone (USB)", "input"),
    )
    # The same whatever order the client names them in: a changed order is not a changed list.
    assert normalize_audio_devices(list(reversed(CHOSEN))) == normalize_audio_devices(CHOSEN)

    # Not a list, or items that are no devices: none of them. A kind nobody knows is an output.
    assert normalize_audio_devices(None) == ()
    assert normalize_audio_devices({"id": SPEAKERS}) == ()
    assert normalize_audio_devices(
        [
            "speakers",
            {"id": "", "name": "No id"},
            {"id": 7, "name": "Number"},
            {"id": HEADSET},
            {"id": HEADSET, "name": "  "},
            {"id": "x" * 300, "name": "Too long"},
            {"id": f" {SPEAKERS} ", "name": " Speakers ", "kind": "speaker"},
            # The same device once more, written another way.
            {"id": SPEAKERS.upper(), "name": "Speakers again", "kind": "input"},
        ]
    ) == ((SPEAKERS, "Speakers", "output"),)

    many = [{"id": f"device-{number}", "name": f"Device {number}"} for number in range(MAX_AUDIO_DEVICES + 5)]
    assert len(normalize_audio_devices(many)) == MAX_AUDIO_DEVICES


def test_a_device_is_its_guid_in_a_unique_id() -> None:
    assert audio_device_key(SPEAKERS) == SPEAKERS_KEY
    assert audio_device_key(SPEAKERS.upper()) == SPEAKERS_KEY
    # Anything else is hashed: only letters and digits whatever the text holds.
    other = audio_device_key("Speakers / (USB) #2")
    assert len(other) == 32 and other.isalnum()
    assert other == audio_device_key("speakers / (usb) #2 ")
    assert other != audio_device_key("Speakers / (USB) #3")


async def test_a_chosen_device_has_a_volume_and_a_mute_that_follow_the_pc(hass: HomeAssistant, ha_api_pc: MockConfigEntry) -> None:
    await handle_apis_changed(hass, ha_api_pc, _apis(CHOSEN))
    await hass.async_block_till_done()

    assert _audio_ids(hass, ha_api_pc) == {
        f"number_{SERIAL}_audio_{SPEAKERS_KEY}",
        f"switch_{SERIAL}_audio_{SPEAKERS_KEY}",
        f"number_{SERIAL}_audio_{MICROPHONE_KEY}",
        f"switch_{SERIAL}_audio_{MICROPHONE_KEY}",
    }
    volume = _entity(hass, "number", SPEAKERS_KEY)
    mute = _entity(hass, "switch", SPEAKERS_KEY)
    microphone = _entity(hass, "number", MICROPHONE_KEY)
    assert volume == "number.my_pc_speakers_realtek_volume"
    assert mute == "switch.my_pc_speakers_realtek_mute"
    # Nothing is known of the devices before the tray app's first data.
    assert hass.states.get(volume).state == "unavailable"

    # The speakers are there, the microphone is not plugged in.
    await _sensors(hass, {"cpu_usage": 3, "audio_device_levels": [{"id": SPEAKERS, "volume": 40, "muted": False}]})
    assert hass.states.get(volume).state == "40"
    assert hass.states.get(volume).attributes["friendly_name"] == "MY-PC Speakers (Realtek) volume"
    assert hass.states.get(volume).attributes["unit_of_measurement"] == "%"
    assert hass.states.get(mute).state == "off"
    assert hass.states.get(microphone).state == "unavailable"

    await _sensors(
        hass,
        {
            "audio_device_levels": [
                {"id": MICROPHONE, "volume": 85, "muted": True},
                # Windows writes an id in either case.
                {"id": SPEAKERS.upper(), "volume": 12, "muted": True},
            ]
        },
    )
    assert hass.states.get(volume).state == "12"
    assert hass.states.get(mute).state == "on"
    assert hass.states.get(microphone).state == "85"
    assert hass.states.get(_entity(hass, "switch", MICROPHONE_KEY)).state == "on"

    # The service's data has no word of the devices: they stay as they are.
    await _sensors(hass, {"cpu_usage": 5})
    assert hass.states.get(volume).state == "12"
    # A value that is no volume is not taken; the device is still there.
    await _sensors(hass, {"audio_device_levels": [{"id": SPEAKERS, "volume": 400, "muted": "yes"}]})
    assert hass.states.get(volume).state == "12"
    assert hass.states.get(mute).state == "on"
    assert hass.states.get(microphone).state == "unavailable"
    # Unplugged: unavailable, and still an entity.
    await _sensors(hass, {"audio_device_levels": []})
    assert hass.states.get(volume).state == "unavailable"
    assert f"number_{SERIAL}_audio_{SPEAKERS_KEY}" in _audio_ids(hass, ha_api_pc)


async def test_a_change_in_home_assistant_is_a_command_for_that_device(hass: HomeAssistant, ha_api_pc: MockConfigEntry) -> None:
    await handle_apis_changed(hass, ha_api_pc, _apis(CHOSEN))
    await _sensors(hass, {"audio_device_levels": [{"id": SPEAKERS, "volume": 40, "muted": False}]})
    volume = _entity(hass, "number", SPEAKERS_KEY)
    mute = _entity(hass, "switch", SPEAKERS_KEY)
    commands = async_capture_events(hass, "hass_agent_command")

    await hass.services.async_call("number", "set_value", {"entity_id": volume, "value": 55.4}, blocking=True)
    await hass.services.async_call("switch", "turn_on", {"entity_id": mute}, blocking=True)
    await hass.services.async_call("switch", "turn_off", {"entity_id": mute}, blocking=True)
    await hass.async_block_till_done()

    assert [command.data for command in commands] == [
        {
            "serial_number": SERIAL,
            "command_type": "button_command",
            "target": "app",
            "payload": payload,
        }
        for payload in (
            # A whole number: the client reads no fraction.
            {"command": "set_device_volume", "text": SPEAKERS, "value": 55},
            {"command": "set_device_mute", "text": SPEAKERS, "muted": True},
            {"command": "set_device_mute", "text": SPEAKERS, "muted": False},
        )
    ]
    assert all(type(command.data["payload"].get("value", 0)) is int for command in commands)
    # The volume is shown at once, before the PC answers.
    assert hass.states.get(volume).state == "55"

    # The mute is not: it waits for the PC's own word, so a request that never arrived
    # does not read as a muted microphone.
    await hass.services.async_call("switch", "turn_on", {"entity_id": mute}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get(mute).state == "off"
    await _sensors(hass, {"audio_device_levels": [{"id": SPEAKERS, "volume": 55, "muted": True}]})
    assert hass.states.get(mute).state == "on"


async def test_a_device_no_longer_chosen_loses_its_entities_and_the_others_keep_theirs(
    hass: HomeAssistant, ha_api_pc: MockConfigEntry
) -> None:
    await handle_apis_changed(hass, ha_api_pc, _apis(CHOSEN))
    await hass.async_block_till_done()
    kept = _entity(hass, "number", MICROPHONE_KEY)

    await handle_apis_changed(hass, ha_api_pc, _apis([CHOSEN[1]]))
    await hass.async_block_till_done()
    assert _audio_ids(hass, ha_api_pc) == {f"number_{SERIAL}_audio_{MICROPHONE_KEY}", f"switch_{SERIAL}_audio_{MICROPHONE_KEY}"}
    assert _entity(hass, "number", MICROPHONE_KEY) == kept
    await _sensors(hass, {"audio_device_levels": [{"id": MICROPHONE, "volume": 70, "muted": False}]})
    assert hass.states.get(kept).state == "70"

    # A client that names no devices (an older one, or none chosen): none are left.
    await handle_apis_changed(hass, ha_api_pc, _apis(None))
    await hass.async_block_till_done()
    assert _audio_ids(hass, ha_api_pc) == set()
    assert hass.states.get("sensor.my_pc_cpu_usage") is not None


async def test_without_the_tray_apps_sensors_there_are_no_audio_entities(hass: HomeAssistant, ha_api_pc: MockConfigEntry) -> None:
    await handle_apis_changed(hass, ha_api_pc, _apis(CHOSEN, system_sensors=False))
    await hass.async_block_till_done()

    assert _audio_ids(hass, ha_api_pc) == set()


async def test_the_audio_entities_go_with_the_tray_apps_sensors_and_come_back_with_them(
    hass: HomeAssistant, ha_api_pc: MockConfigEntry
) -> None:
    await handle_apis_changed(hass, ha_api_pc, _apis(CHOSEN))
    await hass.async_block_till_done()
    there = _audio_ids(hass, ha_api_pc)
    assert len(there) == 4
    volume = _entity(hass, "number", SPEAKERS_KEY)

    # The sensors are switched off in the tray app: the values have nothing to come with.
    await handle_apis_changed(hass, ha_api_pc, _apis(CHOSEN, system_sensors=False))
    await hass.async_block_till_done()
    assert _audio_ids(hass, ha_api_pc) == set()
    assert hass.states.get(volume) is None

    # And on again: the same entities, and they follow the PC.
    await handle_apis_changed(hass, ha_api_pc, _apis(CHOSEN))
    await hass.async_block_till_done()
    assert _audio_ids(hass, ha_api_pc) == there
    assert _entity(hass, "number", SPEAKERS_KEY) == volume
    await _sensors(hass, {"audio_device_levels": [{"id": SPEAKERS, "volume": 40, "muted": False}]})
    assert hass.states.get(volume).state == "40"


async def test_a_change_of_the_chosen_devices_leaves_the_sensors_as_they_are(
    hass: HomeAssistant, ha_api_pc: MockConfigEntry
) -> None:
    await handle_apis_changed(hass, ha_api_pc, _apis([CHOSEN[0]]))
    await _sensors(hass, {"cpu_usage": 3, "audio_device_levels": [{"id": SPEAKERS, "volume": 40, "muted": False}]})
    volume = _entity(hass, "number", SPEAKERS_KEY)
    cpu = hass.states.get("sensor.my_pc_cpu_usage")
    assert cpu is not None
    changes = async_capture_events(hass, "state_changed")

    # One more device, a new name for the first, then none at all.
    await handle_apis_changed(hass, ha_api_pc, _apis(CHOSEN))
    await hass.async_block_till_done()
    assert len(_audio_ids(hass, ha_api_pc)) == 4
    await handle_apis_changed(hass, ha_api_pc, _apis([{**CHOSEN[0], "name": "Speakers (renamed)"}]))
    await hass.async_block_till_done()
    assert _entity(hass, "number", SPEAKERS_KEY) == volume
    assert hass.states.get(volume).attributes["friendly_name"] == "MY-PC Speakers (renamed) volume"
    await handle_apis_changed(hass, ha_api_pc, _apis(None))
    await hass.async_block_till_done()
    assert _audio_ids(hass, ha_api_pc) == set()

    # The sensors were not set up again for any of it: an automation on them saw nothing.
    assert [change.data["entity_id"] for change in changes if change.data["entity_id"].startswith("sensor.")] == []
    assert hass.states.get("sensor.my_pc_cpu_usage") is cpu


async def test_over_mqtt_the_values_come_on_the_sensor_topic_and_the_commands_go_to_the_button_topic(
    hass: HomeAssistant, mqtt_pc: MockConfigEntry, mqtt_mock: MqttMockHAClient
) -> None:
    # As the tray app tells of itself over MQTT: the device and what it offers.
    async_fire_mqtt_message(
        hass,
        f"hass.agent/devices/{SERIAL}",
        json.dumps({"serial_number": SERIAL, "device": DEVICE, "apis": _apis(CHOSEN)}),
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    volume = _entity(hass, "number", SPEAKERS_KEY)

    async_fire_mqtt_message(
        hass,
        f"hass.agent/sensors/{SERIAL}/state",
        json.dumps({"cpu_usage": 3, "audio_device_levels": [{"id": SPEAKERS, "volume": 33, "muted": True}]}),
    )
    await hass.async_block_till_done()
    assert hass.states.get(volume).state == "33"
    assert hass.states.get(_entity(hass, "switch", SPEAKERS_KEY)).state == "on"

    mqtt_mock.async_publish.reset_mock()
    await hass.services.async_call("number", "set_value", {"entity_id": volume, "value": 20}, blocking=True)
    await hass.async_block_till_done()
    topic, payload, qos, retain = mqtt_mock.async_publish.call_args.args[:4]
    assert topic == f"hass.agent/buttons/{SERIAL}/cmd"
    assert json.loads(payload) == {"command": "set_device_volume", "text": SPEAKERS, "value": 20}
    assert (qos, retain) == (0, False)


async def test_at_a_start_the_services_word_before_the_tray_apps_removes_no_audio_entity(
    hass: HomeAssistant, mqtt_pc: MockConfigEntry, mqtt_mock: MqttMockHAClient
) -> None:
    tray_app = json.dumps({"serial_number": SERIAL, "device": DEVICE, "apis": _apis(CHOSEN)})
    async_fire_mqtt_message(hass, f"hass.agent/devices/{SERIAL}", tray_app)
    await hass.async_block_till_done(wait_background_tasks=True)
    there = _audio_ids(hass, mqtt_pc)
    assert len(there) == 4
    volume = _entity(hass, "number", SPEAKERS_KEY)

    # Home Assistant starts again and knows nothing of the tray app yet. The service is the
    # first to speak: what it says is no word about the audio devices.
    assert await hass.config_entries.async_reload(mqtt_pc.entry_id)
    await hass.async_block_till_done()
    # The entities went down with the entry: what is left is the registry's placeholder.
    assert hass.states.get(volume).state == "unavailable"
    assert hass.states.get(volume).attributes.get("restored") is True
    async_fire_mqtt_message(
        hass,
        f"hass.agent/system/{SERIAL}/state",
        json.dumps({"online": True, "system_sensors": True, "standard_sensors": [{"key": "cpu_usage", "name": "CPU usage"}]}),
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get("sensor.my_pc_cpu_usage") is not None
    assert _audio_ids(hass, mqtt_pc) == there

    # Then the tray app: the same entities, alive again.
    async_fire_mqtt_message(hass, f"hass.agent/devices/{SERIAL}", tray_app)
    async_fire_mqtt_message(hass, f"hass.agent/devices/{SERIAL}/availability", "online")
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _entity(hass, "number", SPEAKERS_KEY) == volume
    async_fire_mqtt_message(
        hass,
        f"hass.agent/sensors/{SERIAL}/state",
        json.dumps({"audio_device_levels": [{"id": SPEAKERS, "volume": 33, "muted": False}]}),
    )
    await hass.async_block_till_done()
    assert hass.states.get(volume).state == "33"


async def test_an_announcement_with_nothing_in_it_takes_the_audio_entities_away(
    hass: HomeAssistant, mqtt_pc: MockConfigEntry, mqtt_mock: MqttMockHAClient
) -> None:
    async_fire_mqtt_message(
        hass, f"hass.agent/devices/{SERIAL}", json.dumps({"serial_number": SERIAL, "device": DEVICE, "apis": _apis(CHOSEN)})
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(_audio_ids(hass, mqtt_pc)) == 4

    # Not the silence of a start: the tray app has spoken, and what it says has no devices.
    async_fire_mqtt_message(hass, f"hass.agent/devices/{SERIAL}", json.dumps({"serial_number": SERIAL, "device": DEVICE, "apis": {}}))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _audio_ids(hass, mqtt_pc) == set()


async def test_over_the_ha_api_an_announcement_with_nothing_in_it_does_the_same(
    hass: HomeAssistant, ha_api_pc: MockConfigEntry
) -> None:
    hass.bus.async_fire("hass_agent_device_update", {"serial_number": SERIAL, "device": DEVICE, "apis": _apis(CHOSEN)})
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(_audio_ids(hass, ha_api_pc)) == 4

    hass.bus.async_fire("hass_agent_device_update", {"serial_number": SERIAL, "device": DEVICE, "apis": {}})
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _audio_ids(hass, ha_api_pc) == set()


async def test_a_reading_from_before_the_tray_app_went_away_is_not_shown_when_it_is_back(
    hass: HomeAssistant, mqtt_pc: MockConfigEntry, mqtt_mock: MqttMockHAClient
) -> None:
    async_fire_mqtt_message(
        hass, f"hass.agent/devices/{SERIAL}", json.dumps({"serial_number": SERIAL, "device": DEVICE, "apis": _apis(CHOSEN)})
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    mute = _entity(hass, "switch", MICROPHONE_KEY)
    volume = _entity(hass, "number", MICROPHONE_KEY)
    levels = f"hass.agent/sensors/{SERIAL}/state"
    async_fire_mqtt_message(hass, levels, json.dumps({"audio_device_levels": [{"id": MICROPHONE, "volume": 85, "muted": True}]}))
    await hass.async_block_till_done()
    assert hass.states.get(mute).state == "on"

    # The tray app goes away. Somebody unmutes the microphone at the PC meanwhile.
    async_fire_mqtt_message(hass, f"hass.agent/devices/{SERIAL}/availability", "offline")
    await hass.async_block_till_done()
    assert hass.states.get(mute).state == "unavailable"

    # Back online, with no data yet: "muted" from before would be a guess, so there is no reading.
    async_fire_mqtt_message(hass, f"hass.agent/devices/{SERIAL}/availability", "online")
    await hass.async_block_till_done()
    assert hass.states.get(mute).state == "unavailable"
    assert hass.states.get(volume).state == "unavailable"

    async_fire_mqtt_message(hass, levels, json.dumps({"audio_device_levels": [{"id": MICROPHONE, "volume": 60, "muted": False}]}))
    await hass.async_block_till_done()
    assert hass.states.get(mute).state == "off"
    assert hass.states.get(volume).state == "60"

