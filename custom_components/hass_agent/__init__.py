"""The HASS.Agent integration."""

from __future__ import annotations

import json
import logging
import re
from typing import Any

import voluptuous as vol
from aiohttp import ClientError, ClientTimeout
from homeassistant.components import mqtt, persistent_notification
from homeassistant.components.mqtt.models import ReceiveMessage
from homeassistant.components.mqtt.subscription import (
    async_prepare_subscribe_topics,
    async_subscribe_topics,
    async_unsubscribe_topics,
)
from homeassistant.components.notify.const import (
    ATTR_DATA,
    ATTR_MESSAGE,
    ATTR_TITLE,
)
from homeassistant.components.notify.const import (
    DOMAIN as NOTIFY_DOMAIN,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_URL, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryNotReady, HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import service
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import (
    async_dispatcher_connect,
    async_dispatcher_send,
)
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.issue_registry import async_delete_issue
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store
from homeassistant.helpers.typing import ConfigType
from homeassistant.loader import async_get_integration

from . import ws_commands
from .audio_devices import (
    AUDIO_DEVICES_STORAGE_KEY,
    audio_device_key,
    normalize_audio_devices,
)
from .const import (
    CONF_COMMAND,
    CONF_COMMENT,
    CONF_DEVICE_NAME,
    CONF_FORCE,
    CONF_HA_API,
    CONF_RESTART_CANCEL,
    CONF_TIME,
    DOMAIN,
    EVENT_UPDATE_AVAILABLE,
    SCREENSHOT_COMMAND,
    SIDE_TRAY_APP,
    SIGNAL_BUTTONS_UPDATED,
    SIGNAL_MEDIA_THUMBNAIL,
    SIGNAL_SENSORS_UPDATED,
    SIGNAL_SIDE_CONNECTION_LOST,
    SIGNAL_UPDATE_STATE,
    UPDATE_ANNOUNCED_DATA,
    UPDATE_ANNOUNCED_STORE,
    UPDATE_STATE_STORAGE_KEY,
)
from .entity import async_get_agent_device, availability_signal
from .live_entities import LIVE_ENTITIES_KEY
from .sensor_keys import async_migrate_renamed_sensor_entities, current_sensor_key

PLATFORMS: list[Platform] = [
    Platform.MEDIA_PLAYER,
    Platform.NOTIFY,
    Platform.EVENT,
    Platform.SENSOR,
    Platform.LIGHT,
    Platform.SELECT,
    Platform.BUTTON,
    Platform.IMAGE,
    Platform.NUMBER,
    Platform.SWITCH,
]
# Loaded and unloaded together: the light and the selects exist for sensor keys.
SENSOR_PLATFORMS: list[Platform] = [Platform.SENSOR, Platform.LIGHT, Platform.SELECT]

# The volume and mute of the chosen audio devices: a group of their own, so a change of
# that list leaves the sensors, the light and the selects as they are.
AUDIO_PLATFORMS: list[Platform] = [Platform.NUMBER, Platform.SWITCH]
SERVICE_SEND_NOTIFICATION = "send_notification"
SERVICE_EXECUTE_COMMAND = "execute_command"
SERVICE_SET_APP_VOLUME = "set_app_volume"

# Where the client's own notification window opens, and how big (client 10.15.0+). A monitor is
# its name or its number, which the client reads; the other two are one of a few words.
NOTIFICATION_POSITIONS = ["bottom_right", "bottom_left", "top_right", "top_left", "center"]
NOTIFICATION_SIZES = ["normal", "large", "extra_large"]
NOTIFICATION_WINDOW_FIELDS = {
    vol.Optional("monitor"): cv.string,
    vol.Optional("position"): vol.In(NOTIFICATION_POSITIONS),
    vol.Optional("size"): vol.In(NOTIFICATION_SIZES),
}
CONF_APP = "app"
CONF_VOLUME = "volume"
CONF_MUTED = "muted"
SERVICE_STATUS_STORAGE_KEY = "_service_status"
# The latest hass_agent_device_update payload per serial number, as it came over the HA API.
WS_DEVICES_STORAGE_KEY = "_ws_devices"

# HA API (WebSocket) has no broker Last Will, so the device sends a heartbeat
# every 30s; mark it offline if three in a row are missed.
WS_AVAILABILITY_TIMEOUT = 90
# A PC speaks with two voices, the tray app and the service, and after a start of Home
# Assistant one of them is heard first. For this long the sensors and buttons that the
# other one may still name are left in place; then the one that spoke counts alone.
# The client tries again every 10 seconds: three tries and a little.
OTHER_SIDE_GRACE = 33
BUTTON_COMMANDS_STORAGE_KEY = "button_commands"
CUSTOM_COMMANDS_STORAGE_KEY = "custom_button_commands"
CUSTOM_SENSORS_STORAGE_KEY = "custom_sensors"
STANDARD_SENSORS_STORAGE_KEY = "standard_sensors"
SYSTEM_COMMANDS = {
    "lock",
    "sleep",
    "hibernate",
    "logoff",
    "monitor_off",
    "volume_up",
    "volume_down",
    "toggle_mute",
    "shutdown",
    "restart",
}
SYSTEM_SERVICE_COMMANDS = {"shutdown", "restart", "restart_cancel"}
# The buttons that go when their command is unticked on the PC. The screenshot is a button
# only: it is not one of the commands of the system_command action.
BUTTON_ENTITY_COMMANDS = SYSTEM_COMMANDS | {"restart_cancel", SCREENSHOT_COMMAND}

_logger = logging.getLogger(__name__)


def update_device_info(
    hass: HomeAssistant,
    entry: ConfigEntry,
    new_device_info: dict[str, Any],
) -> None:
    """Update the Home Assistant device registry from HASS.Agent device data."""
    device_info = new_device_info.get("device")
    if not isinstance(device_info, dict):
        _logger.debug("received device update without device info for %s", entry.unique_id)
        return

    device_name = device_info.get("name")
    if not isinstance(device_name, str) or not device_name:
        _logger.debug("received device update without device name for %s", entry.unique_id)
        return

    device_registry = dr.async_get(hass)
    device_registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, entry.unique_id)},
        name=device_name,
        manufacturer=device_info.get("manufacturer"),
        model=device_info.get("model"),
        sw_version=device_info.get("sw_version"),
    )


@callback
def _async_request_announce(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Ask a client on the HA API to send its device data, update state and status again.

    The client sends them when it connects, and after a Home Assistant restart it is
    connected before this integration listens: everything it said is lost, and the HA
    API keeps nothing for latecomers the way a broker keeps retained messages. A client
    10.9.0 or newer answers the request; an older one ignores it. Asked when Home
    Assistant has finished starting, or, for a reload while it runs, a moment after this
    setup: the answer loads platforms, which must not start while the setup is under way.
    """

    @callback
    def _ask(_arg: Any = None) -> None:
        hass.bus.async_fire(
            "hass_agent_command",
            {"serial_number": entry.unique_id, "command_type": "announce"},
        )

    if hass.is_running:
        entry.async_on_unload(async_call_later(hass, 2, _ask))
    else:
        entry.async_on_unload(async_at_started(hass, _ask))


@callback
def _async_store_device_data(hass: HomeAssistant, entry: ConfigEntry, payload: dict[str, Any]) -> None:
    """Keep the latest device data of an HA API-only PC in its config entry.

    Over MQTT the retained device message brings the current version and capabilities
    back after every Home Assistant start. The HA API has nothing like it, and the entry
    kept what the PC looked like on the day it was added: after a restart the device
    showed that old version, and lost what it had gained since, until the client
    happened to announce itself again.
    """
    if not entry.data.get(CONF_HA_API, False):
        return

    device = payload.get("device")
    apis = payload.get("apis")
    # The same conditions as update_device_info: what is stored must be usable at set-up.
    name = device.get("name") if isinstance(device, dict) else None
    if not isinstance(name, str) or not name or not isinstance(apis, dict):
        return

    if entry.data.get("device") == device and entry.data.get("apis") == apis:
        return

    hass.config_entries.async_update_entry(entry, data={**entry.data, "device": device, "apis": apis})


def _tray_app_known(entry_data: dict[str, Any], apis: dict[str, Any]) -> bool:
    """Whether it is known what the tray app offers: it said so, or the entry kept it.

    After a start of Home Assistant the service can be heard before the tray app. Empty
    capabilities then say nothing about the tray app, and its media player, its
    notifications and the rest are not taken out of Home Assistant on a guess.
    """
    return bool(apis) or bool(entry_data.get("tray_app_heard"))


def _both_sides_known(entry: ConfigEntry, entry_data: dict[str, Any]) -> bool:
    """Whether the sensors and buttons nobody names can go: both sides spoke, or one had its time."""
    if entry.data.get(CONF_URL) is not None:
        return True
    # Not while the entry is being unloaded: nothing leaves the registry on the way out.
    if entry_data.get("unloading"):
        return False
    return bool(
        (entry_data.get("tray_app_heard") and entry_data.get("service_heard"))
        or entry_data.get("other_side_grace_over")
    )


@callback
def _async_side_heard(hass: HomeAssistant, entry: ConfigEntry, side: str, stands_alone: bool = True) -> bool:
    """Note that the tray app ("tray_app") or the service ("service") spoke in this run.

    Returns whether this made both sides known. The first one to speak starts the time
    the other one has; a PC with only one of the two is tidied up when that is over.
    A side that only says it is not running does not stand alone: the PC may be off, and
    nothing is removed on that word. It still counts as the second voice.
    """
    entry_data = hass.data[DOMAIN][entry.entry_id]
    was_known = _both_sides_known(entry, entry_data)
    entry_data[f"{side}_heard"] = True
    if _both_sides_known(entry, entry_data):
        _drop_other_side_grace(entry_data)
        return not was_known

    if stands_alone and entry_data.get("other_side_grace") is None:

        @callback
        def _over(_now: Any) -> None:
            entry_data["other_side_grace"] = None
            # The entry was unloaded, or set up again, since: this wait is not its own.
            if hass.data.get(DOMAIN, {}).get(entry.entry_id) is not entry_data:
                return
            entry_data["other_side_grace_over"] = True
            if entry_data.get("unloading"):
                # The time is up while the entry is on its way out. If the unload fails,
                # the tidying up is done then.
                entry_data["other_side_grace_missed"] = True
                return
            hass.async_create_background_task(
                handle_apis_changed(hass, entry, entry_data.get("apis", {})),
                "hass.agent-other-side-grace",
            )

        entry_data["other_side_grace"] = async_call_later(hass, OTHER_SIDE_GRACE, _over)

    return False


@callback
def _drop_other_side_grace(entry_data: dict[str, Any]) -> None:
    """Stop waiting for the other side."""
    cancel = entry_data.get("other_side_grace")
    if cancel is not None:
        cancel()
        entry_data["other_side_grace"] = None


async def _async_forward_once(
    hass: HomeAssistant,
    entry: ConfigEntry,
    platforms: list[Platform],
    loaded: dict[str, bool],
    loaded_key: str,
) -> None:
    """Set the platforms up and mark them loaded, in that order as seen from outside.

    Two capability messages of one device can arrive back to back (at a Home Assistant
    start: the retained one and the client's fresh one) and are handled as two tasks. The
    mark is set before the first await, so the second task finds the platform loaded
    instead of setting it up again, which Home Assistant refuses with an error.
    """
    loaded[loaded_key] = True
    try:
        await hass.config_entries.async_forward_entry_setups(entry, platforms)
    except Exception:
        loaded[loaded_key] = False
        raise


async def _async_update_platform(
    hass: HomeAssistant,
    entry: ConfigEntry,
    platform: Platform,
    loaded_key: str,
    should_load: bool,
    device_name: str,
) -> None:
    """Load or unload a platform when a HASS.Agent API capability changes."""
    loaded = hass.data[DOMAIN][entry.entry_id]["loaded"]
    is_loaded = loaded.get(loaded_key, False)

    if should_load and not is_loaded:
        _logger.debug("loading %s for device: %s [%s]", platform, device_name, entry.unique_id)
        await _async_forward_once(hass, entry, [platform], loaded, loaded_key)
        return

    if not should_load and is_loaded:
        _logger.debug("unloading %s for device: %s [%s]", platform, device_name, entry.unique_id)
        unload_ok = await hass.config_entries.async_forward_entry_unload(entry, platform)
        if unload_ok:
            loaded[loaded_key] = False
            _async_remove_platform_entities(hass, entry, platform)
        else:
            _logger.warning("failed to unload %s for device: %s [%s]", platform, device_name, entry.unique_id)
    elif not should_load:
        _async_remove_platform_entities(hass, entry, platform)


def _async_remove_platform_entities(
    hass: HomeAssistant,
    entry: ConfigEntry,
    platform: Platform,
) -> None:
    """Remove all entities for a disabled simple platform from the entity registry."""
    entity_registry = er.async_get(hass)
    for entity in list(er.async_entries_for_config_entry(entity_registry, entry.entry_id)):
        if entity.domain == platform.value:
            entity_registry.async_remove(entity.entity_id)


def _normalize_commands(commands: Any) -> tuple[tuple[str, str, str | None], ...]:
    """Return a stable command descriptor tuple from a HASS.Agent command list."""
    if not isinstance(commands, list):
        return ()

    normalized: dict[str, tuple[str, str | None]] = {}
    for command in commands:
        if not isinstance(command, dict) or not isinstance(command.get("name"), str):
            continue

        display_name = command.get("display_name")
        if not isinstance(display_name, str) or not display_name.strip():
            continue

        comment = command.get("comment")
        normalized[command["name"]] = (
            display_name.strip(),
            comment.strip() if isinstance(comment, str) and comment.strip() else None,
        )

    return tuple(
        (name, display_name, comment)
        for name, (display_name, comment) in sorted(normalized.items(), key=lambda item: item[0])
    )


@callback
def _refresh_availability(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Recompute device availability from both sides and tell the entities.

    The tray app and the Windows service are separate providers. Either one being
    alive means the device is reachable, so closing the tray app must not take the
    service's sensors down with it. Entities that know which side feeds them refine
    this further and grey out on their own.
    """
    entry_data = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    if entry_data is None:
        return

    app_online = bool(entry_data.get("app_online", True))
    service_online = entry_data.get("service", {}).get("online") is True
    available = app_online or service_online
    entry_data["available"] = available
    if not available:
        # Nothing on the PC answers, which is also how an update looks while Setup
        # replaces the files. The stored state is the old version's: kept, it would
        # bring the update entity back as "on" for the moment between the new version
        # coming online and sending its own state. Without it the entity comes back
        # unknown and shows what the PC says next.
        entry_data.pop(UPDATE_STATE_STORAGE_KEY, None)
    async_dispatcher_send(hass, availability_signal(entry.entry_id), available)


def _available_button_commands(apis: dict[str, Any], service_status: dict[str, Any]) -> tuple[tuple[str, str, str | None], ...]:
    """Return commands currently handled by either the tray app or the system service."""
    commands: dict[str, tuple[str, str | None]] = {}

    if apis.get("buttons") is True:
        commands.update({command[0]: (command[1], command[2]) for command in _normalize_commands(apis.get("commands"))})

    # Not gated on the service being online: an offline service still says what it
    # would handle, so its buttons stay in Home Assistant and simply go unavailable.
    commands.update({command[0]: (command[1], command[2]) for command in _normalize_commands(service_status.get("commands"))})

    return tuple(
        (name, display_name, comment)
        for name, (display_name, comment) in sorted(commands.items(), key=lambda item: item[0])
    )


def _normalize_custom_commands(commands: Any) -> tuple[tuple[str, str], ...]:
    """Return a stable tuple of (id, name) custom command descriptors."""
    if not isinstance(commands, list):
        return ()

    normalized: dict[str, str] = {}
    for command in commands:
        if not isinstance(command, dict):
            continue

        command_id = command.get("id")
        name = command.get("name")
        if not isinstance(command_id, str) or not command_id:
            continue
        if not isinstance(name, str) or not name.strip():
            continue

        normalized[command_id] = name.strip()

    return tuple(sorted(normalized.items(), key=lambda item: item[0]))


def _available_custom_commands(
    apis: dict[str, Any], service_status: dict[str, Any]
) -> tuple[tuple[str, str, bool, bool], ...]:
    """Return custom commands with which transports (tray/service) can run them."""
    tray = dict(_normalize_custom_commands(apis.get("custom_commands"))) if apis.get("buttons") is True else {}
    service = dict(_normalize_custom_commands(service_status.get("custom_commands")))

    merged: dict[str, tuple[str, bool, bool]] = {}
    for command_id in {*tray, *service}:
        name = tray.get(command_id) or service.get(command_id) or command_id
        merged[command_id] = (name, command_id in tray, command_id in service)

    return tuple(
        (command_id, name, in_tray, in_service)
        for command_id, (name, in_tray, in_service) in sorted(merged.items(), key=lambda item: item[0])
    )


def _normalize_custom_sensors(sensors: Any) -> tuple[tuple[str, str, str, str, str | None, str | None, str | None, str | None], ...]:
    """Return a stable tuple of custom sensor descriptors."""
    if not isinstance(sensors, list):
        return ()

    normalized = []
    for sensor in sensors:
        if not isinstance(sensor, dict):
            continue

        sensor_id = sensor.get("id")
        sensor_type = sensor.get("type")
        name = sensor.get("name")
        parameter = sensor.get("parameter")
        if not all(isinstance(value, str) and value for value in (sensor_id, sensor_type, name, parameter)):
            continue

        normalized.append(
            (
                sensor_id,
                sensor_type,
                name,
                parameter,
                sensor.get("unit") if isinstance(sensor.get("unit"), str) else None,
                sensor.get("device_class") if isinstance(sensor.get("device_class"), str) else None,
                sensor.get("state_class") if isinstance(sensor.get("state_class"), str) else None,
                sensor.get("icon") if isinstance(sensor.get("icon"), str) else None,
            )
        )

    return tuple(sorted(normalized, key=lambda item: item[0]))


def _normalize_standard_sensors(sensors: Any) -> tuple[tuple[str, str], ...]:
    """Return a stable tuple of standard sensor descriptors."""
    if not isinstance(sensors, list):
        return ()

    normalized: dict[str, str] = {}
    for sensor in sensors:
        if not isinstance(sensor, dict) or not isinstance(sensor.get("key"), str):
            continue

        name = sensor.get("name")
        if not isinstance(name, str) or not name.strip():
            continue

        # A client from before the rename, or one advertising the old key next to the new.
        normalized.setdefault(current_sensor_key(sensor["key"]), name.strip())

    return tuple(sorted(normalized.items(), key=lambda item: item[0]))


def _available_standard_sensors(apis: dict[str, Any], service_status: dict[str, Any]) -> tuple[tuple[str, str], ...]:
    """Return standard sensors currently handled by either app or service."""
    sensors = (
        dict(_normalize_standard_sensors(apis.get("standard_sensors")))
        if apis.get("system_sensors") is True
        else {}
    )

    if service_status.get("system_sensors") is True:
        sensors.update(dict(_normalize_standard_sensors(service_status.get("standard_sensors"))))

    return tuple(sorted(sensors.items(), key=lambda item: item[0]))


def _available_custom_sensors(apis: dict[str, Any], service_status: dict[str, Any]) -> tuple[tuple[str, str, str, str, str | None, str | None, str | None, str | None], ...]:
    """Return custom sensors currently handled by either app or service."""
    sensors: dict[str, tuple[str, str, str, str, str | None, str | None, str | None, str | None]] = {}

    if apis.get("system_sensors") is True:
        for sensor in _normalize_custom_sensors(apis.get("custom_sensors")):
            sensors[sensor[0]] = sensor

    if service_status.get("system_sensors") is True:
        for sensor in _normalize_custom_sensors(service_status.get("custom_sensors")):
            sensors[sensor[0]] = sensor

    return tuple(sorted(sensors.values(), key=lambda item: item[0]))


def _button_update_signal(entry_id: str) -> str:
    """Return the dispatcher signal for button state updates."""
    return SIGNAL_BUTTONS_UPDATED.format(entry_id)


def _button_unique_id(entry: ConfigEntry, command: str) -> str:
    """Return the unique ID used by the command button entity."""
    return f"button_{entry.unique_id}_{command}"


def _sensor_unique_id(entry: ConfigEntry, sensor_id: str) -> str:
    """Return the unique ID used by a custom sensor entity."""
    return f"sensor_{entry.unique_id}_custom_{sensor_id}"


def _standard_sensor_unique_id(entry: ConfigEntry, sensor_key: str) -> str:
    """Return the unique ID used by a standard sensor entity."""
    return f"sensor_{entry.unique_id}_{sensor_key}"


def _custom_command_unique_id(entry: ConfigEntry, command_id: str) -> str:
    """Return the unique ID used by a custom command button entity."""
    return f"button_{entry.unique_id}_customcmd_{command_id}"


def _async_remove_inactive_button_entities(
    hass: HomeAssistant,
    entry: ConfigEntry,
    active_commands: set[str],
    active_custom_ids: set[str],
) -> None:
    """Remove disabled command button entities from the entity registry."""
    entity_registry = er.async_get(hass)

    for command in BUTTON_ENTITY_COMMANDS - active_commands:
        entity_id = entity_registry.async_get_entity_id(
            Platform.BUTTON.value,
            DOMAIN,
            _button_unique_id(entry, command),
        )
        if entity_id is not None:
            entity_registry.async_remove(entity_id)

    custom_prefix = f"button_{entry.unique_id}_customcmd_"
    for entity in list(er.async_entries_for_config_entry(entity_registry, entry.entry_id)):
        if entity.domain != Platform.BUTTON.value or not entity.unique_id.startswith(custom_prefix):
            continue
        command_id = entity.unique_id.removeprefix(custom_prefix)
        if command_id not in active_custom_ids:
            entity_registry.async_remove(entity.entity_id)


def _async_remove_inactive_custom_sensor_entities(
    hass: HomeAssistant,
    entry: ConfigEntry,
    active_sensor_ids: set[str],
) -> None:
    """Remove disabled custom sensor entities from the entity registry."""
    entity_registry = er.async_get(hass)

    for entity in list(er.async_entries_for_config_entry(entity_registry, entry.entry_id)):
        if entity.domain != Platform.SENSOR.value or not entity.unique_id.startswith(f"sensor_{entry.unique_id}_custom_"):
            continue

        sensor_id = entity.unique_id.removeprefix(f"sensor_{entry.unique_id}_custom_")
        if sensor_id not in active_sensor_ids:
            entity_registry.async_remove(entity.entity_id)


def _async_remove_inactive_standard_sensor_entities(
    hass: HomeAssistant,
    entry: ConfigEntry,
    active_sensor_keys: set[str],
) -> None:
    """Remove disabled standard sensor entities from the entity registry."""
    entity_registry = er.async_get(hass)

    for entity in list(er.async_entries_for_config_entry(entity_registry, entry.entry_id)):
        if entity.domain == Platform.SELECT.value:
            # An audio select exists while the agent advertises the sensor it belongs to.
            for sensor_key, select_key in (
                ("audio_output_device", "audio_output"),
                ("audio_input_device", "audio_input"),
            ):
                if (
                    entity.unique_id == f"select_{entry.unique_id}_{select_key}"
                    and sensor_key not in active_sensor_keys
                ):
                    entity_registry.async_remove(entity.entity_id)
            continue
        if entity.domain == Platform.LIGHT.value:
            # The display light exists while the agent advertises its brightness.
            if (
                entity.unique_id == f"light_{entry.unique_id}_display"
                and "display_brightness" not in active_sensor_keys
            ):
                entity_registry.async_remove(entity.entity_id)
            continue
        if entity.domain != Platform.SENSOR.value:
            continue
        if entity.unique_id.startswith(f"sensor_{entry.unique_id}_custom_"):
            continue
        if not entity.unique_id.startswith(f"sensor_{entry.unique_id}_"):
            continue

        sensor_key = entity.unique_id.removeprefix(f"sensor_{entry.unique_id}_")
        if sensor_key not in active_sensor_keys:
            entity_registry.async_remove(entity.entity_id)


def _async_remove_inactive_audio_device_entities(
    hass: HomeAssistant,
    entry: ConfigEntry,
    active_audio_keys: set[str],
) -> None:
    """Remove the volume and mute entities of audio devices that are no longer chosen."""
    entity_registry = er.async_get(hass)

    for entity in list(er.async_entries_for_config_entry(entity_registry, entry.entry_id)):
        if entity.domain not in (Platform.NUMBER.value, Platform.SWITCH.value):
            continue
        prefix = f"{entity.domain}_{entry.unique_id}_audio_"
        if entity.unique_id.startswith(prefix) and entity.unique_id.removeprefix(prefix) not in active_audio_keys:
            entity_registry.async_remove(entity.entity_id)


async def _async_update_button_platform(
    hass: HomeAssistant,
    entry: ConfigEntry,
    should_load: bool,
    device_name: str,
    command_signature: tuple[tuple[str, str, str | None], ...],
    custom_command_signature: tuple[tuple[str, str, bool, bool], ...],
) -> None:
    """Load, unload, or reload button entities when the command list changes."""
    entry_data = hass.data[DOMAIN][entry.entry_id]
    loaded = entry_data["loaded"]
    is_loaded = loaded.get("button", False)
    previous_signature = tuple(entry_data.get(BUTTON_COMMANDS_STORAGE_KEY, ()))
    previous_custom_signature = tuple(entry_data.get(CUSTOM_COMMANDS_STORAGE_KEY, ()))
    active_commands = {command[0] for command in command_signature}
    active_custom_ids = {command[0] for command in custom_command_signature}

    if (
        should_load
        and is_loaded
        and previous_signature == command_signature
        and previous_custom_signature == custom_command_signature
    ):
        if _both_sides_known(entry, entry_data):
            _async_remove_inactive_button_entities(hass, entry, active_commands, active_custom_ids)
        return

    if is_loaded:
        _logger.debug("unloading button for device: %s [%s]", device_name, entry.unique_id)
        unload_ok = await hass.config_entries.async_forward_entry_unload(entry, Platform.BUTTON)
        if not unload_ok:
            _logger.warning("failed to unload button for device: %s [%s]", device_name, entry.unique_id)
            return

        loaded["button"] = False

    if _both_sides_known(entry, entry_data):
        _async_remove_inactive_button_entities(hass, entry, active_commands, active_custom_ids)
    entry_data[BUTTON_COMMANDS_STORAGE_KEY] = command_signature
    entry_data[CUSTOM_COMMANDS_STORAGE_KEY] = custom_command_signature

    if should_load:
        _logger.debug(
            "loading button for device: %s [%s] commands=%s custom=%s",
            device_name,
            entry.unique_id,
            command_signature,
            custom_command_signature,
        )
        await _async_forward_once(hass, entry, [Platform.BUTTON], loaded, "button")


async def _async_update_sensor_platform(
    hass: HomeAssistant,
    entry: ConfigEntry,
    should_load: bool,
    device_name: str,
    custom_sensors: tuple[tuple[str, str, str, str, str | None, str | None, str | None, str | None], ...],
    standard_sensors: tuple[tuple[str, str], ...],
) -> None:
    """Load or unload the sensor entities, or bring them in line with a changed list.

    A changed list is applied in place: the sensors nothing changed about stay as they
    are, without a moment of being unavailable. The display light and the audio selects
    are built from sensor keys, so they follow in the same way.
    """
    entry_data = hass.data[DOMAIN][entry.entry_id]
    loaded = entry_data["loaded"]
    is_loaded = loaded.get("sensor", False)
    previous_custom_signature = tuple(entry_data.get(CUSTOM_SENSORS_STORAGE_KEY, ()))
    previous_standard_signature = tuple(entry_data.get(STANDARD_SENSORS_STORAGE_KEY, ()))
    active_sensor_ids = {sensor[0] for sensor in custom_sensors}
    active_standard_keys = {sensor[0] for sensor in standard_sensors}
    # Not on the word of one side alone, right after a start: the other one's sensors
    # would be taken out of Home Assistant and made again a moment later.
    may_remove = _both_sides_known(entry, entry_data)

    if should_load and is_loaded:
        if (
            previous_custom_signature != custom_sensors
            or previous_standard_signature != standard_sensors
            or entry_data.get("sensor_lists_pending")
        ):
            entry_data[CUSTOM_SENSORS_STORAGE_KEY] = custom_sensors
            entry_data[STANDARD_SENSORS_STORAGE_KEY] = standard_sensors
            # Received is not applied: if a platform fails on the way, the same lists
            # coming again are not taken for done.
            entry_data["sensor_lists_pending"] = True
            for live in list(entry_data.get(LIVE_ENTITIES_KEY, {}).values()):
                await live.async_apply()
            entry_data["sensor_lists_pending"] = False
            # Who feeds a sensor that stayed may have changed with the lists.
            async_dispatcher_send(hass, availability_signal(entry.entry_id), entry_data.get("available", True))
        if may_remove:
            _async_remove_inactive_custom_sensor_entities(hass, entry, active_sensor_ids)
            _async_remove_inactive_standard_sensor_entities(hass, entry, active_standard_keys)
        async_dispatcher_send(hass, SIGNAL_SENSORS_UPDATED.format(entry.entry_id))
        return

    if is_loaded:
        _logger.debug("unloading sensor for device: %s [%s]", device_name, entry.unique_id)
        # The display light and the audio selects are built from sensor keys, so they
        # live and die with the sensors.
        unload_ok = await hass.config_entries.async_unload_platforms(entry, SENSOR_PLATFORMS)
        if not unload_ok:
            _logger.warning("failed to unload sensor for device: %s [%s]", device_name, entry.unique_id)
            return

        # Not hass.async_block_till_done(): that waits for every task of Home Assistant,
        # and one long-running task of another integration kept the sensors unloaded,
        # and unavailable, for as long as it ran. The unload above has already removed
        # the entities by the time it returns.
        loaded["sensor"] = False

    if may_remove:
        _async_remove_inactive_custom_sensor_entities(hass, entry, active_sensor_ids)
        _async_remove_inactive_standard_sensor_entities(hass, entry, active_standard_keys)
    entry_data[CUSTOM_SENSORS_STORAGE_KEY] = custom_sensors
    entry_data[STANDARD_SENSORS_STORAGE_KEY] = standard_sensors

    if should_load:
        _logger.debug("loading sensor for device: %s [%s]", device_name, entry.unique_id)
        await _async_forward_once(hass, entry, list(SENSOR_PLATFORMS), loaded, "sensor")


async def _async_update_audio_platform(
    hass: HomeAssistant,
    entry: ConfigEntry,
    device_name: str,
    audio_devices: tuple[tuple[str, str, str], ...] | None,
) -> None:
    """Load, unload, or reload the volume and mute entities when the chosen devices change.

    None says the tray app has not told yet what it has: at a Home Assistant start the
    service's status can come before the tray app's capabilities. Nothing is touched then,
    so the entities in the registry are not removed on a guess and come back as they were.
    """
    if audio_devices is None:
        return

    entry_data = hass.data[DOMAIN][entry.entry_id]
    loaded = entry_data["loaded"]
    is_loaded = loaded.get("audio", False)
    should_load = bool(audio_devices)

    if should_load and is_loaded and tuple(entry_data.get(AUDIO_DEVICES_STORAGE_KEY, ())) == audio_devices:
        return

    if is_loaded:
        _logger.debug("unloading audio devices for device: %s [%s]", device_name, entry.unique_id)
        unload_ok = await hass.config_entries.async_unload_platforms(entry, AUDIO_PLATFORMS)
        if not unload_ok:
            _logger.warning("failed to unload audio devices for device: %s [%s]", device_name, entry.unique_id)
            return

        loaded["audio"] = False

    _async_remove_inactive_audio_device_entities(hass, entry, {audio_device_key(device[0]) for device in audio_devices})
    entry_data[AUDIO_DEVICES_STORAGE_KEY] = audio_devices

    if should_load:
        _logger.debug("loading audio devices for device: %s [%s]", device_name, entry.unique_id)
        await _async_forward_once(hass, entry, list(AUDIO_PLATFORMS), loaded, "audio")


async def handle_apis_changed(
    hass: HomeAssistant,
    entry: ConfigEntry,
    apis: dict[str, Any] | None,
) -> None:
    """Bring the platforms of a device in line with its capabilities, one change at a time.

    Capability messages come in bursts (at a Home Assistant start: the retained MQTT
    message, the service's status, the client's answer to the announce request), each
    handled as a task of its own. Loading and unloading platforms awaits in between, and
    two of these interleaving set a platform up twice or unloaded it mid-setup. While one
    is at work, a later one only leaves its capabilities behind and returns; the one at
    work applies them when it is done, the latest winning.
    """
    entry_data = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    if entry_data is None:
        return

    if entry_data.get("apis_busy"):
        entry_data["apis_pending"] = (apis,)
        return

    entry_data["apis_busy"] = True
    try:
        while True:
            try:
                await _async_apply_apis(hass, entry, apis)
            except Exception:
                # A newer set of capabilities is waiting: that is the one that counts.
                if "apis_pending" not in entry_data:
                    raise
                _logger.exception("failed to apply capabilities for %s, applying the newer ones", entry.unique_id)
            pending = entry_data.pop("apis_pending", None)
            if pending is None:
                break
            (apis,) = pending
    finally:
        # Also on the way out with an error or a cancellation: nothing stale stays behind
        # to be applied after some later, newer change.
        entry_data["apis_busy"] = False
        entry_data.pop("apis_pending", None)


async def _async_apply_apis(
    hass: HomeAssistant,
    entry: ConfigEntry,
    apis: dict[str, Any] | None,
) -> None:
    _logger.debug("api changed for: %s", entry.unique_id)
    if apis is not None:
        if not isinstance(apis, dict):
            _logger.warning("received invalid API capabilities for %s", entry.unique_id)
            return

        device = async_get_agent_device(hass, entry)
        device_name = device.name if device is not None else entry.title

        media_player = apis.get("media_player", False)
        notifications = apis.get("notifications", False)
        notification_events = notifications and entry.data.get(CONF_URL) is None
        # The event platform also carries the hotkeys (client 10.9.0+).
        hotkeys = apis.get("hotkeys")
        has_hotkeys = isinstance(hotkeys, list) and len(hotkeys) > 0
        hotkey_signature = tuple(sorted(
            str(hotkey.get("name"))
            for hotkey in (hotkeys if has_hotkeys else [])
            if isinstance(hotkey, dict) and hotkey.get("name")
        ))
        entry_data = hass.data.get(DOMAIN, {}).get(entry.entry_id, {})
        service_status = entry_data.get("service", {})
        if not isinstance(service_status, dict):
            service_status = {}
        # Whether the sensor platform is loaded at all: again independent of who is
        # currently running, so a stopped provider greys its sensors out rather than
        # tearing the platform down.
        system_sensors = (
            apis.get("system_sensors", False)
            or service_status.get("system_sensors") is True
        ) and entry.data.get(CONF_URL) is None
        custom_sensors = _available_custom_sensors(apis, service_status)
        standard_sensors = _available_standard_sensors(apis, service_status)
        button_commands = _available_button_commands(apis, service_status)
        custom_commands = _available_custom_commands(apis, service_status)
        buttons = bool(button_commands or custom_commands) and entry.data.get(CONF_URL) is None
        # The image the Screenshot button fills: there while the tray app offers the command.
        screenshot = (
            apis.get("buttons") is True
            and any(command[0] == SCREENSHOT_COMMAND for command in _normalize_commands(apis.get("commands")))
            and entry.data.get(CONF_URL) is None
        )

        # What only the tray app offers is left as it is until the tray app is known.
        tray_app_known = _tray_app_known(entry_data, apis)
        if tray_app_known:
            await _async_update_platform(
                hass,
                entry,
                Platform.MEDIA_PLAYER,
                "media_player",
                bool(media_player),
                device_name,
            )
            await _async_update_platform(
                hass,
                entry,
                Platform.NOTIFY,
                "notifications",
                bool(notifications),
                device_name,
            )
            # The event entities are built at setup: when the list of hotkeys changes while
            # the platform is loaded, it is reloaded so the entity and its event types follow.
            loaded = hass.data[DOMAIN][entry.entry_id]["loaded"]
            hotkeys_changed = entry_data.get("hotkey_signature") != hotkey_signature
            # Unloaded only, not removed from the registry: the entities come straight back.
            if (
                loaded.get("event", False)
                and hotkeys_changed
                and await hass.config_entries.async_forward_entry_unload(entry, Platform.EVENT)
            ):
                loaded["event"] = False
            entry_data["hotkey_signature"] = hotkey_signature
            await _async_update_platform(
                hass,
                entry,
                Platform.EVENT,
                "event",
                bool(notification_events) or has_hotkeys,
                device_name,
            )
        await _async_update_sensor_platform(
            hass,
            entry,
            bool(system_sensors),
            device_name,
            custom_sensors,
            standard_sensors,
        )
        await _async_update_audio_platform(
            hass,
            entry,
            device_name,
            # Not known before the tray app's first word: nothing is removed on a guess. An
            # announcement that did come is its word, also one with nothing in it. The values
            # come with the tray app's sensor data, so with those sensors off there are no devices.
            None
            if not tray_app_known
            else normalize_audio_devices(apis.get("audio_devices"))
            if apis.get("system_sensors", False)
            else (),
        )
        await _async_update_button_platform(
            hass,
            entry,
            bool(buttons),
            device_name,
            button_commands,
            custom_commands,
        )
        if tray_app_known:
            await _async_update_platform(
                hass,
                entry,
                Platform.IMAGE,
                "image",
                bool(screenshot),
                device_name,
            )
        async_dispatcher_send(hass, _button_update_signal(entry.entry_id))


@callback
def _create_device_notification(hass: HomeAssistant, entry: ConfigEntry, title: Any, message: Any) -> None:
    """Create a persistent notification on behalf of the device (e.g. update progress)."""
    if not message:
        return
    persistent_notification.async_create(
        hass,
        str(message),
        title=str(title) if title else entry.title,
        notification_id=f"{DOMAIN}_{entry.unique_id}",
    )


# What a version looks like in the PC's update state: the release's tag as GitHub has it
# ("v10.13.0", "v10.14.0-beta.1") for the one it offers, numbers alone for the one it runs.
# Two to four numbers, and what follows a dash or a plus, short.
_OFFERED_VERSION = re.compile(r"[vV]?[0-9]{1,9}(?:\.[0-9]{1,9}){1,3}(?:[-+][0-9A-Za-z.+-]{1,64})?")


def _offered_version(value: object) -> str | None:
    """Return a version from the PC's update state as it was sent, or None when it is not one.

    The state comes from the PC, and over MQTT from whoever may publish on its topic. What
    it names as a version goes into an event and into a file Home Assistant keeps: a text
    of any length or shape is not passed on to either.
    """
    return value if isinstance(value, str) and _OFFERED_VERSION.fullmatch(value) else None


async def _async_load_announced(hass: HomeAssistant) -> None:
    """Read which version each PC last had announced, once per run of Home Assistant."""
    if UPDATE_ANNOUNCED_DATA in hass.data:
        return

    store: Store[dict[str, str]] = Store(hass, 1, UPDATE_ANNOUNCED_STORE)
    data = await store.async_load()
    # A text kept before versions were checked, that is not one, is not kept on.
    announced = {
        serial: version
        for serial, version in (data or {}).items()
        if isinstance(serial, str) and _offered_version(version) is not None
    }
    hass.data.setdefault(UPDATE_ANNOUNCED_DATA, {"store": store, "versions": announced})


@callback
def _announce_update(hass: HomeAssistant, entry: ConfigEntry, state: dict) -> None:
    """Fire hass_agent_update_available once for each new version the PC offers.

    The update entity cannot tell a new update from the same one coming back after a
    restart of the PC or of Home Assistant (it goes unknown or unavailable, then on
    again), so an automation on its state either fires again or misses an update
    released while the PC was off. The version announced last is kept per PC across
    restarts; the event fires when the PC offers a different one.
    """
    if state.get("update_available") is not True:
        return

    # Only what reads as a version is announced and kept (see _offered_version).
    latest = _offered_version(state.get("latest_version"))
    serial = entry.unique_id
    announced = hass.data.get(UPDATE_ANNOUNCED_DATA)
    if latest is None or not serial or announced is None:
        return

    versions: dict[str, str] = announced["versions"]
    if versions.get(serial) == latest:
        return

    versions[serial] = latest
    announced["store"].async_delay_save(lambda: dict(versions), 1)

    release_url = state.get("release_url")
    hass.bus.async_fire(
        EVENT_UPDATE_AVAILABLE,
        {
            CONF_DEVICE_NAME: entry.data.get("device", {}).get("name", entry.title),
            "serial_number": serial,
            "installed_version": _offered_version(state.get("installed_version")),
            "latest_version": latest,
            # The PC sends it; only a GitHub page is passed on, as on the update entity.
            "release_url": release_url if isinstance(release_url, str) and release_url.startswith("https://github.com/") else None,
        },
    )


@callback
def _sync_device_version(hass: HomeAssistant, entry: ConfigEntry, state: dict) -> None:
    """Show the installed version of the update state on the device page as well.

    The device data, which carries the version, comes from the tray app only. On a PC
    where only the service runs, as with nobody logged in, the device page kept the
    version the app had sent before the last update. The service sends the update state
    too, and the version in it is the program's, the same for the app and the service.
    """
    installed = _offered_version(state.get("installed_version"))
    if installed is None:
        return

    installed = installed.removeprefix("v").removeprefix("V")
    device = async_get_agent_device(hass, entry)
    if device is not None and device.sw_version != installed:
        dr.async_get(hass).async_update_device(device.id, sw_version=installed)


# The retry of an update state that waits for an older agent's discovered entity to go.
UPDATE_STATE_RETRY_KEY = "update_state_retry"


@callback
def _drop_update_state_retry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Drop the retry that waits with an older update state, when there is one.

    A retry carries the state it was started with. With a newer state here, applied or
    waiting in a retry of its own, the older one must not come after it: it would put
    the older version back on the update entity and on the device page.
    """
    entry_data = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    if entry_data is None:
        return

    cancel = entry_data.pop(UPDATE_STATE_RETRY_KEY, None)
    if cancel is not None:
        cancel()


@callback
def _apply_update_state(hass: HomeAssistant, entry: ConfigEntry, state: dict) -> None:
    """Store the agent's update state and create or refresh the update entity."""
    _drop_update_state_retry(hass, entry)
    entry_data = hass.data[DOMAIN][entry.entry_id]
    entry_data[UPDATE_STATE_STORAGE_KEY] = state
    _sync_device_version(hass, entry, state)
    _announce_update(hass, entry, state)

    if not entry_data["loaded"].get("update", False):
        hass.async_create_background_task(
            _async_update_platform(hass, entry, Platform.UPDATE, "update", True, entry.title),
            "hass.agent-update-platform",
        )
    else:
        async_dispatcher_send(hass, SIGNAL_UPDATE_STATE.format(entry.entry_id))


def _discovered_update_entity_id(hass: HomeAssistant, entry: ConfigEntry) -> str | None:
    """The update entity Home Assistant's MQTT discovery built from an older agent, if any.

    Agents before 10.7.3 publish a discovery config for the update entity and do
    not know to stop; while that entity exists, the integration must not add a
    second one. The agent sanitizes the serial number the same way for the id.
    """
    sanitized = re.sub(r"[^a-z0-9]", "_", entry.unique_id.strip().lower()) or "hass_agent_net10"
    return er.async_get(hass).async_get_entity_id("update", "mqtt", f"{sanitized}_hass_agent_net10_update")


@callback
def _apply_update_state_when_free(hass: HomeAssistant, entry: ConfigEntry, state: dict, attempt: int = 0) -> None:
    """Apply an update state from MQTT unless an older agent's discovered entity is in the way.

    A second entity next to the discovered one would only confuse. An agent 10.7.3+
    clears its discovery config right before it publishes the state, and Home
    Assistant removes the discovered entity a moment later, so a few short retries
    let the integration's entity take over on the same connect.
    """
    if attempt == 0:
        # A state that just arrived: the one an earlier retry still waits with is older.
        _drop_update_state_retry(hass, entry)

    discovered = _discovered_update_entity_id(hass, entry)
    if discovered is None:
        _apply_update_state(hass, entry, state)
        return

    # The event does not depend on whose entity shows the update: a PC on an older agent
    # offers a new version like any other. Announced once, whatever the retries find; the
    # device page shows the version the same way.
    _sync_device_version(hass, entry, state)
    _announce_update(hass, entry, state)

    if attempt >= 6:
        _logger.debug("update entity %s comes from MQTT discovery (older agent), not adding another", discovered)
        return

    entry_data = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    if entry_data is None:
        return

    @callback
    def _retry(_now) -> None:
        # Unloaded meanwhile, or a newer state took this retry's place: nothing to do.
        current = hass.data.get(DOMAIN, {}).get(entry.entry_id)
        if current is None or current.get(UPDATE_STATE_RETRY_KEY) is not cancel:
            return
        current.pop(UPDATE_STATE_RETRY_KEY)
        _apply_update_state_when_free(hass, entry, state, attempt + 1)

    cancel = async_call_later(hass, 5, _retry)
    entry_data[UPDATE_STATE_RETRY_KEY] = cancel


async def _async_publish_integration_info(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Tell the agent what this integration takes care of (retained, per device).

    An agent 10.7.3 or newer reads it right after connecting and leaves the update
    entity to the integration on MQTT as well; older agents ignore the topic.
    """
    integration = await async_get_integration(hass, DOMAIN)
    await mqtt.async_publish(
        hass,
        f"hass.agent/integration/{entry.unique_id}",
        json.dumps({"version": integration.version, "update_entity": True}),
        qos=0,
        retain=True,
    )


@callback
def _arm_app_offline_timeout(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Take the tray app offline unless a heartbeat comes within the timeout.

    There is no broker Last Will on the WebSocket transport. Every heartbeat arms this
    again, and so does the setup of a PC on the HA API: an app that never shows up (a PC
    with the service only, or nobody logged in) counted as online from the start, so
    commands for whichever side is up, such as Check for updates, went to an app that
    does not run, and the service left them alone.
    """
    entry_data = hass.data[DOMAIN].get(entry.entry_id)
    if entry_data is None:
        return

    cancel = entry_data.get("availability_timeout")
    if cancel is not None:
        cancel()

    @callback
    def _mark_offline(_now) -> None:
        entry_data["availability_timeout"] = None
        if not entry_data.get("app_online", True):
            return
        # The app moved to MQTT since the last heartbeat (MQTT switched on, or the
        # broker back after a failover) and said so there; its last heartbeat's
        # timer must not take it down.
        if entry_data.get("mqtt_app_online"):
            return
        entry_data["app_online"] = False
        _refresh_availability(hass, entry)

    entry_data["availability_timeout"] = async_call_later(hass, WS_AVAILABILITY_TIMEOUT, _mark_offline)


def _register_ws_listeners(hass: HomeAssistant, entry: ConfigEntry) -> list:
    """Register WebSocket event listeners for HA API failover/standalone transport."""

    @callback
    def _ws_device_update(event) -> None:
        data = event.data
        if data.get("serial_number") != entry.unique_id:
            return
        apis = data.get("apis")
        if not isinstance(apis, dict):
            return
        update_device_info(hass, entry, data)
        _async_store_device_data(hass, entry, data)
        hass.data[DOMAIN][entry.entry_id]["apis"] = apis
        _async_side_heard(hass, entry, "tray_app")
        hass.async_create_background_task(
            handle_apis_changed(hass, entry, apis), "hass.agent-ws-device"
        )

    @callback
    def _ws_service_update(event) -> None:
        """The system service announcing itself over the HA API transport.

        The WebSocket has no per-role topics, so the service publishes its status as
        its own event. Stored exactly like the MQTT service topic, so the existing
        merge of app and service capabilities works the same on both transports.
        """
        data = event.data
        if data.get("serial_number") != entry.unique_id:
            return
        status = data.get("status")
        if not isinstance(status, dict):
            return

        _apply_ws_service_status(status)

    @callback
    def _apply_ws_service_status(status: dict[str, Any]) -> None:
        entry_data = hass.data[DOMAIN][entry.entry_id]
        entry_data["service"] = status
        # Which way the service's last word came: a closed HA API connection says nothing
        # about a service that has moved to the broker since.
        entry_data["service_over_ha_api"] = True
        _async_side_heard(hass, entry, "service", status.get("online") is True)
        hass.data[DOMAIN].setdefault(SERVICE_STATUS_STORAGE_KEY, {})[entry.title] = status
        # The service going up or down changes whether the device is reachable at all.
        _refresh_availability(hass, entry)
        hass.async_create_background_task(
            handle_apis_changed(hass, entry, entry_data.get("apis", {})),
            "hass.agent-ws-service",
        )

    @callback
    def _ws_side_connection_lost(serial_number: str, side: str) -> None:
        """The last HA API connection of the tray app or of the service closed, and none came in its place.

        That is how a crash or a kill looks: no goodbye, and over the HA API no broker to
        say it with a Last Will. The tray app's missing heartbeats would tell a minute
        later; the service has no heartbeat, and stayed online for good.
        """
        if serial_number != entry.unique_id:
            return
        entry_data = hass.data[DOMAIN].get(entry.entry_id)
        if entry_data is None:
            return

        if side == SIDE_TRAY_APP:
            # On the broker by now: the Last Will there speaks for it.
            if entry_data.get("mqtt_app_online") or not entry_data.get("app_online", True):
                return
            _logger.debug("the tray app of %s lost its HA API connection and did not come back", entry.title)
            cancel = entry_data.get("availability_timeout")
            if cancel is not None:
                cancel()
                entry_data["availability_timeout"] = None
            entry_data["app_online"] = False
            _refresh_availability(hass, entry)
            return

        service = entry_data.get("service", {})
        if service.get("online") is not True or not entry_data.get("service_over_ha_api"):
            return
        _logger.debug("the service of %s lost its HA API connection and did not come back", entry.title)
        # As the service says it itself when it stops: what it offers stays, it is not running.
        _apply_ws_service_status({**service, "online": False})

    @callback
    def _ws_update_state(event) -> None:
        """The agent's update state, on the HA API transport."""
        data = event.data
        if data.get("serial_number") != entry.unique_id:
            return
        state = data.get("state")
        if not isinstance(state, dict):
            return

        _apply_update_state(hass, entry, state)

    @callback
    def _ws_sensor_update(event) -> None:
        data = event.data
        if data.get("serial_number") != entry.unique_id:
            return
        sensors = data.get("sensors")
        if sensors is not None:
            async_dispatcher_send(
                hass,
                f"hass_agent_sensor_data_{entry.entry_id}",
                sensors,
            )

    @callback
    def _ws_media_update(event) -> None:
        data = event.data
        if data.get("serial_number") != entry.unique_id:
            return
        state = data.get("state")
        if state is not None:
            async_dispatcher_send(
                hass,
                f"hass_agent_media_state_{entry.entry_id}",
                state,
            )

    @callback
    def _ws_media_thumbnail(event) -> None:
        data = event.data
        if data.get("serial_number") != entry.unique_id:
            return
        thumbnail_b64 = data.get("thumbnail")
        hass.data[DOMAIN][entry.entry_id]["thumbnail"] = thumbnail_b64
        async_dispatcher_send(
            hass,
            SIGNAL_MEDIA_THUMBNAIL.format(entry.entry_id),
            thumbnail_b64,
        )

    @callback
    def _ws_notification_action(event) -> None:
        data = event.data
        if data.get("serial_number") != entry.unique_id:
            return
        action = data.get("action")
        if action:
            async_dispatcher_send(
                hass,
                f"hass_agent_notification_action_{entry.entry_id}",
                data,
            )

    @callback
    def _ws_hotkey(event) -> None:
        data = event.data
        if data.get("serial_number") != entry.unique_id:
            return
        if data.get("hotkey"):
            async_dispatcher_send(hass, f"hass_agent_hotkey_{entry.entry_id}", data)

    @callback
    def _ws_persistent_notification(event) -> None:
        data = event.data
        if data.get("serial_number") != entry.unique_id:
            return
        _create_device_notification(hass, entry, data.get("title"), data.get("message"))

    @callback
    def _ws_availability(event) -> None:
        data = event.data
        if data.get("serial_number") != entry.unique_id:
            return
        online = bool(data.get("online"))
        entry_data = hass.data[DOMAIN].get(entry.entry_id)
        if entry_data is None:
            return

        # Cancel any pending offline timeout; each heartbeat reschedules it.
        cancel = entry_data.get("availability_timeout")
        if cancel is not None:
            cancel()
            entry_data["availability_timeout"] = None

        # The heartbeat only reports the tray app; the service has its own channel.
        if not online:
            entry_data["app_online"] = False
            _refresh_availability(hass, entry)
            return

        # A heartbeat means the app speaks over the HA API now: whatever the broker still
        # retains about it is from before, so the timeout below may judge again.
        entry_data["mqtt_app_online"] = False
        entry_data["app_online"] = True
        _refresh_availability(hass, entry)
        _arm_app_offline_timeout(hass, entry)

    return [
        hass.bus.async_listen("hass_agent_device_update", _ws_device_update),
        hass.bus.async_listen("hass_agent_service_update", _ws_service_update),
        hass.bus.async_listen("hass_agent_update_state", _ws_update_state),
        hass.bus.async_listen("hass_agent_sensor_update", _ws_sensor_update),
        hass.bus.async_listen("hass_agent_media_update", _ws_media_update),
        hass.bus.async_listen("hass_agent_media_thumbnail", _ws_media_thumbnail),
        hass.bus.async_listen("hass_agent_notification_action", _ws_notification_action),
        hass.bus.async_listen("hass_agent_hotkey", _ws_hotkey),
        hass.bus.async_listen("hass_agent_persistent_notification", _ws_persistent_notification),
        hass.bus.async_listen("hass_agent_availability", _ws_availability),
        async_dispatcher_connect(hass, SIGNAL_SIDE_CONNECTION_LOST, _ws_side_connection_lost),
    ]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up HASS.Agent from a config entry."""

    _logger.debug("setting up device from config entry: %s [%s]", entry.title, entry.unique_id)

    async_migrate_renamed_sensor_entities(hass, entry)
    hass.data.setdefault(DOMAIN, {})
    # Before anything can deliver an update state: which versions were announced already.
    await _async_load_announced(hass)

    hass.data[DOMAIN].setdefault(
        entry.entry_id,
        {
            "internal_mqtt": {},
            "apis": {},
            "service": {},
            "app_online": True,
            "available": True,
            "availability_timeout": None,
            BUTTON_COMMANDS_STORAGE_KEY: (),
            CUSTOM_SENSORS_STORAGE_KEY: (),
            STANDARD_SENSORS_STORAGE_KEY: (),
            "thumbnail": None,
            "loaded": {
                "media_player": False,
                "notifications": False,
                "event": False,
                "sensor": False,
                "button": False,
                "update": False,
            },
        },
    )

    url = entry.data.get(CONF_URL, None)
    is_ha_api = entry.data.get(CONF_HA_API, False)

    # Store the transport mode so entity platforms can check it.
    hass.data[DOMAIN][entry.entry_id]["ha_api_only"] = bool(is_ha_api)

    if url is not None:
        # --- Local HTTP API path ---
        session = async_get_clientsession(hass)
        try:
            async with session.get(
                f"{url}/info", timeout=ClientTimeout(total=60)
            ) as response:
                response.raise_for_status()
                response_json = await response.json()
        except (ClientError, TimeoutError) as ex:
            raise ConfigEntryNotReady(f"Failed to connect to HASS.Agent at {url}") from ex

        if not isinstance(response_json, dict):
            raise ConfigEntryNotReady(f"Received invalid HASS.Agent info response from {url}")

        # Another PC (or anything else) may have the address by now: the notifications and
        # the API key go only to the PC this entry was set up for.
        if response_json.get("serial_number") != entry.unique_id:
            raise ConfigEntryNotReady(
                f"Another device answers at {url}, not the HASS.Agent this entry was set up for"
            )

        update_device_info(hass, entry, response_json)

        apis = {
            "notifications": True,
            "media_player": False,  # unsupported for the moment
            "buttons": False,
            "system_sensors": False,
        }

        await handle_apis_changed(hass, entry, apis)
        hass.data[DOMAIN][entry.entry_id]["apis"] = apis

    elif is_ha_api:
        # --- HA API standalone path ---
        # Device was discovered via WebSocket event, no MQTT broker needed. There is no
        # retained message to start from on this transport: the entry keeps the last
        # device data it saw, and a device update that arrived before this setup wins.
        latest = hass.data[DOMAIN].get(WS_DEVICES_STORAGE_KEY, {}).get(entry.unique_id)
        if isinstance(latest, dict):
            _async_store_device_data(hass, entry, latest)

        update_device_info(hass, entry, entry.data)

        apis = entry.data.get("apis", {})
        hass.data[DOMAIN][entry.entry_id]["apis"] = apis

        ws_unsubs = _register_ws_listeners(hass, entry)
        hass.data[DOMAIN][entry.entry_id]["ws_unsubs"] = ws_unsubs
        _async_request_announce(hass, entry)

        await handle_apis_changed(hass, entry, apis)
        # The app starts out online; with no heartbeat by the timeout, it is not running.
        # Armed once the setup went through, so a failed one leaves no timer behind.
        if hass.data[DOMAIN][entry.entry_id].get("availability_timeout") is None:
            _arm_app_offline_timeout(hass, entry)

    else:
        # --- MQTT path (with WebSocket failover listeners) ---
        device_name = entry.data["device"]["name"]
        topic_id = entry.unique_id

        sub_state = hass.data[DOMAIN][entry.entry_id]["internal_mqtt"]

        @callback
        def updated(message: ReceiveMessage) -> None:
            if not message.payload:
                _logger.debug("received empty update message on '%s', ignoring", message.topic)
                return

            try:
                payload = json.loads(message.payload)
            except ValueError:
                _logger.warning("received invalid JSON update on '%s'", message.topic)
                return

            if not isinstance(payload, dict):
                _logger.warning("received non-object update on '%s'", message.topic)
                return

            cached = hass.data[DOMAIN][entry.entry_id]["apis"]
            apis = payload.get("apis")
            if not isinstance(apis, dict):
                _logger.warning("received update without API capabilities on '%s'", message.topic)
                return

            update_device_info(hass, entry, payload)

            hass.data[DOMAIN][entry.entry_id]["apis"] = apis
            _async_side_heard(hass, entry, "tray_app")
            if cached != apis:
                hass.async_create_background_task(handle_apis_changed(hass, entry, apis), "hass.agent-mqtt")
            else:
                hass.async_create_background_task(handle_apis_changed(hass, entry, apis), "hass.agent-mqtt-refresh")

        @callback
        def service_updated(message: ReceiveMessage) -> None:
            if not message.payload:
                _logger.debug("received empty service update on '%s', ignoring", message.topic)
                return

            try:
                payload = json.loads(message.payload)
            except ValueError:
                _logger.warning("received invalid service JSON on '%s'", message.topic)
                return

            if not isinstance(payload, dict):
                _logger.warning("received non-object service update on '%s'", message.topic)
                return

            entry_data = hass.data[DOMAIN][entry.entry_id]
            previous_online = bool(entry_data.get("service", {}).get("online"))
            previous_commands = _normalize_commands(entry_data.get("service", {}).get("commands"))
            previous_system_sensors = bool(entry_data.get("service", {}).get("system_sensors"))
            previous_custom_sensors = _normalize_custom_sensors(entry_data.get("service", {}).get("custom_sensors"))
            previous_standard_sensors = _normalize_standard_sensors(entry_data.get("service", {}).get("standard_sensors"))
            previous_custom_commands = _normalize_custom_commands(entry_data.get("service", {}).get("custom_commands"))
            entry_data["service"] = payload
            entry_data["service_over_ha_api"] = False
            # With both sides heard, what nobody names can go: looked at also when the
            # service's own word changed nothing.
            now_both_known = _async_side_heard(hass, entry, "service", payload.get("online") is True)
            hass.data[DOMAIN].setdefault(SERVICE_STATUS_STORAGE_KEY, {})[device_name] = payload
            # The service going up or down changes whether the device is reachable at all.
            _refresh_availability(hass, entry)

            online = payload.get("online") is True
            commands = _normalize_commands(payload.get("commands"))
            system_sensors = payload.get("system_sensors") is True
            custom_sensors = _normalize_custom_sensors(payload.get("custom_sensors"))
            standard_sensors = _normalize_standard_sensors(payload.get("standard_sensors"))
            custom_commands = _normalize_custom_commands(payload.get("custom_commands"))
            if (
                now_both_known
                # A sensor list that failed on the way: this word, the same as the last one, tries it again.
                or entry_data.get("sensor_lists_pending")
                or previous_online != online
                or previous_commands != commands
                or previous_system_sensors != system_sensors
                or previous_custom_sensors != custom_sensors
                or previous_standard_sensors != standard_sensors
                or previous_custom_commands != custom_commands
            ):
                cached_apis = entry_data.get("apis", {})
                hass.async_create_background_task(
                    handle_apis_changed(hass, entry, cached_apis),
                    "hass.agent-service",
                )

        @callback
        def device_notification(message: ReceiveMessage) -> None:
            if not message.payload:
                return

            try:
                payload = json.loads(message.payload)
            except ValueError:
                _logger.warning("received invalid notification JSON on '%s'", message.topic)
                return

            if not isinstance(payload, dict):
                return

            _create_device_notification(hass, entry, payload.get("title"), payload.get("message"))

        @callback
        def update_state_updated(message: ReceiveMessage) -> None:
            """The agent's update state (retained), the same one its discovered entity reads."""
            if not message.payload:
                return

            try:
                state = json.loads(message.payload)
            except ValueError:
                _logger.warning("received invalid update state JSON on '%s'", message.topic)
                return

            if not isinstance(state, dict):
                return

            _apply_update_state_when_free(hass, entry, state)

        @callback
        def availability_updated(message: ReceiveMessage) -> None:
            # This topic is published by the tray app only, so it says nothing about
            # the service — hence app_online rather than the device's availability.
            online = str(message.payload).strip().lower() == "online"
            entry_data = hass.data[DOMAIN].get(entry.entry_id)
            if entry_data is None:
                return
            entry_data["mqtt_app_online"] = online
            if online:
                # The app came to MQTT from the HA API (or back after a failover): the
                # timer of its last heartbeat would otherwise mark it offline later.
                cancel = entry_data.get("availability_timeout")
                if cancel is not None:
                    cancel()
                    entry_data["availability_timeout"] = None
            entry_data["app_online"] = online
            _refresh_availability(hass, entry)

        sub_state = async_prepare_subscribe_topics(
            hass,
            sub_state,
            {
                f"{entry.unique_id}-apis": {
                    "topic": f"hass.agent/devices/{topic_id}",
                    "msg_callback": updated,
                    "qos": 0,
                },
                f"{entry.unique_id}-service": {
                    "topic": f"hass.agent/system/{topic_id}/state",
                    "msg_callback": service_updated,
                    "qos": 0,
                },
                f"{entry.unique_id}-persistent-notification": {
                    "topic": f"hass.agent/persistent_notification/{topic_id}",
                    "msg_callback": device_notification,
                    "qos": 0,
                },
                f"{entry.unique_id}-availability": {
                    "topic": f"hass.agent/devices/{topic_id}/availability",
                    "msg_callback": availability_updated,
                    "qos": 1,
                },
                f"{entry.unique_id}-update": {
                    "topic": f"hass.agent/update/{topic_id}/state",
                    "msg_callback": update_state_updated,
                    "qos": 0,
                },
            },
        )

        await async_subscribe_topics(hass, sub_state)
        await _async_publish_integration_info(hass, entry)

        hass.data[DOMAIN][entry.entry_id]["internal_mqtt"] = sub_state

        # WebSocket failover event listeners (alongside MQTT subscriptions).
        ws_unsubs = _register_ws_listeners(hass, entry)
        hass.data[DOMAIN][entry.entry_id]["ws_unsubs"] = ws_unsubs
        _async_request_announce(hass, entry)

    # Clean up stale restart_required repair issues for this device.
    # These are created on device rename and resolved by any HA restart,
    # but the repair flow may not persist the resolution before shutdown.
    async_delete_issue(hass, DOMAIN, f"restart_required_{entry.title}")

    return True


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Clear the retained announcement of a device that is being deleted."""
    # A PC added again is told about its pending update again.
    await _async_load_announced(hass)
    announced = hass.data[UPDATE_ANNOUNCED_DATA]
    if announced["versions"].pop(entry.unique_id or "", None) is not None:
        versions = announced["versions"]
        announced["store"].async_delay_save(lambda: dict(versions), 1)

    if entry.data.get(CONF_URL) is None and not entry.data.get(CONF_HA_API, False):
        try:
            await mqtt.async_publish(hass, f"hass.agent/integration/{entry.unique_id}", "", qos=0, retain=True)
        except HomeAssistantError:
            # No broker right now: a stale retained message is harmless, the agent
            # only reads it while the device is set up here.
            pass


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""

    _logger.debug("unloading device: %s [%s]", entry.title, entry.unique_id)

    entry_data = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    if entry_data is None:
        _logger.debug("config entry (%s) has no runtime data to unload", entry.unique_id)
        return True

    # Cancel any pending HA API availability timeout.
    cancel_availability = entry_data.get("availability_timeout")
    if cancel_availability is not None:
        cancel_availability()
        entry_data["availability_timeout"] = None

    # And an update state that still waits for its retry.
    _drop_update_state_retry(hass, entry)

    # From here until the entry is gone, or the unload has failed.
    entry_data["unloading"] = True

    loaded = entry_data.get("loaded", None)

    if loaded is not None:
        platforms_to_unload = []

        if loaded.get("media_player", False):
            platforms_to_unload.append(Platform.MEDIA_PLAYER)

        if loaded.get("notifications", False):
            platforms_to_unload.append(Platform.NOTIFY)

        if loaded.get("event", False):
            platforms_to_unload.append(Platform.EVENT)

        if loaded.get("sensor", False):
            platforms_to_unload.extend(SENSOR_PLATFORMS)

        if loaded.get("audio", False):
            platforms_to_unload.extend(AUDIO_PLATFORMS)

        if loaded.get("button", False):
            platforms_to_unload.append(Platform.BUTTON)

        if loaded.get("image", False):
            platforms_to_unload.append(Platform.IMAGE)

        if loaded.get("update", False):
            platforms_to_unload.append(Platform.UPDATE)

        if platforms_to_unload:
            unload_ok = await hass.config_entries.async_unload_platforms(entry, platforms_to_unload)
            if unload_ok:
                _logger.debug("unloaded platforms %s for: %s [%s]", platforms_to_unload, entry.title, entry.unique_id)
            else:
                _logger.warning("failed to unload platforms %s for: %s [%s]", platforms_to_unload, entry.title, entry.unique_id)
                entry_data["unloading"] = False
                if entry_data.pop("other_side_grace_missed", False):
                    hass.async_create_background_task(
                        handle_apis_changed(hass, entry, entry_data.get("apis", {})),
                        "hass.agent-other-side-grace",
                    )
                return False
    else:
        _logger.warning("config entry (%s) has no apis loaded?", entry.unique_id)

    url = entry.data.get(CONF_URL, None)
    is_ha_api = entry.data.get(CONF_HA_API, False)

    if url is None:
        if not is_ha_api:
            # MQTT path — unsubscribe from MQTT topics.
            async_unsubscribe_topics(hass, entry_data["internal_mqtt"])
            service_status = hass.data[DOMAIN].get(SERVICE_STATUS_STORAGE_KEY, {})
            service_status.pop(entry.data.get("device", {}).get("name", ""), None)

        # Both MQTT and HA API paths have WebSocket event listeners.
        for unsub in entry_data.get("ws_unsubs", []):
            unsub()

    # Last, with the platforms down and nobody listening any more: a word that came
    # while the platforms were unloading cannot start the wait again after this.
    _drop_other_side_grace(entry_data)
    hass.data[DOMAIN].pop(entry.entry_id, None)

    return True


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up hass_agent integration."""

    _logger.debug("integration setup start")

    hass.data.setdefault(DOMAIN, {})

    # --- HA API WebSocket auto-discovery ---
    # When an agent connects via HA API and fires hass_agent_device_update,
    # automatically start a config flow if the device isn't known yet.
    @callback
    def _ws_auto_discover(event) -> None:
        data = event.data
        serial_number = data.get("serial_number")
        if not isinstance(serial_number, str) or not serial_number:
            return

        # Kept for the entry's own setup: at a Home Assistant start the client is often
        # back on the WebSocket, and has sent this, before its entry is set up.
        if isinstance(data.get("apis"), dict):
            hass.data[DOMAIN].setdefault(WS_DEVICES_STORAGE_KEY, {})[serial_number] = dict(data)

        # Already configured?
        for entry in hass.config_entries.async_entries(DOMAIN):
            if entry.unique_id == serial_number:
                return

        _logger.info("discovered new HASS.Agent device via HA API: %s", serial_number)
        hass.async_create_task(
            hass.config_entries.flow.async_init(
                DOMAIN,
                context={"source": "ha_api"},
                data=data,
            )
        )

    hass.bus.async_listen("hass_agent_device_update", _ws_auto_discover)

    # The HA API commands for a PC with a user of its own (not an administrator).
    ws_commands.async_register(hass)

    def should_route_to_system_service(device_name: str, command: str | None, restart_cancel: bool) -> bool:
        command_name = "restart_cancel" if restart_cancel else command
        if command_name not in SYSTEM_SERVICE_COMMANDS:
            return False

        service_status = hass.data.get(DOMAIN, {}).get(SERVICE_STATUS_STORAGE_KEY, {}).get(device_name, {})
        if not isinstance(service_status, dict) or service_status.get("online") is not True:
            return False

        commands = service_status.get("commands")
        return any(
            isinstance(command, dict) and command.get("name") == command_name
            for command in commands
        ) if isinstance(commands, list) else False

    def _entry_for_device_name(device_name: str) -> ConfigEntry | None:
        """The one entry with this device name.

        A PC names itself, so two of them can end up with the same name; a command that
        should go to one of them then goes to neither, rather than to the wrong one.
        """
        matches = [
            entry
            for entry in hass.config_entries.async_entries(DOMAIN)
            if isinstance(entry.data.get("device"), dict) and entry.data["device"].get("name") == device_name
        ]
        if len(matches) > 1:
            raise HomeAssistantError(
                f"more than one HASS.Agent device is called {device_name}; rename one of them in the Windows app"
            )
        return matches[0] if matches else None

    def serial_number_for_device_name(device_name: str) -> str | None:
        entry = _entry_for_device_name(device_name)
        return entry.unique_id if entry else None

    def _is_ha_api_only_entry(device_name: str) -> bool:
        """Check if the device is configured as HA API only (no MQTT)."""
        entry = _entry_for_device_name(device_name)
        return bool(entry and entry.data.get(CONF_HA_API, False))

    async def async_execute_command(call) -> None:
        device_name = call.data[CONF_DEVICE_NAME]
        command = call.data.get(CONF_COMMAND)
        restart_cancel = call.data[CONF_RESTART_CANCEL]

        if not restart_cancel and command is None:
            raise HomeAssistantError("command is required unless restart_cancel is true")

        payload = {CONF_RESTART_CANCEL: restart_cancel}
        if command is not None:
            payload[CONF_COMMAND] = command
        if not restart_cancel:
            payload[CONF_FORCE] = call.data[CONF_FORCE]
            payload[CONF_TIME] = call.data[CONF_TIME]
            comment = call.data.get(CONF_COMMENT)
            if comment is not None:
                payload[CONF_COMMENT] = comment

        serial_number = serial_number_for_device_name(device_name)
        if serial_number is None:
            raise HomeAssistantError(f"device not found: {device_name}")

        ha_api_only = _is_ha_api_only_entry(device_name)

        if not ha_api_only:
            topic = (
                f"hass.agent/system/{serial_number}/cmd"
                if should_route_to_system_service(device_name, command, restart_cancel)
                else f"hass.agent/buttons/{serial_number}/cmd"
            )

            await mqtt.async_publish(
                hass,
                topic,
                json.dumps(payload),
                qos=0,
                retain=False,
            )

        # Also fire on the event bus for WebSocket transport.
        hass.bus.async_fire("hass_agent_command", {
            "serial_number": serial_number,
            "command_type": "button_command",
            "payload": payload,
        })

    async def async_set_app_volume(call) -> None:
        """Set the volume or mute of one app in the volume mixer (client 10.9.0+, tray app)."""
        device_name = call.data[CONF_DEVICE_NAME]
        if CONF_VOLUME not in call.data and CONF_MUTED not in call.data:
            raise HomeAssistantError("volume or muted is required")

        serial_number = serial_number_for_device_name(device_name)
        if serial_number is None:
            raise HomeAssistantError(f"device not found: {device_name}")

        payload: dict[str, Any] = {"command": "set_app_volume", "text": call.data[CONF_APP]}
        if CONF_VOLUME in call.data:
            payload["value"] = call.data[CONF_VOLUME]
        if CONF_MUTED in call.data:
            payload["muted"] = call.data[CONF_MUTED]

        if not _is_ha_api_only_entry(device_name):
            try:
                await mqtt.async_publish(
                    hass,
                    f"hass.agent/buttons/{serial_number}/cmd",
                    json.dumps(payload),
                    qos=0,
                    retain=False,
                )
            except HomeAssistantError as err:
                # The broker being away must not keep the command from the HA API transport.
                _logger.debug("set_app_volume not sent over MQTT: %s", err)

        hass.bus.async_fire("hass_agent_command", {
            "serial_number": serial_number,
            "command_type": "button_command",
            "target": "app",
            "payload": payload,
        })

    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_APP_VOLUME,
        async_set_app_volume,
        schema=vol.Schema(
            {
                vol.Required(CONF_DEVICE_NAME): cv.string,
                vol.Required(CONF_APP): cv.string,
                vol.Optional(CONF_VOLUME): vol.All(vol.Coerce(int), vol.Range(min=0, max=100)),
                vol.Optional(CONF_MUTED): cv.boolean,
            }
        ),
    )

    service.async_register_platform_entity_service(
        hass,
        DOMAIN,
        SERVICE_SEND_NOTIFICATION,
        entity_domain=NOTIFY_DOMAIN,
        schema={
            vol.Required(ATTR_MESSAGE): cv.string,
            vol.Optional(ATTR_TITLE): cv.string,
            vol.Optional("image"): cv.string,
            vol.Optional("style"): vol.In(["toast", "window"]),
            vol.Optional("duration"): vol.All(vol.Coerce(int), vol.Range(min=1, max=60)),
            **NOTIFICATION_WINDOW_FIELDS,
            vol.Optional("actions"): vol.All(
                cv.ensure_list,
                vol.Length(max=5),
                [vol.Schema({vol.Required("action"): cv.string, vol.Optional("title"): cv.string}, extra=vol.ALLOW_EXTRA)],
            ),
            vol.Optional("inputs"): vol.All(
                cv.ensure_list,
                vol.Length(max=5),
                [vol.Schema({vol.Optional("id"): cv.string, vol.Optional("title"): cv.string}, extra=vol.ALLOW_EXTRA)],
            ),
            # The older way of giving the fields above, kept for existing automations.
            vol.Optional(ATTR_DATA, default={}): dict,
        },
        func="async_send_hass_agent_notification",
    )

    hass.services.async_register(
        DOMAIN,
        SERVICE_EXECUTE_COMMAND,
        async_execute_command,
        schema=vol.Schema(
            {
                vol.Required(CONF_DEVICE_NAME): cv.string,
                vol.Optional(CONF_COMMAND): vol.In(SYSTEM_COMMANDS),
                vol.Optional(CONF_COMMENT): cv.string,
                vol.Optional(CONF_FORCE, default=False): cv.boolean,
                vol.Optional(CONF_TIME, default=0): vol.All(vol.Coerce(int), vol.Range(min=0, max=315360000)),
                vol.Optional(CONF_RESTART_CANCEL, default=False): cv.boolean,
            }
        ),
    )

    return True
