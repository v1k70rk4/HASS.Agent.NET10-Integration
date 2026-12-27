"""The audio devices of a PC that have a volume and a mute entity of their own.

The tray app (client 10.14.2+) tells which outputs and microphones were chosen for it, by
their Windows id, and sends their volume and mute with its sensor data. A chosen device that
is not connected keeps its entities, which are unavailable until it is back.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from typing import Any

from homeassistant.components import mqtt
from homeassistant.components.mqtt.models import ReceiveMessage
from homeassistant.components.mqtt.subscription import (
    async_prepare_subscribe_topics,
    async_subscribe_topics,
    async_unsubscribe_topics,
)
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from .const import DOMAIN
from .entity import HassAgentAvailableEntity

_LOGGER = logging.getLogger(__name__)

AUDIO_DEVICES_STORAGE_KEY = "audio_devices"
# The key of the sensor data that carries the devices' volume and mute.
AUDIO_DEVICE_LEVELS = "audio_device_levels"

KIND_OUTPUT = "output"
KIND_INPUT = "input"

# More than a PC has; a client that sends more is not believed.
MAX_AUDIO_DEVICES = 32
_MAX_TEXT = 255
_ENDPOINT_GUID = re.compile(r"\{([0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12})\}$")


def normalize_audio_devices(devices: Any) -> tuple[tuple[str, str, str], ...]:
    """Return the chosen devices as a stable tuple of (id, name, kind)."""
    if not isinstance(devices, list):
        return ()

    normalized: dict[str, tuple[str, str, str]] = {}
    for device in devices:
        if not isinstance(device, dict):
            continue
        device_id = device.get("id")
        name = device.get("name")
        if not isinstance(device_id, str) or not device_id.strip() or len(device_id) > _MAX_TEXT:
            continue
        if not isinstance(name, str) or not name.strip():
            continue
        device_id = device_id.strip()
        kind = KIND_INPUT if device.get("kind") == KIND_INPUT else KIND_OUTPUT
        normalized.setdefault(audio_device_key(device_id), (device_id, name.strip()[:_MAX_TEXT], kind))
        if len(normalized) >= MAX_AUDIO_DEVICES:
            break

    return tuple(sorted(normalized.values(), key=lambda item: audio_device_key(item[0])))


def audio_device_key(device_id: str) -> str:
    """The part of an entity's unique id that stands for a device.

    Windows names an endpoint "{0.0.0.00000000}.{guid}": the guid is the device. Any other
    text gets a hash, so that it is safe in a unique id whatever it holds.
    """
    match = _ENDPOINT_GUID.search(device_id.strip())
    if match:
        return match.group(1).replace("-", "").lower()
    return hashlib.sha256(device_id.strip().lower().encode()).hexdigest()[:32]


def audio_device_unique_id(domain: str, serial_number: str, device_id: str) -> str:
    """The unique id of a device's volume (number) or mute (switch) entity."""
    return f"{domain}_{serial_number}_audio_{audio_device_key(device_id)}"


class HassAgentAudioDeviceEntity(HassAgentAvailableEntity):
    """What the volume and the mute entity of an audio device share."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(
        self,
        domain: str,
        entry_id: str,
        unique_id: str,
        device: dr.DeviceEntry,
        audio_device: tuple[str, str, str],
    ) -> None:
        """Initialize the entity of one audio device."""
        self._entry_id = entry_id
        self._serial_number = unique_id
        self._audio_id, audio_name, self._audio_kind = audio_device
        self._attr_translation_placeholders = {"device": audio_name}
        self._attr_unique_id = audio_device_unique_id(domain, unique_id, self._audio_id)
        self._attr_device_info = DeviceInfo(
            identifiers=device.identifiers,
            name=device.name,
            manufacturer=device.manufacturer,
            model=device.model,
            sw_version=device.sw_version,
        )
        # Whether the last sensor data of the tray app had this device in it.
        self._present = False
        self._listeners: dict[str, Any] = {}
        self._setup_availability(entry_id)

    @property
    def is_input(self) -> bool:
        """Whether the device is a microphone."""
        return self._audio_kind == KIND_INPUT

    def _provider_online(self, entry_data: dict) -> bool | None:
        """The tray app feeds this; the service has no audio session."""
        return self._app_online(entry_data)

    @property
    def available(self) -> bool:
        """Available while the tray app is up and the device is connected."""
        return bool(self._attr_available) and self._present

    @callback
    def _on_availability(self, online: bool) -> None:
        """Forget the device's last reading while the tray app is away.

        The mute or the volume can be changed at the PC meanwhile. With the tray app back,
        the entity stays unavailable until its data has the device in it again, instead of
        showing the reading from before as if it were the one of now.
        """
        self._refresh_available()
        if not self._attr_available:
            self._present = False
        self.async_write_ha_state()

    def _take(self, level: dict[str, Any]) -> None:
        """Take the entity's value out of the device's level."""
        raise NotImplementedError

    @callback
    def _apply(self, payload: Any) -> None:
        """Find the device in a sensor payload."""
        if not isinstance(payload, dict):
            return

        levels = payload.get(AUDIO_DEVICE_LEVELS)
        if not isinstance(levels, list):
            # The service's data, or a client that chose no device: says nothing of this one.
            return

        wanted = self._audio_id.lower()
        level = next(
            (
                item
                for item in levels
                if isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"].lower() == wanted
            ),
            None,
        )
        self._present = level is not None
        if level is not None:
            self._take(level)
        self.async_write_ha_state()

    @callback
    def _updated(self, message: ReceiveMessage) -> None:
        """Handle the shared sensor state topic."""
        if not message.payload:
            return
        try:
            self._apply(json.loads(message.payload))
        except ValueError:
            return

    async def async_added_to_hass(self) -> None:
        """Subscribe to the sensor state on both transports."""
        if not self.hass.data.get(DOMAIN, {}).get(self._entry_id, {}).get("ha_api_only", False):
            self._listeners = async_prepare_subscribe_topics(
                self.hass,
                self._listeners,
                {
                    f"{self._attr_unique_id}-state": {
                        "topic": f"hass.agent/sensors/{self._serial_number}/state",
                        "msg_callback": self._updated,
                        "qos": 0,
                    }
                },
            )
            await async_subscribe_topics(self.hass, self._listeners)

        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                f"hass_agent_sensor_data_{self._entry_id}",
                self._apply,
            )
        )
        await self._connect_availability()

    async def async_will_remove_from_hass(self) -> None:
        """Unsubscribe from the sensor state."""
        if self._listeners:
            async_unsubscribe_topics(self.hass, self._listeners)
            self._listeners = {}

    async def _send(self, command: str, **value: Any) -> None:
        """Ask the tray app to change the device."""
        payload = {"command": command, "text": self._audio_id, **value}

        if not self.hass.data.get(DOMAIN, {}).get(self._entry_id, {}).get("ha_api_only", False):
            try:
                await mqtt.async_publish(
                    self.hass,
                    f"hass.agent/buttons/{self._serial_number}/cmd",
                    json.dumps(payload),
                    qos=0,
                    retain=False,
                )
            except HomeAssistantError as err:
                # The broker being away must not keep the command from the HA API transport.
                _LOGGER.debug("audio device command not sent over MQTT: %s", err)

        self.hass.bus.async_fire(
            "hass_agent_command",
            {
                "serial_number": self._serial_number,
                "command_type": "button_command",
                "target": "app",
                "payload": payload,
            },
        )
