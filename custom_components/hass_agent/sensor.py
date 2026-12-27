"""Sensor platform for HASS.Agent system metrics."""

from __future__ import annotations

import json
import logging
import math
from collections.abc import Hashable
from dataclasses import replace
from datetime import datetime
from typing import Any

from homeassistant.components.mqtt.models import ReceiveMessage
from homeassistant.components.mqtt.subscription import (
    async_prepare_subscribe_topics,
    async_subscribe_topics,
    async_unsubscribe_topics,
)
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, SIGNAL_SENSORS_UPDATED
from .entity import HassAgentAvailableEntity, async_get_agent_device
from .live_entities import async_setup_live_entities
from .sensor_keys import with_current_sensor_keys

_LOGGER = logging.getLogger(__name__)


SENSOR_DESCRIPTIONS: tuple[SensorEntityDescription, ...] = (
    SensorEntityDescription(
        key="cpu_usage",
        translation_key="cpu_usage",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:cpu-64-bit",
    ),
    SensorEntityDescription(
        key="gpu_usage",
        translation_key="gpu_usage",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:expansion-card",
    ),
    SensorEntityDescription(
        key="memory_usage",
        translation_key="memory_usage",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:memory",
    ),
    SensorEntityDescription(
        key="memory_available",
        translation_key="memory_available",
        native_unit_of_measurement="MiB",
        device_class=SensorDeviceClass.DATA_SIZE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:memory",
    ),
    SensorEntityDescription(
        key="system_drive_free_percent",
        translation_key="system_drive_free",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:harddisk",
    ),
    SensorEntityDescription(
        key="system_drive",
        translation_key="system_drive_free_space",
        native_unit_of_measurement="GiB",
        device_class=SensorDeviceClass.DATA_SIZE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:harddisk",
    ),
    # Client 10.9.3-beta.5+, from the Windows service: Windows' verdict on the drives (the
    # worst of them); the temperatures and the power-on hours are attributes.
    SensorEntityDescription(
        key="drive_health",
        translation_key="drive_health",
        icon="mdi:harddisk",
        device_class=SensorDeviceClass.ENUM,
        options=["healthy", "warning", "unhealthy", "unknown"],
    ),
    # Client 10.10.2+: how full the system drive is; every drive with a letter is in the
    # attributes, keyed by it (D.free_gb, D.used_percent, ...).
    SensorEntityDescription(
        key="drive_space",
        translation_key="drive_space",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:harddisk",
    ),
    # Client 10.13.1-beta.2+: how many jobs wait in the print queues of the PC, on whichever
    # printer; every printer with its own queue and state, and the jobs, are attributes.
    SensorEntityDescription(
        key="print_jobs",
        translation_key="print_jobs",
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:printer",
    ),
    SensorEntityDescription(
        key="uptime_seconds",
        translation_key="uptime",
        native_unit_of_measurement="s",
        device_class=SensorDeviceClass.DURATION,
        icon="mdi:timer-outline",
    ),
    SensorEntityDescription(
        key="active_window",
        translation_key="active_window",
        icon="mdi:application",
    ),
    SensorEntityDescription(
        key="active_process",
        translation_key="active_process",
        icon="mdi:application-brackets",
    ),
    SensorEntityDescription(
        key="foreground_app_title",
        translation_key="foreground_app_title",
        icon="mdi:application-edit",
    ),
    SensorEntityDescription(
        key="volume",
        translation_key="volume",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:volume-high",
    ),
    SensorEntityDescription(
        key="muted",
        translation_key="muted",
        icon="mdi:volume-off",
    ),
    SensorEntityDescription(
        key="battery_level",
        translation_key="battery_level",
        native_unit_of_measurement=PERCENTAGE,
        device_class=SensorDeviceClass.BATTERY,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SensorEntityDescription(
        key="power_status",
        translation_key="power_status",
        icon="mdi:power-plug",
        device_class=SensorDeviceClass.ENUM,
        options=["no_battery", "charging", "plugged_in", "battery", "unknown"],
    ),
    SensorEntityDescription(
        key="monitor_power_state",
        translation_key="monitor_power_state",
        icon="mdi:monitor",
        device_class=SensorDeviceClass.ENUM,
        options=["off", "on", "dimmed", "unknown"],
    ),
    SensorEntityDescription(
        key="active_display",
        translation_key="active_display",
        icon="mdi:monitor-multiple",
    ),
    SensorEntityDescription(
        key="network_address",
        translation_key="network_address",
        icon="mdi:ip-network",
    ),
    SensorEntityDescription(
        key="idle_time_seconds",
        translation_key="idle_time",
        native_unit_of_measurement="s",
        device_class=SensorDeviceClass.DURATION,
        icon="mdi:account-clock",
    ),
    SensorEntityDescription(
        key="session_locked",
        translation_key="session_locked",
        icon="mdi:lock-check",
    ),
    SensorEntityDescription(
        key="user_present",
        translation_key="user_present",
        icon="mdi:account-check",
    ),
    SensorEntityDescription(
        key="clipboard_text_available",
        translation_key="clipboard_text_available",
        icon="mdi:clipboard-text",
    ),
    SensorEntityDescription(
        key="session_state",
        translation_key="session_state",
        icon="mdi:account-circle",
        device_class=SensorDeviceClass.ENUM,
        options=[
            "active", "connected", "connect_query", "shadow", "disconnected",
            "idle", "listen", "reset", "down", "init", "none", "unknown",
        ],
    ),
    SensorEntityDescription(
        key="logged_in_user",
        translation_key="logged_in_user",
        icon="mdi:account",
    ),
    SensorEntityDescription(
        key="pending_reboot",
        translation_key="pending_reboot",
        icon="mdi:update",
    ),
    SensorEntityDescription(
        key="sleep_blocked",
        translation_key="sleep_blocked",
        icon="mdi:sleep-off",
    ),
    SensorEntityDescription(
        key="windows_update_pending",
        translation_key="windows_update_pending",
        icon="mdi:microsoft-windows",
    ),
    SensorEntityDescription(
        key="bluetooth_enabled",
        translation_key="bluetooth_enabled",
        icon="mdi:bluetooth",
    ),
    SensorEntityDescription(
        key="event_log_errors_recent",
        translation_key="event_log_errors_recent",
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:alert-circle",
    ),
    SensorEntityDescription(
        key="last_shutdown_reason",
        translation_key="last_shutdown_reason",
        icon="mdi:power-plug-off",
    ),
    SensorEntityDescription(
        key="last_wake_reason",
        translation_key="last_wake_reason",
        icon="mdi:alarm",
    ),
    SensorEntityDescription(
        key="boot_time",
        translation_key="boot_time",
        device_class=SensorDeviceClass.TIMESTAMP,
        icon="mdi:clock-start",
    ),
    SensorEntityDescription(
        key="battery_time_remaining",
        translation_key="battery_time_remaining",
        native_unit_of_measurement="s",
        device_class=SensorDeviceClass.DURATION,
        icon="mdi:battery-clock",
    ),
    SensorEntityDescription(
        key="vpn_connected",
        translation_key="vpn_connected",
        icon="mdi:vpn",
    ),
    SensorEntityDescription(
        key="wifi_ssid",
        translation_key="wifi_ssid",
        icon="mdi:wifi",
    ),
    SensorEntityDescription(
        key="wifi_signal",
        translation_key="wifi_signal",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:wifi-strength-3",
    ),
    SensorEntityDescription(
        key="logged_in_users",
        translation_key="logged_in_users",
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:account-multiple",
    ),
    SensorEntityDescription(
        key="rdp_sessions",
        translation_key="rdp_sessions",
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:remote-desktop",
    ),
    SensorEntityDescription(
        key="audio_output_device",
        translation_key="audio_output_device",
        icon="mdi:speaker",
    ),
    SensorEntityDescription(
        key="audio_sessions",
        translation_key="audio_sessions",
        icon="mdi:tune-vertical",
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SensorEntityDescription(
        key="audio_input_device",
        translation_key="audio_input_device",
        icon="mdi:microphone",
    ),
    SensorEntityDescription(
        key="microphone_muted",
        translation_key="microphone_muted",
        icon="mdi:microphone-off",
    ),
    SensorEntityDescription(
        key="camera_in_use",
        translation_key="camera_in_use",
        icon="mdi:webcam",
    ),
    SensorEntityDescription(
        key="microphone_in_use",
        translation_key="microphone_in_use",
        icon="mdi:microphone",
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> bool:
    """Set up HASS.Agent system metric sensors from a config entry."""
    if async_get_agent_device(hass, entry) is None:
        return False

    await async_setup_live_entities(hass, entry, lambda: _wanted_sensors(hass, entry))
    return True


def _wanted_sensors(hass: HomeAssistant, entry: ConfigEntry) -> list[tuple[Hashable, Entity]]:
    """The sensors the PC advertises now, each with what it is built from: its name or its description."""
    device = async_get_agent_device(hass, entry)
    if device is None:
        return []

    standard_sensors = _standard_sensor_descriptors(hass, entry)
    wanted: list[tuple[Hashable, Entity]] = [
        (
            standard_sensors[description.key],
            HassAgentSystemSensor(entry.entry_id, entry.unique_id, device, description, standard_sensors[description.key]),
        )
        for description in SENSOR_DESCRIPTIONS
        if description.key in standard_sensors
    ]
    wanted.extend(
        (tuple(sorted(sensor.items(), key=lambda item: item[0])), HassAgentCustomSensor(entry.entry_id, entry.unique_id, device, sensor))
        for sensor in _custom_sensor_descriptors(hass, entry)
    )
    return wanted


def _standard_sensor_descriptors(hass: HomeAssistant, entry: ConfigEntry) -> dict[str, str]:
    """Return configured standard sensor names keyed by sensor id."""
    signature = hass.data.get(DOMAIN, {}).get(entry.entry_id, {}).get("standard_sensors", ())
    sensors: dict[str, str] = {}
    if not isinstance(signature, (tuple, list)):
        return sensors

    for item in signature:
        if not isinstance(item, (tuple, list)) or len(item) != 2:
            continue

        key, name = item
        if isinstance(key, str) and key and isinstance(name, str) and name:
            sensors[key] = name

    return sensors


def _custom_sensor_descriptors(hass: HomeAssistant, entry: ConfigEntry) -> list[dict[str, Any]]:
    """Return configured custom sensors for this entry."""
    signature = hass.data.get(DOMAIN, {}).get(entry.entry_id, {}).get("custom_sensors", ())
    sensors = []
    for item in signature:
        if not isinstance(item, (tuple, list)) or len(item) != 8:
            continue

        sensor_id, sensor_type, name, parameter, unit, device_class, state_class, icon = item
        sensors.append(
            {
                "id": sensor_id,
                "type": sensor_type,
                "name": name,
                "parameter": parameter,
                "unit": unit,
                "device_class": device_class,
                "state_class": state_class,
                "icon": icon,
            }
        )

    return sensors


def _advertises(source: object, list_key: str, wanted: str, id_key: str) -> bool:
    """Whether a side's discovery payload lists a sensor with this id."""
    if not isinstance(source, dict) or source.get("system_sensors") is not True:
        return False

    entries = source.get(list_key)
    if not isinstance(entries, list):
        return False

    return any(
        isinstance(entry, dict) and entry.get(id_key) == wanted for entry in entries
    )


class HassAgentSystemSensor(HassAgentAvailableEntity, SensorEntity):
    """HASS.Agent system metric sensor."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(
        self,
        entry_id: str,
        unique_id: str,
        device: dr.DeviceEntry,
        description: SensorEntityDescription,
        display_name: str,
    ) -> None:
        """Initialize the sensor."""
        self._entry_id = entry_id
        self.entity_description = replace(description, translation_key=None)
        self._attr_name = display_name
        self._device_name = device.name
        self._topic_id = unique_id
        self._attr_unique_id = f"sensor_{unique_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers=device.identifiers,
            name=device.name,
            manufacturer=device.manufacturer,
            model=device.model,
            sw_version=device.sw_version,
        )
        self._listeners: dict[str, Any] = {}
        self._attr_extra_state_attributes = {}
        self._setup_availability(entry_id)

    def _provider_online(self, entry_data: dict) -> bool | None:
        """Available while a side that reports this sensor is running.

        Sensors the tray app feeds go unavailable when it closes, even though the
        service keeps the device itself alive — and the other way round.
        """
        key = self.entity_description.key
        by_app = _advertises(entry_data.get("apis"), "standard_sensors", key, "key")
        by_service = _advertises(entry_data.get("service"), "standard_sensors", key, "key")
        if not by_app and not by_service:
            return None

        return (by_app and self._app_online(entry_data)) or (
            by_service and self._service_online(entry_data)
        )

    @callback
    def updated(self, message: ReceiveMessage) -> None:
        """Update the sensor with a new system metrics payload."""
        if not message.payload:
            _LOGGER.debug("received empty system metrics update on '%s', ignoring", message.topic)
            return

        try:
            payload = json.loads(message.payload)
        except ValueError:
            _LOGGER.warning("received invalid system metrics JSON on '%s'", message.topic)
            return

        if not isinstance(payload, dict):
            _LOGGER.warning("received non-object system metrics update on '%s'", message.topic)
            return

        payload = with_current_sensor_keys(payload)
        if self.entity_description.key not in payload:
            return

        value = payload.get(self.entity_description.key)
        if self.entity_description.device_class == SensorDeviceClass.TIMESTAMP and isinstance(value, str):
            try:
                value = datetime.fromisoformat(value)
            except ValueError:
                return
        elif isinstance(value, bool):
            value = "on" if value else "off"
        elif isinstance(value, str):
            value = value[:255]
        elif value is not None and not isinstance(value, int | float):
            _LOGGER.debug(
                "received unsupported value for %s on '%s'",
                self.entity_description.key,
                message.topic,
            )
            return

        attributes = payload.get("attributes")
        sensor_attributes = attributes.get(self.entity_description.key) if isinstance(attributes, dict) else None
        self._attr_extra_state_attributes = sensor_attributes if isinstance(sensor_attributes, dict) else {}
        self._attr_native_value = value
        self.async_write_ha_state()

    @callback
    def _handle_ws_sensor_data(self, payload: Any) -> None:
        """Handle sensor data received via WebSocket transport."""
        if not isinstance(payload, dict):
            return

        payload = with_current_sensor_keys(payload)
        if self.entity_description.key not in payload:
            return

        value = payload.get(self.entity_description.key)
        if self.entity_description.device_class == SensorDeviceClass.TIMESTAMP and isinstance(value, str):
            try:
                value = datetime.fromisoformat(value)
            except ValueError:
                return
        elif isinstance(value, bool):
            value = "on" if value else "off"
        elif isinstance(value, str):
            value = value[:255]
        elif value is not None and not isinstance(value, int | float):
            return

        attributes = payload.get("attributes")
        sensor_attributes = attributes.get(self.entity_description.key) if isinstance(attributes, dict) else None
        self._attr_extra_state_attributes = sensor_attributes if isinstance(sensor_attributes, dict) else {}
        self._attr_native_value = value
        self.async_write_ha_state()

    async def async_added_to_hass(self) -> None:
        """Subscribe to the shared system metrics topic."""
        if not self.hass.data.get(DOMAIN, {}).get(self._entry_id, {}).get("ha_api_only", False):
            self._listeners = async_prepare_subscribe_topics(
                self.hass,
                self._listeners,
                {
                    f"{self._attr_unique_id}-state": {
                        "topic": f"hass.agent/sensors/{self._topic_id}/state",
                        "msg_callback": self.updated,
                        "qos": 0,
                    }
                },
            )

            await async_subscribe_topics(self.hass, self._listeners)

        # Also listen for sensor data coming via WebSocket transport.
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                f"hass_agent_sensor_data_{self._entry_id}",
                self._handle_ws_sensor_data,
            )
        )

        await self._connect_availability()

    async def async_will_remove_from_hass(self) -> None:
        """Unsubscribe from system metrics updates."""
        if self._listeners:
            async_unsubscribe_topics(self.hass, self._listeners)
            self._listeners = {}


class HassAgentCustomSensor(HassAgentAvailableEntity, SensorEntity):
    """HASS.Agent user-configured metric sensor."""

    _attr_should_poll = False
    _attr_has_entity_name = False

    def __init__(
        self,
        entry_id: str,
        unique_id: str,
        device: dr.DeviceEntry,
        descriptor: dict[str, Any],
    ) -> None:
        """Initialize the custom sensor."""
        self._entry_id = entry_id
        self._sensor_id = descriptor["id"]
        self._device_name = device.name
        self._topic_id = unique_id
        self._attr_name = descriptor["name"]
        self._attr_unique_id = f"sensor_{unique_id}_custom_{self._sensor_id}"
        self._attr_native_unit_of_measurement = descriptor.get("unit")
        self._attr_icon = descriptor.get("icon")

        if descriptor.get("state_class") == "measurement":
            self._attr_state_class = SensorStateClass.MEASUREMENT

        # The client 10.9.3-beta.5+ names what the sensor measures from its unit (°C ->
        # temperature, GB -> data_size); Home Assistant then converts a °C value to °F where
        # that is the custom. Anything that is not a sensor device class is left out.
        device_class = descriptor.get("device_class")
        if isinstance(device_class, str) and device_class:
            try:
                self._attr_device_class = SensorDeviceClass(device_class)
            except ValueError:
                _LOGGER.debug("custom sensor %s: unknown device class %r ignored", self._sensor_id, device_class)

        self._attr_device_info = DeviceInfo(
            identifiers=device.identifiers,
            name=device.name,
            manufacturer=device.manufacturer,
            model=device.model,
            sw_version=device.sw_version,
        )
        self._listeners: dict[str, Any] = {}
        self._attr_extra_state_attributes = {}
        self._warned_not_numeric = False
        self._setup_availability(entry_id)

    def _provider_online(self, entry_data: dict) -> bool | None:
        """Available while a side that reports this custom sensor is running."""
        by_app = _advertises(entry_data.get("apis"), "custom_sensors", self._sensor_id, "id")
        by_service = _advertises(entry_data.get("service"), "custom_sensors", self._sensor_id, "id")
        if not by_app and not by_service:
            return None

        return (by_app and self._app_online(entry_data)) or (
            by_service and self._service_online(entry_data)
        )

    @callback
    def _apply(self, sensor: dict[str, Any]) -> None:
        """Take the value and the attributes of this sensor out of its entry in a payload."""
        value = sensor.get("value")
        if isinstance(value, bool):
            value = "on" if value else "off"
        elif isinstance(value, str):
            value = value[:255]
        elif value is not None and not isinstance(value, int | float):
            return

        # With a unit (or a state class) Home Assistant takes the sensor for a number and
        # raises on anything else, on every update. A unit set on a value that is not a
        # number, "off" for instance, is a slip in the client's settings: the state is
        # unknown until that is put right, and the log says so once.
        if isinstance(value, str) and (
            self.native_unit_of_measurement is not None or self.state_class is not None
        ):
            try:
                # "nan" and "inf" convert, and Home Assistant refuses them all the same.
                numeric = math.isfinite(float(value))
            except ValueError:
                numeric = False
            if not numeric:
                if not self._warned_not_numeric:
                    self._warned_not_numeric = True
                    _LOGGER.warning(
                        "custom sensor '%s' has a unit but reports '%s', which is not a number; "
                        "remove the unit in the Windows client or pick a numeric value",
                        self._attr_name,
                        value,
                    )
                value = None

        attributes = sensor.get("attributes")
        self._attr_extra_state_attributes = attributes if isinstance(attributes, dict) else {}
        self._attr_native_value = value
        self.async_write_ha_state()

    @callback
    def updated(self, message: ReceiveMessage) -> None:
        """Update the custom sensor with a new system metrics payload."""
        if not message.payload:
            return

        try:
            payload = json.loads(message.payload)
        except ValueError:
            _LOGGER.warning("received invalid system metrics JSON on '%s'", message.topic)
            return

        if not isinstance(payload, dict):
            return

        custom_sensors = payload.get("custom_sensors")
        if not isinstance(custom_sensors, list):
            return

        for sensor in custom_sensors:
            if not isinstance(sensor, dict) or sensor.get("id") != self._sensor_id:
                continue

            self._apply(sensor)
            return

    @callback
    def _handle_ws_sensor_data(self, payload: Any) -> None:
        """Handle sensor data received via WebSocket failover transport."""
        if not isinstance(payload, dict):
            return

        custom_sensors = payload.get("custom_sensors")
        if not isinstance(custom_sensors, list):
            return

        for sensor in custom_sensors:
            if not isinstance(sensor, dict) or sensor.get("id") != self._sensor_id:
                continue

            self._apply(sensor)
            return

    async def async_added_to_hass(self) -> None:
        """Subscribe to the shared system metrics topic."""
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                SIGNAL_SENSORS_UPDATED.format(self._entry_id),
                self.async_write_ha_state,
            )
        )

        if not self.hass.data.get(DOMAIN, {}).get(self._entry_id, {}).get("ha_api_only", False):
            self._listeners = async_prepare_subscribe_topics(
                self.hass,
                self._listeners,
                {
                    f"{self._attr_unique_id}-state": {
                        "topic": f"hass.agent/sensors/{self._topic_id}/state",
                        "msg_callback": self.updated,
                        "qos": 0,
                    }
                },
            )

            await async_subscribe_topics(self.hass, self._listeners)

        # Also listen for sensor data coming via WebSocket transport.
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                f"hass_agent_sensor_data_{self._entry_id}",
                self._handle_ws_sensor_data,
            )
        )

        await self._connect_availability()

    async def async_will_remove_from_hass(self) -> None:
        """Unsubscribe from system metrics updates."""
        if self._listeners:
            async_unsubscribe_topics(self.hass, self._listeners)
            self._listeners = {}
