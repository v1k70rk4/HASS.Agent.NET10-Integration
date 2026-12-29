"""Constants for the HASS.Agent integration."""

DOMAIN = "hass_agent"

# Oldest HASS.Agent .NET10 client this integration supports. Kept in step with the
# requirements table in README.md; the client has the mirror image of this check
# (MinimumIntegrationVersion) for the integration.
MINIMUM_CLIENT_VERSION = "10.2.0"
CLIENT_RELEASES_URL = "https://github.com/v1k70rk4/HASS.Agent.NET10/releases/latest"
# Where a PC still on the original HASS.Agent is sent: the steps of the switch and what
# carries over, rather than a download page for a different program.
MIGRATION_GUIDE_URL = "https://hass-agent.com/getting-started/migrating/"
# Named in the notice through a placeholder: hassfest refuses a URL written into a translation.
ISSUE_TRACKER_URL = "https://github.com/v1k70rk4/HASS.Agent.NET10/issues"

CONF_ACTION = "action"
CONF_API_KEY = "api_key"
CONF_HA_API = "ha_api"
CONF_COMMENT = "comment"
CONF_COMMAND = "command"
CONF_DEVICE_NAME = "device_name"
CONF_DEFAULT_NOTIFICATION_TITLE = "default_notification_title"
CONF_FORCE = "force"
CONF_ORIGINAL_DEVICE_NAME = "original_device_name"
# Options: the media player shows the PC as off instead of unavailable and can be turned
# on and off. Both fire a device trigger and run an optional script; turn off can also
# run one of the PC's own commands.
CONF_MEDIA_PLAYER_POWER = "media_player_power"
CONF_MEDIA_PLAYER_TURN_OFF = "media_player_turn_off"
CONF_MEDIA_PLAYER_TURN_ON_SCRIPT = "media_player_turn_on_script"
CONF_MEDIA_PLAYER_TURN_OFF_SCRIPT = "media_player_turn_off_script"
# With the Windows service still reporting the PC is on and only the app is closed: the
# player is unavailable then, not off.
CONF_MEDIA_PLAYER_SERVICE_STATE = "media_player_service_state"
MEDIA_PLAYER_TURN_OFF_NONE = "none"
# Turn off runs one of these: the script from CONF_MEDIA_PLAYER_TURN_OFF_SCRIPT, or a command.
MEDIA_PLAYER_TURN_OFF_SCRIPT = "script"
MEDIA_PLAYER_TURN_OFF_COMMANDS = ("sleep", "hibernate", "shutdown")
EVENT_TURN_ON_REQUESTED = "hass_agent_turn_on_requested"
EVENT_TURN_OFF_REQUESTED = "hass_agent_turn_off_requested"
CONF_RESTART_CANCEL = "restart_cancel"
CONF_TIME = "time"

# The Home Assistant user a PC on the HA API speaks as, when that user is not an
# administrator (see ws_commands). Set when an administrator approves the PC.
CONF_USER_ID = "user_id"
# The user hass_agent/provision made for the PC: the only one it ever gives a token again.
CONF_PROVISIONED_USER_ID = "provisioned_user_id"
# The same user, carried in the data of a discovery the approval is asked in.
DISCOVERY_USER_ID = "hass_agent_user_id"
# A PC waiting for approval announced itself; the manual HA API step listens for it.
SIGNAL_PENDING_DEVICE = "hass_agent_pending_device"
# A side of a PC (its tray app or its service) had its last HA API connection closed and
# did not come back in time. Sent with the serial number and the side.
SIGNAL_SIDE_CONNECTION_LOST = "hass_agent_side_connection_lost"
SIDE_TRAY_APP = "tray_app"
SIDE_SERVICE = "service"

EVENT_NOTIFICATION_ACTIONS = "hass_agent_notifications"

# The built-in command of the tray app that takes a screenshot: a PC that offers it gets
# the image entity next to its button.
SCREENSHOT_COMMAND = "screenshot"
# Carries a screenshot that came over the HA API to the PC's image entity. Not an event
# on the bus, where everything that listens to all events would get the picture.
SIGNAL_SCREENSHOT = "hass_agent_screenshot_{}"
# The client keeps a screenshot under 512 KB; this leaves room, and stays well under what
# one message of Home Assistant's websocket may carry (4 MiB, the picture in base64).
MAX_SCREENSHOT_BYTES = 2 * 1024 * 1024

# Carries the cover of what a PC plays, as it came over the HA API, to that PC's media
# player. Not an event on the bus either: the recorder takes every event there for one to
# store, and warns in the log about each one over 32 KB, which most covers are.
SIGNAL_MEDIA_THUMBNAIL = "hass_agent_media_thumbnail_{}"
# The client sends no cover over 512 KB (a larger one it shrinks first).
MAX_THUMBNAIL_BYTES = 512 * 1024

SIGNAL_BUTTONS_UPDATED = "hass_agent_buttons_updated_{}"
SIGNAL_SENSORS_UPDATED = "hass_agent_sensors_updated_{}"
SIGNAL_UPDATE_STATE = "hass_agent_update_state_{}"
# Where the PC's last update state is kept in the entry's data.
UPDATE_STATE_STORAGE_KEY = "update_state"
# Fired once per new version a PC offers: the update entity's state cannot tell a new update
# from the same one coming back after a restart, this can.
EVENT_UPDATE_AVAILABLE = "hass_agent_update_available"
# The version each PC (by serial number) last had announced, kept across restarts.
UPDATE_ANNOUNCED_STORE = f"{DOMAIN}.update_announced"
UPDATE_ANNOUNCED_DATA = f"{DOMAIN}_update_announced"
