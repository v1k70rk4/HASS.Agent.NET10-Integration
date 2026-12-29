"""WebSocket commands of the HA API transport, for a PC with a token of its own user.

Before these, the client used Home Assistant's own `fire_event` and `subscribe_events`,
which take an administrator's token: a PC that was broken into gave away a token that
can change everything in Home Assistant. With these two commands the PC can use a user
of its own who is not an administrator. What such a user may do through them is narrow:

- `hass_agent/fire` puts one of the client's own event types on the bus, for the PC's
  own serial number only. The listeners that handle them are the ones `fire_event`
  always fed, so nothing else changes.
- `hass_agent/subscribe` passes on the commands for that one PC, and nothing else
  (`subscribe_events` showed every PC's commands to every PC).

A user who is not an administrator speaks for a PC once an administrator has approved
it: a new PC through the usual discovery confirmation, a PC already set up through a
confirmation of its own. Administrators are let through, as `fire_event` lets them.

- `hass_agent/provision`, for an administrator only, is the easy way there: a PC that
  connects with an administrator's token asks for a user of its own, and gets one with
  a token, already approved for it.

- `hass_agent/screenshot` hands a screenshot the PC was asked for to that PC's image
  entity. It does not go on the bus as the client's events do: there, everything that
  listens to all events would be given the picture.

- `hass_agent/media_thumbnail` hands the cover of what the PC plays to that PC's media
  player. Off the bus as well: the recorder takes every event there for one to store,
  and a cover is too large for that.

The answer to `hass_agent/subscribe` names the last two, so a client knows which of them
this integration has.

A connection that closes says something too. The HA API has no broker with a Last Will: a
tray app that crashed was noticed only when its heartbeats stopped, and a service that
crashed was not noticed at all. What a connection sends through `hass_agent/fire` tells
whether it is the tray app's or the service's. When the last connection of a side closes
and the side is not back on a new one within `CONNECTION_LOST_GRACE`, the integration
is told that it is away (`SIGNAL_SIDE_CONNECTION_LOST`).
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import logging
from datetime import timedelta
from typing import Any

import voluptuous as vol
from homeassistant.auth.const import GROUP_ID_USER
from homeassistant.auth.models import TOKEN_TYPE_LONG_LIVED_ACCESS_TOKEN
from homeassistant.components import websocket_api
from homeassistant.config_entries import SOURCE_IGNORE, ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later

from .config_flow import valid_serial
from .const import (
    CONF_PROVISIONED_USER_ID,
    CONF_USER_ID,
    DISCOVERY_USER_ID,
    DOMAIN,
    MAX_SCREENSHOT_BYTES,
    MAX_THUMBNAIL_BYTES,
    SIDE_SERVICE,
    SIDE_TRAY_APP,
    SIGNAL_MEDIA_THUMBNAIL,
    SIGNAL_PENDING_DEVICE,
    SIGNAL_SCREENSHOT,
    SIGNAL_SIDE_CONNECTION_LOST,
)

_logger = logging.getLogger(__name__)

# The events the client sends, the ones the integration listens to.
CLIENT_EVENTS = frozenset(
    {
        "hass_agent_device_update",
        "hass_agent_service_update",
        "hass_agent_update_state",
        "hass_agent_sensor_update",
        "hass_agent_media_update",
        "hass_agent_media_thumbnail",
        "hass_agent_notification_action",
        "hass_agent_hotkey",
        "hass_agent_persistent_notification",
        "hass_agent_availability",
    }
)

# The one command a client sends itself: the tray app asks its own service to install
# an update when there is no broker to carry the request.
CLIENT_COMMANDS = frozenset({"install_update"})

# The commands a PC hands a picture over with. The answer to hass_agent/subscribe lists
# them: a client (10.14.1+) uses one only when it is named there, and sends the cover as
# an event to an integration that does not name it.
PICTURE_COMMANDS = ("hass_agent/media_thumbnail", "hass_agent/screenshot")

COMMAND_EVENT = "hass_agent_command"

# What tells whose connection it is: only the tray app sends the first two, only the
# service the third. The other events come from both.
SIDE_OF_EVENT = {
    "hass_agent_availability": SIDE_TRAY_APP,
    "hass_agent_device_update": SIDE_TRAY_APP,
    "hass_agent_service_update": SIDE_SERVICE,
}

# How long a side has to come back on a new connection, in seconds, once its last one
# closed. The client makes a lost connection again after ten seconds: without this wait
# its entities would show as unavailable at every reconnect.
CONNECTION_LOST_GRACE = 20

# In hass.data of the integration: the connections of each side, and the waits.
SIDE_CONNECTIONS_KEY = "_side_connections"

# As long as the profile page of Home Assistant offers for a long-lived token.
PROVISIONED_TOKEN_LIFETIME = timedelta(days=3650)

# How many PCs may wait for an administrator's approval for one user at a time. Each is a
# card under Discovered, with a name the user chose; without a limit anyone with a login
# could fill the list. More than one, so that a few PCs set up together with one user of
# their own all show up.
MAX_PENDING_PER_USER = 3

# In the context of a flow that asks for an approval: who asked, and for which PC.
REQUESTED_BY = "hass_agent_requested_by"
REQUESTED_FOR = "hass_agent_requested_for"
# In hass.data of the integration: the requests whose flow is being started.
REQUESTS_STARTING_KEY = "_approval_requests_starting"


class _SideConnections:
    """The HA API connections each side of each PC speaks on, and the waits for a side without one."""

    def __init__(self) -> None:
        self.live: dict[tuple[str, str], set[websocket_api.ActiveConnection]] = {}
        self.waits: dict[tuple[str, str], CALLBACK_TYPE] = {}


@callback
def _side_connections(hass: HomeAssistant) -> _SideConnections:
    return hass.data.setdefault(DOMAIN, {}).setdefault(SIDE_CONNECTIONS_KEY, _SideConnections())


@callback
def _note_side(hass: HomeAssistant, connection: websocket_api.ActiveConnection, serial_number: str, side: str) -> None:
    """This connection spoke for a side of a PC: when it closes, the side may be gone.

    A PC can have several connections of one side (a tray app for each Windows user), and
    a lost connection can close here long after the new one is up. So the side is gone
    only when none of its connections is left, and stays so for the time it is given.
    A connection whose user may no longer speak for the PC (another user was approved in
    its place) does not count as left, open as it may be: nothing it sends is taken.
    """
    sides = _side_connections(hass)
    key = (serial_number, side)
    # Never dropped, also when empty: the callbacks below hold on to this very set.
    live = sides.live.setdefault(key, set())
    # It is here, on this connection or on a new one: nothing to wait for.
    if (stop_waiting := sides.waits.pop(key, None)) is not None:
        stop_waiting()
    if connection in live:
        return
    live.add(connection)

    @callback
    def _one_left() -> bool:
        return any(may_speak_for(hass, other.user, serial_number) for other in live)

    @callback
    def _closed() -> None:
        live.discard(connection)
        # While Home Assistant stops every connection closes, and that says nothing of the PC.
        if _one_left() or hass.is_stopping or key in sides.waits:
            return

        @callback
        def _still_gone(_now: Any) -> None:
            sides.waits.pop(key, None)
            if not _one_left():
                async_dispatcher_send(hass, SIGNAL_SIDE_CONNECTION_LOST, serial_number, side)

        sides.waits[key] = async_call_later(hass, CONNECTION_LOST_GRACE, _still_gone)

    # Home Assistant calls what is kept here when the connection closes.
    connection.subscriptions[("hass_agent_side", serial_number, side)] = _closed


@callback
def async_register(hass: HomeAssistant) -> None:
    """Register the commands."""

    @callback
    def _stop_waiting(_event: Event) -> None:
        sides = _side_connections(hass)
        for stop in sides.waits.values():
            stop()
        sides.waits.clear()

    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _stop_waiting)
    websocket_api.async_register_command(hass, ws_fire)
    websocket_api.async_register_command(hass, ws_subscribe)
    websocket_api.async_register_command(hass, ws_provision)
    websocket_api.async_register_command(hass, ws_screenshot)
    websocket_api.async_register_command(hass, ws_media_thumbnail)


@callback
def _entry_for(hass: HomeAssistant, serial_number: str) -> ConfigEntry | None:
    entry = hass.config_entries.async_entry_for_domain_unique_id(DOMAIN, serial_number)
    return None if entry is None or entry.source == SOURCE_IGNORE else entry


@callback
def may_speak_for(hass: HomeAssistant, user: Any, serial_number: str) -> bool:
    """Whether this user may send and receive for this PC."""
    if user is None:
        return False
    if user.is_admin:
        return True
    entry = _entry_for(hass, serial_number)
    return entry is not None and entry.data.get(CONF_USER_ID) == user.id


@callback
def _may_ask_for(hass: HomeAssistant, user_id: str, serial_number: str) -> bool:
    """Whether this user's request for this PC is put before an administrator.

    Any user with a login can announce a PC, under any serial number and name, one already
    set up included. Two kinds of request are not passed on: one from a user this
    integration made for another PC, which is that PC's alone; and one more from a user
    who already has several PCs waiting.
    """
    if any(
        entry.unique_id != serial_number and entry.data.get(CONF_PROVISIONED_USER_ID) == user_id
        for entry in hass.config_entries.async_entries(DOMAIN)
    ):
        return False

    waiting = {
        flow["context"].get(REQUESTED_FOR)
        for flow in hass.config_entries.flow.async_progress_by_handler(DOMAIN, include_uninitialized=True)
        if flow["context"].get(REQUESTED_BY) == user_id
    }
    # And the requests whose flow has not started yet: several can come in one go.
    waiting |= {serial for asked_by, serial in _requests_starting(hass) if asked_by == user_id}
    return serial_number in waiting or len(waiting) < MAX_PENDING_PER_USER


@callback
def _requests_starting(hass: HomeAssistant) -> set[tuple[str, str]]:
    """The (user, serial number) pairs a flow is being started for."""
    return hass.data.setdefault(DOMAIN, {}).setdefault(REQUESTS_STARTING_KEY, set())


@callback
def _ask_for_approval(hass: HomeAssistant, data: dict[str, Any], user_id: str) -> None:
    """A PC announced itself with a user not approved for it: ask an administrator.

    For a new PC this is the usual discovery; for one already set up, a confirmation
    of its own. Home Assistant keeps one flow per PC, so repeated announcements do not
    pile up.
    """
    serial_number = data["serial_number"]
    if not _may_ask_for(hass, user_id, serial_number):
        return

    pending = {**data, DISCOVERY_USER_ID: user_id}
    # The manual "HA API" step, if one is open, takes it from here as well.
    async_dispatcher_send(hass, SIGNAL_PENDING_DEVICE, pending)
    starting = _requests_starting(hass)
    request = (user_id, serial_number)
    starting.add(request)
    task = hass.async_create_task(
        hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": "ha_api", REQUESTED_BY: user_id, REQUESTED_FOR: serial_number},
            data=pending,
        )
    )

    @callback
    def _started(done: asyncio.Task[Any]) -> None:
        # From here on the flow itself, while it waits, is what counts.
        starting.discard(request)
        if not done.cancelled() and done.exception() is None:
            return

        # A first step that failed, or was cancelled, leaves its flow behind: not started,
        # shown to nobody, and counted among this user's waiting PCs for good.
        if not done.cancelled():
            _logger.warning("the approval request for %s could not be started: %s", serial_number, done.exception())
        for flow in hass.config_entries.flow.async_progress_by_handler(DOMAIN, include_uninitialized=True):
            context = flow["context"]
            if (
                flow.get("step_id") is None
                and context.get(REQUESTED_BY) == user_id
                and context.get(REQUESTED_FOR) == serial_number
            ):
                hass.config_entries.flow.async_abort(flow["flow_id"])

    task.add_done_callback(_started)


@websocket_api.websocket_command(
    {
        vol.Required("type"): "hass_agent/fire",
        vol.Required("event_type"): vol.In(CLIENT_EVENTS | {COMMAND_EVENT}),
        vol.Required("event_data"): dict,
    }
)
@callback
def ws_fire(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Put one of the client's events on the bus, for the PC's own serial number."""
    event_type = msg["event_type"]
    data = msg["event_data"]
    serial_number = data.get("serial_number")
    if not valid_serial(serial_number):
        connection.send_error(msg["id"], websocket_api.ERR_INVALID_FORMAT, "serial_number is missing or not usable")
        return

    if event_type == COMMAND_EVENT and data.get("command_type") not in CLIENT_COMMANDS:
        connection.send_error(msg["id"], websocket_api.ERR_UNAUTHORIZED, "the client sends no such command")
        return

    if not may_speak_for(hass, connection.user, serial_number):
        if event_type == "hass_agent_device_update":
            _ask_for_approval(hass, data, connection.user.id)
        connection.send_error(
            msg["id"],
            websocket_api.ERR_UNAUTHORIZED,
            "this PC is not approved for this Home Assistant user yet; an administrator "
            "can confirm it under Settings > Devices & services",
        )
        return

    hass.bus.async_fire(event_type, data, context=connection.context(msg))
    if (side := SIDE_OF_EVENT.get(event_type)) is not None:
        _note_side(hass, connection, serial_number, side)
    connection.send_result(msg["id"])


@websocket_api.websocket_command(
    {
        vol.Required("type"): "hass_agent/subscribe",
        vol.Required("serial_number"): str,
    }
)
@callback
def ws_subscribe(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Pass on the commands for one PC.

    The subscription itself is allowed for any usable serial number, so a PC waiting for
    approval need not reconnect once it is approved: each command is checked as it goes.
    """
    serial_number = msg["serial_number"]
    if not valid_serial(serial_number):
        connection.send_error(msg["id"], websocket_api.ERR_INVALID_FORMAT, "serial_number is not usable")
        return

    @callback
    def forward(event: Event) -> None:
        if event.data.get("serial_number") != serial_number:
            return
        if not may_speak_for(hass, connection.user, serial_number):
            return
        connection.send_message(websocket_api.event_message(msg["id"], event.as_dict()))

    connection.subscriptions[msg["id"]] = hass.bus.async_listen(COMMAND_EVENT, forward)
    connection.send_result(msg["id"], {"commands": list(PICTURE_COMMANDS)})


@websocket_api.websocket_command(
    {
        vol.Required("type"): "hass_agent/screenshot",
        vol.Required("serial_number"): str,
        vol.Required("image"): str,
    }
)
@callback
def ws_screenshot(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Hand a screenshot to the image entity of the PC that took it.

    The picture is base64 in the message. Only the PC's own entity gets it, through a
    signal: nothing of it is put on the bus or written down.
    """
    entry = _entry_spoken_for(hass, connection, msg)
    if entry is None:
        return

    image = _picture(connection, msg, msg["image"], MAX_SCREENSHOT_BYTES)
    if image is None:
        return

    async_dispatcher_send(hass, SIGNAL_SCREENSHOT.format(entry.entry_id), image)
    connection.send_result(msg["id"])


@websocket_api.websocket_command(
    {
        vol.Required("type"): "hass_agent/media_thumbnail",
        vol.Required("serial_number"): str,
        vol.Optional("thumbnail"): vol.Any(str, None),
    }
)
@callback
def ws_media_thumbnail(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Hand the cover of what a PC plays to the media player of that PC.

    The picture is base64 in the message; a message without one says that what plays has
    no cover. Only the PC's own player gets it, through a signal. A client older than
    10.14.1 sends the cover as an event, which the recorder takes for one to store: it
    warns in the log about every cover over 32 KB, and keeps every smaller one.
    """
    entry = _entry_spoken_for(hass, connection, msg)
    if entry is None:
        return

    image = None
    if encoded := msg.get("thumbnail"):
        image = _picture(connection, msg, encoded, MAX_THUMBNAIL_BYTES)
        if image is None:
            return

    # Kept with the entry as well. The PC sends a cover once, right after it connects; a
    # player that is still being added then takes it from there when it is.
    if (entry_data := hass.data.get(DOMAIN, {}).get(entry.entry_id)) is not None:
        entry_data["thumbnail"] = image
    async_dispatcher_send(hass, SIGNAL_MEDIA_THUMBNAIL.format(entry.entry_id), image)
    connection.send_result(msg["id"])


@callback
def _entry_spoken_for(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> ConfigEntry | None:
    """The entry of the PC a picture is sent for; None, with the error sent, when it is not taken."""
    serial_number = msg["serial_number"]
    if not valid_serial(serial_number):
        connection.send_error(msg["id"], websocket_api.ERR_INVALID_FORMAT, "serial_number is not usable")
        return None

    if not may_speak_for(hass, connection.user, serial_number):
        connection.send_error(
            msg["id"],
            websocket_api.ERR_UNAUTHORIZED,
            "this PC is not approved for this Home Assistant user",
        )
        return None

    entry = _entry_for(hass, serial_number)
    if entry is None:
        connection.send_error(msg["id"], websocket_api.ERR_NOT_FOUND, "no HASS.Agent device with this serial number")
    return entry


@callback
def _picture(
    connection: websocket_api.ActiveConnection, msg: dict[str, Any], encoded: str, max_bytes: int
) -> bytes | None:
    """The picture out of its base64; None, with the error sent, when it is too large or not base64."""
    # Four characters of base64 carry three bytes: a text longer than this cannot hold a
    # picture that would be sent, so it is not decoded at all. The last four may stand for
    # one byte or for three, which only the decoded picture tells.
    image = None
    if len(encoded) <= (max_bytes + 2) // 3 * 4:
        try:
            image = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError):
            connection.send_error(msg["id"], websocket_api.ERR_INVALID_FORMAT, "the picture is not base64")
            return None
    if image is None or len(image) > max_bytes:
        connection.send_error(msg["id"], websocket_api.ERR_INVALID_FORMAT, "the picture is too large")
        return None
    return image


@callback
def _used_by_another_pc(hass: HomeAssistant, entry: ConfigEntry, user_id: str) -> bool:
    return any(
        other.entry_id != entry.entry_id and other.data.get(CONF_USER_ID) == user_id
        for other in hass.config_entries.async_entries(DOMAIN)
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): "hass_agent/provision",
        vol.Required("serial_number"): str,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_provision(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Give a PC a Home Assistant user of its own, not an administrator, and a token for it.

    Asked by the PC itself while it is connected with an administrator's token, after
    its user said yes. The user has no password, so nobody can log in with it; it is
    approved for the PC at once. A PC that has such a user already gets a new token for
    the same one.

    Why it exists: a PC set up with a token a person made in their profile usually holds
    an administrator's token. This command lets it swap that for a token of a user that is
    not one, so a PC that gets lost or taken over can do less in Home Assistant.

    Who decides: the yes is asked for on the PC, in the Windows app, before it sends this
    command; nothing here can check it. What guards the command is require_admin: only a
    caller that holds an administrator's token reaches it, and such a caller could make
    users and tokens through Home Assistant's own commands anyway. This command makes
    nothing an administrator could not, and less: never an administrator, never a user
    who can log in.
    """
    serial_number = msg["serial_number"]
    entry = _entry_for(hass, serial_number) if valid_serial(serial_number) else None
    if entry is None:
        connection.send_error(msg["id"], websocket_api.ERR_NOT_FOUND, "no HASS.Agent device with this serial number")
        return

    # Only a user this command made for this very PC is used again, and only while it is
    # still what it was made as: never a person's own account an administrator approved
    # for the PC, whose token would carry that person's rights.
    user = None
    if (user_id := entry.data.get(CONF_PROVISIONED_USER_ID)) is not None:
        user = await hass.auth.async_get_user(user_id)
        if user is not None and (
            user.is_admin
            or not user.is_active
            or user.system_generated
            or user.credentials
            or _used_by_another_pc(hass, entry, user.id)
        ):
            user = None
    if user is None:
        # Home Assistant's built-in "Users" group: what any user who is not an administrator
        # may do (states, services, events), none of the administrators' commands (other
        # users, integrations, the configuration). Like any user it may make tokens for
        # itself, never for anyone else; asking here again removes them all. Home Assistant
        # defines the group; it is the same one a person made under Settings > People
        # without "Administrator" ticked.
        user = await hass.auth.async_create_user(f"HASS.Agent {entry.title}", group_ids=[GROUP_ID_USER])

    # The user is the PC's alone: every earlier token of it goes, whatever name the PC had
    # when it was made, so asking again also replaces a token that got out.
    for old in list(user.refresh_tokens.values()):
        if old.token_type == TOKEN_TYPE_LONG_LIVED_ACCESS_TOKEN:
            hass.auth.async_remove_refresh_token(old)

    client_name = f"HASS.Agent {entry.title}"

    refresh_token = await hass.auth.async_create_refresh_token(
        user,
        client_name=client_name,
        token_type=TOKEN_TYPE_LONG_LIVED_ACCESS_TOKEN,
        access_token_expiration=PROVISIONED_TOKEN_LIFETIME,
    )
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_USER_ID: user.id, CONF_PROVISIONED_USER_ID: user.id}
    )
    connection.send_result(
        msg["id"],
        {"access_token": hass.auth.async_create_access_token(refresh_token), "user": user.name},
    )
