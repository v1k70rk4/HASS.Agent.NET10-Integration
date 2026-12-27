"""Bringing the entities of a loaded platform in line with a changed list, in place."""

from __future__ import annotations

from collections.abc import Callable, Hashable

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import (
    EntityPlatform,
    async_get_current_platform,
)

from .const import DOMAIN

# Where the platforms of a config entry keep theirs, in the entry's shared state.
LIVE_ENTITIES_KEY = "live_entities"

_NOT_BUILT = object()


class LiveEntities:
    """The entities one platform has for a config entry, each with what it was built from.

    When a PC's list of sensors changed, the platform was unloaded and set up again: every
    entity of it went unavailable for a moment, also the ones nothing had changed about, and
    an automation on one of them saw a change that never happened. Here only the entities
    that differ are touched: one no longer wanted goes, one whose description changed is
    replaced, a new one is added.
    """

    def __init__(
        self,
        platform: EntityPlatform,
        wanted: Callable[[], list[tuple[Hashable, Entity]]],
    ) -> None:
        """Take the platform and what tells its entities: (what it is built from, the entity)."""
        self._platform = platform
        self._wanted = wanted
        self._built_from: dict[str, Hashable] = {}

    async def async_apply(self) -> None:
        """Remove, replace and add entities until the platform has the wanted ones."""
        by_unique_id = {entity.unique_id: (built_from, entity) for built_from, entity in self._wanted()}
        # What the platform has, not what was once added here: an entity renamed in Home
        # Assistant is taken off and put back by Home Assistant itself, and one deleted there
        # is gone.
        staying: set[str] = set()
        for entity in list(self._platform.entities.values()):
            unique_id = entity.unique_id
            spec = by_unique_id.get(unique_id)
            if spec is not None and spec[0] == self._built_from.get(unique_id, _NOT_BUILT):
                staying.add(unique_id)
                continue
            # Its registry entry stays: a replaced entity keeps its entity id and what was
            # set on it, and one that is no longer wanted is the caller's to take out.
            await entity.async_remove()
            self._built_from.pop(unique_id, None)

        new: list[Entity] = []
        for unique_id, (built_from, entity) in by_unique_id.items():
            if unique_id in staying:
                continue
            self._built_from[unique_id] = built_from
            new.append(entity)

        if new:
            # Waited for, so the next change finds these on the platform.
            await self._platform.async_add_entities(new)


async def async_setup_live_entities(
    hass: HomeAssistant,
    entry: ConfigEntry,
    wanted: Callable[[], list[tuple[Hashable, Entity]]],
) -> None:
    """Add a platform's entities at its setup, and keep the means to change them later."""
    platform = async_get_current_platform()
    live = LiveEntities(platform, wanted)
    entry_data = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    if entry_data is not None:
        entry_data.setdefault(LIVE_ENTITIES_KEY, {})[platform.domain] = live
    await live.async_apply()
