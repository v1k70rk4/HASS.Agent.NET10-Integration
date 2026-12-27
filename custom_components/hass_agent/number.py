"""The volume of the audio devices chosen in the tray app."""

from __future__ import annotations

from typing import Any

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .audio_devices import AUDIO_DEVICES_STORAGE_KEY, HassAgentAudioDeviceEntity
from .const import DOMAIN
from .entity import async_get_agent_device


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> bool:
    """Set up a volume entity for every chosen audio device."""
    device = async_get_agent_device(hass, entry)
    if device is None:
        return False

    audio_devices = hass.data.get(DOMAIN, {}).get(entry.entry_id, {}).get(AUDIO_DEVICES_STORAGE_KEY, ())
    async_add_entities(
        HassAgentAudioDeviceVolume(entry.entry_id, entry.unique_id, device, audio_device)
        for audio_device in audio_devices
    )
    return True


class HassAgentAudioDeviceVolume(HassAgentAudioDeviceEntity, NumberEntity):
    """The volume of one output or microphone of the PC, in percent."""

    _attr_translation_key = "audio_device_volume"
    _attr_native_min_value = 0
    _attr_native_max_value = 100
    _attr_native_step = 1
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_mode = NumberMode.SLIDER

    def __init__(
        self, entry_id: str, unique_id: str, device: dr.DeviceEntry, audio_device: tuple[str, str, str]
    ) -> None:
        """Initialize the volume of one audio device."""
        super().__init__("number", entry_id, unique_id, device, audio_device)
        self._attr_icon = "mdi:microphone" if self.is_input else "mdi:volume-high"
        self._attr_native_value = None

    def _take(self, level: dict[str, Any]) -> None:
        """Take the volume, when the level has one that can be a volume."""
        volume = level.get("volume")
        if isinstance(volume, (int, float)) and not isinstance(volume, bool) and 0 <= volume <= 100:
            self._attr_native_value = round(volume)

    async def async_set_native_value(self, value: float) -> None:
        """Set the volume. The client reads a whole number."""
        volume = max(0, min(100, round(value)))
        await self._send("set_device_volume", value=volume)
        # Shown at once; the client confirms (or corrects) it with its next sensor data.
        self._attr_native_value = volume
        self.async_write_ha_state()
