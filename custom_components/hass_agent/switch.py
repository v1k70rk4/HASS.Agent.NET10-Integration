"""The mute of the audio devices chosen in the tray app."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .audio_devices import AUDIO_DEVICES_STORAGE_KEY, HassAgentAudioDeviceEntity
from .const import DOMAIN
from .entity import async_get_agent_device


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> bool:
    """Set up a mute entity for every chosen audio device."""
    device = async_get_agent_device(hass, entry)
    if device is None:
        return False

    audio_devices = hass.data.get(DOMAIN, {}).get(entry.entry_id, {}).get(AUDIO_DEVICES_STORAGE_KEY, ())
    async_add_entities(
        HassAgentAudioDeviceMute(entry.entry_id, entry.unique_id, device, audio_device)
        for audio_device in audio_devices
    )
    return True


class HassAgentAudioDeviceMute(HassAgentAudioDeviceEntity, SwitchEntity):
    """Whether one output or microphone of the PC is muted: on means muted."""

    _attr_translation_key = "audio_device_mute"

    def __init__(
        self, entry_id: str, unique_id: str, device: dr.DeviceEntry, audio_device: tuple[str, str, str]
    ) -> None:
        """Initialize the mute of one audio device."""
        super().__init__("switch", entry_id, unique_id, device, audio_device)
        self._attr_icon = "mdi:microphone-off" if self.is_input else "mdi:volume-off"
        self._attr_is_on = None

    def _take(self, level: dict[str, Any]) -> None:
        """Take the mute, when the level has one."""
        muted = level.get("muted")
        if isinstance(muted, bool):
            self._attr_is_on = muted

    async def _set(self, muted: bool) -> None:
        # Not shown before the PC says it is done: a request that never arrived must not
        # read as a muted microphone. The client answers with its sensor data at once.
        await self._send("set_device_mute", muted=muted)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Mute the device."""
        await self._set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Unmute the device."""
        await self._set(False)
