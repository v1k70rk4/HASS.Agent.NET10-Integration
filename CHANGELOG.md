# Changelog

Every release of the HASS.Agent .NET10 integration, newest first. The Windows client has its own [changelog](https://github.com/v1k70rk4/HASS.Agent.NET10/blob/main/CHANGELOG.md).

## 10.15.0

Going with the Windows client [10.15.0](https://github.com/v1k70rk4/HASS.Agent.NET10/releases/tag/v10.15.0): a volume and a mute entity for each audio device chosen in the client, the monitor, the position and the size of the client's notification window as fields of their own, and a PC's entities are no longer removed and made again at every start of Home Assistant. Works with every supported Windows client. Update in the Marketplace (HACS in Home Assistant before 2026.11) and restart Home Assistant.

- **New: a volume and a mute for each audio device chosen in the client.** The Windows client 10.15.0 lets you tick outputs and microphones on its **Media player** page. Each ticked device gets a `number` entity for its volume (0 to 100 percent) and a `switch` for its mute, on the PC's device in Home Assistant. They come and go without a restart of Home Assistant, and a change of the list leaves the PC's other entities alone. A device that is not connected shows as unavailable. The mute shows what the PC reports, not what was asked for, and after the tray app was away there is no reading until new data comes. They need the tray app's *System sensors*.
- **New: `monitor`, `position` and `size` as fields of `hass_agent.send_notification`.** The three choices for the client's own notification window (client 10.15.0) have inputs of their own in the action's editor, next to `style`. Inside `data` they work as before, and a field given on its own wins. In a field of its own, a position or a size that is not in the list is refused, as a wrong `style` is; inside `data` it is passed on, and the client then keeps to its own setting. A Windows notification follows none of them.
- **Fixed: a PC's entities were removed and made again at every start of Home Assistant.** After a restart of Home Assistant the tray app and the service of a PC connect one after the other. The integration acted on the first one alone: it removed the other one's entities from the entity registry and made them again a moment later. They got their ids and names back, so it was hard to notice, but an automation that started in between logged `unknown entity`. Now what only the tray app offers is left alone until the tray app is known, and the sensors and buttons that nobody names are removed only when both have spoken, or 33 seconds after the first one did. On a PC that runs only the tray app or only the service, a sensor switched off in the client right after a restart is removed when the 33 seconds are over, not at once.
- **A changed sensor list leaves the other entities alone.** Switching a sensor on or off in the client reloaded all the sensors, lights and selects of the PC. Only the entities that changed are removed, replaced or added now; the others keep their state and value.
- **Device triggers no longer read a deprecated device field.** Listing the device triggers of a PC read `DeviceEntry.config_entries`, which Home Assistant logs as deprecated since 2026.10 and removes in 2027.10. The field that replaces it is read now, on Home Assistant 2026.8 and newer; the minimum version stays 2026.6. Reported in [#261](https://github.com/v1k70rk4/HASS.Agent.NET10/issues/261#issuecomment-8153371187) by @BuddySplash, thank you!
- **Fixed: the Repairs text in Simplified Chinese had no link.** The text about an old client missed its `{issue_url}` placeholder, by @RockJesus in [#108](https://github.com/v1k70rk4/HASS.Agent.NET10-Integration/pull/108), thank you! A test now checks the placeholders of every language.
- **Hungarian: the Marketplace keeps its name** in the Repairs text.
- **The tests run against Home Assistant 2026.12.3.**

**The betas before it**, with their notes as they were:

<details markdown="1">
<summary><b>10.15.0-beta.1</b>: a volume and a mute for chosen audio devices, the notification window's monitor, position and size as fields</summary>

- **New: a volume and a mute for each audio device chosen in the client.** The Windows client 10.15.0-beta.1 lets you tick outputs and microphones on its **Media player** page. Each ticked device gets a `number` entity for its volume (0 to 100 percent) and a `switch` for its mute, on the PC's device in Home Assistant. They come and go without a restart of Home Assistant, and a change of the list leaves the PC's other entities alone. A device that is not connected shows as unavailable. The mute shows what the PC reports, not what was asked for, and after the tray app was away there is no reading until new data comes. They need the tray app's *System sensors*.
- **New: `monitor`, `position` and `size` as fields of `hass_agent.send_notification`.** The three choices for the client's own notification window (client 10.15.0-beta.1) have inputs of their own in the action's editor, next to `style`. Inside `data` they work as before, and a field given on its own wins. In a field of its own, a position or a size that is not in the list is refused, as a wrong `style` is; inside `data` it is passed on, and the client then keeps to its own setting. A Windows notification follows none of them.
- **Fixed: the Repairs text in Simplified Chinese had no link.** The text about an old client missed its `{issue_url}` placeholder, by @RockJesus in [#108](https://github.com/v1k70rk4/HASS.Agent.NET10-Integration/pull/108), thank you! A test now checks the placeholders of every language.
- **Hungarian: the Marketplace keeps its name** in the Repairs text.
- **The tests run against Home Assistant 2026.12.3.**

</details>

## 10.14.1

Going with the Windows client [10.14.1](https://github.com/v1k70rk4/HASS.Agent.NET10/releases/tag/v10.14.1): over the HA API the cover of what plays comes through a command of its own and no longer as an event, which Home Assistant's recorder warned about in its log. Works with every supported Windows client. Update in the Marketplace (HACS in Home Assistant before 2026.11) and restart Home Assistant.

- **The cover of what plays is off the event bus (HA API).** A PC on the HA API sent the cover of what it plays as an event. Home Assistant's recorder takes every event for one to store: for each cover over 32 KB it wrote `Event data for hass_agent_media_thumbnail exceed maximum size of 32768 bytes` in the log, and it kept the smaller ones in its database. The cover has a command of its own now, as the screenshot has, and goes to the PC's media player only. The Windows client 10.14.1 uses it; an older client still sends the event, which works as before. Nothing changes over MQTT.
- **Fixed: a cover that came before the media player was ready was lost.** A PC sends a cover once, right after it connects. When that was before its media player was added in Home Assistant (after a restart, or for a new PC), the player stayed without a cover until the next track. The cover is kept now, and the player takes it when it is added.
- **`disclosure.yaml`: what the integration connects to and handles.** A file in the repository lists the connections the integration makes, the credentials and tokens it handles, and what it does in Home Assistant, in a form that tools which check custom integrations can read. Nothing in how the integration works changed with it.
- **The tests run against Home Assistant 2026.11.3.**

## 10.14.0

Going with the Windows client [10.14.0](https://github.com/v1k70rk4/HASS.Agent.NET10/releases/tag/v10.14.0): the documentation link opens the website, and *Updates only at this PC* is said to be set in the Windows app, where the client 10.14.0 has it under **About → Update settings**. Works with every supported Windows client. Update in the Marketplace (HACS in Home Assistant before 2026.11) and restart Home Assistant.

- **The documentation link opens the website.** The integration's *Documentation* link in Home Assistant opens [hass-agent.com/integration](https://hass-agent.com/integration/), the integration's pages on the new website, instead of this repository.
- **Updates only at this PC is where the client has it.** The Windows client 10.14.0 moves the switch from its Danger Zone to **About → Update settings**. The error that `update.install` gives for such a PC, and the README, now say only that it is set in the Windows app, which holds for every client version.
- **The code says why each PC gets a user of its own.** The command that makes a PC's own Home Assistant user and token now says in the code why it is there, that only an administrator's token reaches it, and what that user may do: it is never an administrator and cannot log in, and it may make tokens for itself but never for anyone else. Nothing in how it works changed.

**The betas before it**, with their notes as they were:

<details markdown="1">
<summary><b>10.14.0-beta.2</b>: the code says why each PC gets a user of its own</summary>

- **The code says why each PC gets a user of its own.** The command that makes a PC's own Home Assistant user and token now says in the code why it is there, that only an administrator's token reaches it, and what that user may do: it is never an administrator and cannot log in, and it may make tokens for itself but never for anyone else. Nothing in how it works changed.

Beta.1, below, is in it: the documentation link that opens the website, and *Updates only at this PC* said to be set in the Windows app.

</details>

<details markdown="1">
<summary><b>10.14.0-beta.1</b>: the documentation link opens the website, Updates only at this PC set in the Windows app</summary>

- **The documentation link opens the website.** The integration's *Documentation* link in Home Assistant opens [hass-agent.com/integration](https://hass-agent.com/integration/), the integration's pages on the new website, instead of this repository.
- **Updates only at this PC is where the client has it.** The Windows client 10.14.0-beta.1 moves the switch from its Danger Zone to **About → Update settings**. The error that `update.install` gives for such a PC, and the README, now say only that it is set in the Windows app, which holds for every client version.

</details>

## 10.13.1

Going with the Windows client [10.13.1](https://github.com/v1k70rk4/HASS.Agent.NET10/releases/tag/v10.13.1): the PC's screenshot as an image entity, the entity of the client's Print jobs sensor, no Install button for a PC that installs updates only at the PC, and the installed version on the device page of a PC where only the service runs. Works with every supported Windows client. Update in the Marketplace (HACS in Home Assistant before 2026.11) and restart Home Assistant.

- **The PC's screenshot, as an image entity.** A PC whose tray app has the *Take a screenshot* command ticked (Windows client 10.13.1 or newer; it is off by default and can only be turned on at the PC) gets a **Take a screenshot** button and a **Screenshot** image. The PC takes a picture only when the button is pressed, never on its own; for one at regular times, press the button from an automation. The picture is kept in memory only: after a restart of Home Assistant there is none until the next one is asked for. Over the HA API it comes through a command of its own and not as an event, so it is not on Home Assistant's event bus. Unticked on the PC, both entities go. See [Screenshot](https://github.com/v1k70rk4/HASS.Agent.NET10/blob/main/docs/commands/screenshot.md).
- **The Print jobs sensor of the client.** A PC with the *Print jobs* sensor switched on (Windows client 10.13.1 or newer; it is off by default) gets a sensor with the number of jobs that wait in its print queues, on whichever printer; 0 when nothing waits. A job stays in its queue while the printer is switched off, so an automation can switch the printer's plug on when the number leaves 0. Every printer with its own queue and state, the default printer and the first jobs are in the attributes. See [Built-in sensors](https://github.com/v1k70rk4/HASS.Agent.NET10/blob/main/docs/sensors/index.md).
- **No Install for a PC that installs updates only at the PC.** A PC with *Updates only at this PC* ticked on its Danger Zone page (Windows client 10.13.1 or newer; it is off by default) refuses an install asked for from Home Assistant. Its update entity then shows the new version without the Install button, so Home Assistant lists it among the updates to install by hand, and the `update.install` action is refused here with nothing sent to the PC. Unticked on the PC, Install is back at once. A client that says nothing about it is as before. See [Updates only at the PC](https://github.com/v1k70rk4/HASS.Agent.NET10/blob/main/docs/features/updates.md#updates-only-at-the-pc).
- **The device page shows the installed version on a PC where only the service runs.** The version there came from the tray app alone, so a PC with nobody logged in kept the one from before its last update, while the update entity next to it showed the new one. The update state, which the service sends too, sets it now.
- **Fixed: on a PC with a client before 10.7.3, an older update state could come back after a newer one.** Such a PC's update entity comes from MQTT discovery, and a state that waited for it to go was applied after a newer one that came meanwhile. A newer state drops the one that waits.
- **The update event carries only what reads as a version.** `hass_agent_update_available` took the version from the PC's update state as it came, so a text of any length went into the event and into the file that keeps what was announced. Now only a version does: two to four numbers, with the `v` of a release's tag before them and a short part after a dash or a plus. The installed version is left out of the event when it is not one. The update entity shows what the PC sends, as before.

**The betas before it**, with their notes as they were:

<details markdown="1">
<summary><b>10.13.1-beta.3</b>: no Install for a PC that installs updates only at the PC</summary>

- **No Install for a PC that installs updates only at the PC.** A PC with *Updates only at this PC* ticked on its Danger Zone page (Windows client 10.13.1-beta.3 or newer; it is off by default) refuses an install asked for from Home Assistant. Its update entity then shows the new version without the Install button, so Home Assistant lists it among the updates to install by hand, and the `update.install` action is refused here with nothing sent to the PC. Unticked on the PC, Install is back at once. A client that says nothing about it is as before. See [Updates only at the PC](https://github.com/v1k70rk4/HASS.Agent.NET10/blob/main/docs/features/updates.md#updates-only-at-the-pc).

Beta.2 and beta.1, below, are in it.

</details>

<details markdown="1">
<summary><b>10.13.1-beta.2</b>: the client's Print jobs sensor</summary>

- **The Print jobs sensor of the client.** A PC with the *Print jobs* sensor switched on (Windows client 10.13.1-beta.2 or newer; it is off by default) gets a sensor with the number of jobs that wait in its print queues, on whichever printer; 0 when nothing waits. A job stays in its queue while the printer is switched off, so an automation can switch the printer's plug on when the number leaves 0. Every printer with its own queue and state, the default printer and the first jobs are in the attributes. See [Built-in sensors](https://github.com/v1k70rk4/HASS.Agent.NET10/blob/main/docs/sensors/index.md).

Beta.1, below, is in it: the PC's screenshot as an image entity, and the update event that carries only what reads as a version.

</details>

<details markdown="1">
<summary><b>10.13.1-beta.1</b>: the PC's screenshot as an image entity, the update event that carries only a version</summary>

- **The PC's screenshot, as an image entity.** A PC whose tray app has the *Take a screenshot* command ticked (Windows client 10.13.1-beta.1 or newer; it is off by default and can only be turned on at the PC) gets a **Take a screenshot** button and a **Screenshot** image. The PC takes a picture only when the button is pressed, never on its own; for one at regular times, press the button from an automation. The picture is kept in memory only: after a restart of Home Assistant there is none until the next one is asked for. Over the HA API it comes through a command of its own and not as an event, so it is not on Home Assistant's event bus. Unticked on the PC, both entities go. See [Screenshot](https://github.com/v1k70rk4/HASS.Agent.NET10/blob/main/docs/commands/screenshot.md).
- **The update event carries only what reads as a version.** `hass_agent_update_available` took the version from the PC's update state as it came, so a text of any length went into the event and into the file that keeps what was announced. Now only a version does: two to four numbers, with the `v` of a release's tag before them and a short part after a dash or a plus. The installed version is left out of the event when it is not one. The update entity shows what the PC sends, as before.

</details>

## 10.13.0

Going with the Windows client [10.13.0](https://github.com/v1k70rk4/HASS.Agent.NET10/releases/tag/v10.13.0): an event when a PC offers a new version, an update entity that no longer says "update available" for a moment while the PC comes back, and a limit on approval requests. Works with every supported Windows client. Update in the Marketplace (HACS in Home Assistant before 2026.11) and restart Home Assistant afterwards.

- **An event when a PC offers a new HASS.Agent version.** `hass_agent_update_available` fires once for that version, with `device_name`, `serial_number`, `installed_version`, `latest_version` and `release_url`; the device trigger *A new HASS.Agent version is available* is the same event for one PC. The integration remembers which version it announced, across restarts of Home Assistant and of the PC: the same update is not announced twice, and one that came out while the PC was off is announced when the PC is back. The first time it runs, an update a PC already offers is announced once. See [Home Assistant Events](https://github.com/v1k70rk4/HASS.Agent.NET10-Integration#home-assistant-events).
- **Fixed: the update entity said "update available" for a moment while the PC came back.** During an update of the app, or after the PC was off, the entity went from unavailable to the state it had before, *on*, and only then to *off*, which set off automations that wait for *on*. The state from before is dropped when neither the tray app nor the service answers, so the entity comes back as unknown until the PC reports. Reported in [#77](https://github.com/v1k70rk4/HASS.Agent.NET10-Integration/issues/77).
- **Approval requests on the HA API have a limit.** A Home Assistant user can have three PCs waiting for an administrator's approval at a time; a fourth is not shown until one of them is dealt with, and a PC that announces itself again takes no second place. The user the integration made for one PC cannot ask for another PC. From a security review of the integration.
- **The tests run against Home Assistant 2026.11.1.**

## 10.12.0

Going with the Windows client [10.12.0](https://github.com/v1k70rk4/HASS.Agent.NET10/releases/tag/v10.12.0): the notice for a PC on the old client is back, and it links the switching guide; the Marketplace categories; and the README shows a power switch for the PC. Works with every supported Windows client. Update in the Marketplace (HACS in Home Assistant before 2026.11) and restart Home Assistant afterwards.

- **Fixed: a PC on the old client got no notice at all.** The old client publishes its discovery message under the PC's name, not its serial number, and the check that a message must come on its own serial number's topic (10.9.1) dropped it before the version was looked at. The notice under **Settings → Repairs** is back for it; nothing else changes, the old client is still not added.
- **The notice for a PC on the old client links the switching guide.** *Learn more* under **Settings → Repairs** used to open the download page of HASS.Agent .NET10, as if it were an update of the old client. It now opens [Coming from HASS.Agent](https://hass-agent.com/getting-started/migrating/), which has the steps and what comes over, and the notice says that the new client is a separate program (English and Hungarian). The Windows client 10.12.0 takes the old client's settings over, so the switch is no longer a setup from scratch.
- **Categories for the Marketplace.** The manifest names the integration's categories (Computers & network, Push notifications, Media & entertainment), so the Marketplace can list it there next to the built-in integrations. Older Home Assistant versions ignore them.
- **A power switch for the PC**, in the README: how to make one with Home Assistant's Template helper, with a ping, a smart plug or the PC's own report as the state and the shutdown button for *off*. The integration does not create one, because what *on* means is yours to say. Asked for in [#70](https://github.com/v1k70rk4/HASS.Agent.NET10-Integration/issues/70). See [A power switch for the PC](https://github.com/v1k70rk4/HASS.Agent.NET10-Integration#a-power-switch-for-the-pc).

**The beta before it**, with its notes as they were:

<details markdown="1">
<summary><b>10.12.0-beta.1</b>: the notice for a PC on the old client, the Marketplace categories</summary>

- **Fixed: a PC on the old client got no notice at all.** The old client publishes its discovery message under the PC's name, not its serial number, and the check that a message must come on its own serial number's topic (10.9.1) dropped it before the version was looked at. The notice under **Settings → Repairs** is back for it; nothing else changes, the old client is still not added.
- **The notice for a PC on the old client links the switching guide.** *Learn more* under **Settings → Repairs** used to open the download page of HASS.Agent .NET10, as if it were an update of the old client. It now opens [Coming from HASS.Agent](https://hass-agent.com/getting-started/migrating/), which has the steps and what comes over, and the notice says that the new client is a separate program (English and Hungarian). The Windows client 10.12.0-beta.1 takes the old client's settings over, so the switch is no longer a setup from scratch.
- **Categories for the Marketplace.** The manifest names the integration's categories (Computers & network, Push notifications, Media & entertainment), so the Marketplace can list it there next to the built-in integrations. Older Home Assistant versions ignore them.

</details>

## 10.11.0

Going with the Windows client [10.11.0](https://github.com/v1k70rk4/HASS.Agent.NET10/releases/tag/v10.11.0): Check for updates reaches a PC on the HA API whose tray app is not running, Simplified Chinese, and the notice for a PC on the old client names the Marketplace. Works with every supported Windows client. Update in the Marketplace (HACS in Home Assistant before 2026.11) and restart Home Assistant afterwards.

- **Fixed: Check for updates got no answer from a PC on the HA API whose tray app was not running.** After a Home Assistant restart the integration took the tray app for running until it heard otherwise, and on the HA API only a heartbeat from the app could tell it otherwise. On a PC with the service only, or with nobody logged in, no heartbeat came, so the button's request and the other commands for whichever side is up went to the app, and the service left them alone. The app now counts as offline when no heartbeat comes within 90 seconds of the setup, as it already did 90 seconds after its last one.
- **Simplified Chinese.** 中文(简体), translated by @natsu-tsuki in [#65](https://github.com/v1k70rk4/HASS.Agent.NET10-Integration/pull/65), thank you! A Home Assistant set to Chinese shows the integration's setup, options and notices in it.
- **The notice for a PC on the old client names the Marketplace** (HACS in Home Assistant before 2026.11) as the way to the legacy release, in English, Hungarian and Chinese. The README says the same, and the custom-repository step is gone from it: the integration is in the Marketplace, which refuses a repository it already has.

## 10.10.2

Going with the Windows client [10.10.2](https://github.com/v1k70rk4/HASS.Agent.NET10/releases/tag/v10.10.2): a Drive space sensor. Works with every supported Windows client; the client 10.10.2 sends the new sensor. Update in HACS and restart Home Assistant afterwards.

- **Drive space** sensor for the Windows client 10.10.2: how full the system drive is, in percent, with every drive with a letter in the attributes, keyed by it (`D.free_gb`, `D.used_percent`, `D.total_gb`, ..., and `system`, the system drive's letter). An older client does not send it, so nothing changes there. Requested on the client as [#143](https://github.com/v1k70rk4/HASS.Agent.NET10/issues/143).

**The beta before it**, with its notes as they were:

<details markdown="1">
<summary><b>10.10.2-beta.4</b>: Drive space sensor</summary>

Going with the Windows client [10.10.2-beta.4](https://github.com/v1k70rk4/HASS.Agent.NET10/releases/tag/v10.10.2-beta.4): a Drive space sensor. Works with every supported Windows client. Update in HACS and restart Home Assistant afterwards.

- **Drive space** sensor for the Windows client 10.10.2: how full the system drive is, in percent, with every drive with a letter in the attributes, keyed by it (`D.free_gb`, `D.used_percent`, `D.total_gb`, ..., and `system`, the system drive's letter). An older client does not send it, so nothing changes there. Requested on the client as [#143](https://github.com/v1k70rk4/HASS.Agent.NET10/issues/143).

</details>

## 10.10.1

Hotfix: a PC's sensors stayed unavailable after their list changed. Works with every supported Windows client. Update in HACS and restart Home Assistant afterwards.

- **Fixed: all of a PC's sensors could go unavailable when a sensor was added or removed in the client, and stay so.** Rebuilding the sensors (and the buttons) waited for every task Home Assistant was running, so a long-running task of another integration kept them unloaded until it ended, and a reload did not help. It no longer waits for anything but its own sensors. Reported in [#123](https://github.com/v1k70rk4/HASS.Agent.NET10/issues/123).

## 10.10.0

Going with the Windows client [10.10.0](https://github.com/v1k70rk4/HASS.Agent.NET10/releases/tag/v10.10.0): the media player can turn the PC on and off, announcements are heard as announcements, a Drive health sensor, device classes on the custom sensors, the two sensor keys the client renamed moved over without a trace, and one fix. Works with every supported Windows client; the client 10.10.0 makes use of the new parts. Update in HACS and restart Home Assistant afterwards.

- **The media player can turn the PC on and off**, off by default, in the integration's options. A PC that is off shows as *off* instead of unavailable; turn on fires a new device trigger and runs a script of your choice, so Wake on LAN or a smart plug can wake the PC; turn off fires a trigger too and runs a script or the PC's sleep, hibernate or shutdown command. It is not switched on by itself because it changes the player's state, which automations may count on. See [Turning the PC on and off with the media player](https://github.com/v1k70rk4/HASS.Agent.NET10-Integration#turning-the-pc-on-and-off-with-the-media-player). Requested in [#41](https://github.com/v1k70rk4/HASS.Agent.NET10-Integration/issues/41).
- **Announcements reach the PC as announcements.** A `media_player.play_media` sent with `announce: true` (TTS, a doorbell sound) carries the flag to the Windows client; the client 10.10.0 unmutes the PC and sets its announcement volume for it, then puts everything back. An older client plays the sound at the current volume, as before. The player now also tells Home Assistant that it supports announcements. See [Announcements](https://github.com/v1k70rk4/HASS.Agent.NET10-Integration#announcements).
- **Drive health** sensor for the Windows client 10.10.0: Windows' verdict on the drives (`healthy`, `warning`, `unhealthy`, `unknown`), with the temperatures and the power-on hours in the attributes.
- **Custom sensors carry the device class the client names from their unit** (temperature for °C, data size for GB, duration for h, power for W and so on; client 10.10.0), so a °C sensor shows as °F where that is the custom and the unit can be changed on the entity. **Available memory and System drive free space are data-size sensors now** too, so their unit can be changed on the entity (GiB, GB, MiB) and the history follows.
- **Two sensors moved to new keys with the client 10.10.0: `system_drive_free_gb` is `system_drive`, `memory_available_mb` is `memory_available`.** The entity made under the old key is moved over once, with its entity ID, its history and its statistics, and a payload from an older client is read under the new keys, so nothing changes in Home Assistant. Raised on the client as [#107](https://github.com/v1k70rk4/HASS.Agent.NET10/issues/107).
- **Fixed: the tray app's entities went unavailable after the app moved from the HA API to MQTT.** Switching MQTT on in the app, or the broker coming back after a failover, put the app on MQTT, where it said online; the timer of its last HA API heartbeat then ran out and marked it offline anyway, and nothing put it back until the app reconnected. An online on MQTT now stops that timer, and the timer leaves alone an app the broker says is online. A heartbeat still means the app speaks on the HA API, so an app that dies there still times out.

**The betas before it**, with their notes as they were:

<details markdown="1">
<summary><b>10.9.2-beta.5</b>: the two renamed sensor keys moved over</summary>

- **Two sensors moved to new keys with the client 10.9.3: `system_drive_free_gb` is `system_drive`, `memory_available_mb` is `memory_available`.** The entity made under the old key is moved over once, with its entity ID, its history and its statistics, and a payload from an older client is read under the new keys, so nothing changes in Home Assistant. Raised on the client as [#107](https://github.com/v1k70rk4/HASS.Agent.NET10/issues/107).

</details>

<details markdown="1">
<summary><b>10.9.2-beta.4</b>: entities unavailable after the move from the HA API to MQTT</summary>

- **Fixed: the tray app's entities went unavailable after the app moved from the HA API to MQTT.** Switching MQTT on in the app, or the broker coming back after a failover, put the app on MQTT, where it said online; the timer of its last HA API heartbeat then ran out and marked it offline anyway, and nothing put it back until the app reconnected. An online on MQTT now stops that timer, and the timer leaves alone an app the broker says is online. A heartbeat still means the app speaks on the HA API, so an app that dies there still times out.

</details>

<details markdown="1">
<summary><b>10.9.2-beta.3</b>: Drive health, device classes on the custom sensors</summary>

- **Custom sensors carry the device class the client names from their unit** (temperature for °C, data size for GB, duration for h, power for W and so on; client 10.9.3-beta.5+), so a °C sensor shows as °F where that is the custom and the unit can be changed on the entity.
- **Available memory and System drive free space are data-size sensors now**, so their unit can be changed on the entity (GiB, GB, MiB) and the history follows.
- **Drive health** sensor for the Windows client 10.9.3-beta.5+: Windows' verdict on the drives (`healthy`, `warning`, `unhealthy`, `unknown`), with the temperatures and the power-on hours in the attributes.

</details>

<details markdown="1">
<summary><b>10.9.2-beta.2</b>: announcements</summary>

- **Announcements reach the PC as announcements.** A `media_player.play_media` sent with `announce: true` (TTS, a doorbell sound) carries the flag to the Windows client; the client 10.9.3+ unmutes the PC and sets its announcement volume for it, then puts everything back. An older client plays the sound at the current volume, as before. The player now also tells Home Assistant that it supports announcements.

</details>

<details markdown="1">
<summary><b>10.9.2-beta.1</b>: the media player turns the PC on and off</summary>

- **The media player can turn the PC on and off**, off by default, in the integration's options. A PC that is off shows as *off* instead of unavailable; turn on fires a new device trigger and runs a script of your choice, so Wake on LAN or a smart plug can wake the PC; turn off fires a trigger too and runs a script or the PC's sleep, hibernate or shutdown command. It is not switched on by itself because it changes the player's state, which automations may count on. See [Turning the PC on and off with the media player](https://github.com/v1k70rk4/HASS.Agent.NET10-Integration#turning-the-pc-on-and-off-with-the-media-player). Requested in [#41](https://github.com/v1k70rk4/HASS.Agent.NET10-Integration/issues/41).

</details>

## 10.9.1

The security release, going with the Windows client [10.9.1](https://github.com/v1k70rk4/HASS.Agent.NET10/releases/tag/v10.9.1): 10.9.0 brought new entities and services, 10.9.1 is about what a PC, or anything else on the broker, may do in Home Assistant. It comes from a security review of the integration. The hardening helps with every supported client; a PC on the HA API without an administrator's token needs the client 10.9.1. Update in HACS and restart Home Assistant afterwards.

**A PC on the HA API without an administrator's token**

- **A PC on the HA API can use a Home Assistant user who is not an administrator.** Two WebSocket commands of the integration, `hass_agent/fire` and `hass_agent/subscribe`, take the place of Home Assistant's `fire_event` and `subscribe_events`, which need an administrator's token. Through them a PC can only send its own kind of messages for its own serial number, and only gets its own commands. A PC with such a user is approved once by an administrator: a new one under *Discovered*, one already set up through a confirmation of its own; ignoring that confirmation keeps the PC as it was. A third command, `hass_agent/provision` (administrators only), lets a PC that connects with an administrator's token ask for a user of its own: the integration makes a Home Assistant user named after the PC, not an administrator and without a password, gives it a token and approves it for the PC; asked again, it keeps the user and replaces the token. The client 10.9.1 offers this by itself; older clients keep using an administrator's token as before. Setting up the user: [A Home Assistant user for the PC](https://github.com/v1k70rk4/HASS.Agent.NET10/blob/main/docs/connection.md#a-home-assistant-user-for-the-pc).

**What a PC, or anything on the broker, can no longer do**

- **A PC set up over the HA API or the local HTTP API is switched to MQTT only when you confirm it.** When such a PC announced itself over MQTT, the integration moved it to MQTT on its own, with whatever name the message gave. Anything that can publish to the broker could send that message and receive the PC's notifications from then on. The PC now shows up under *Discovered*, and the switch happens when you confirm it there.
- **A discovery message must come on its own PC's topic.** One whose serial number differs from the topic it came on (`hass.agent/devices/<serial>`) is ignored, so a broker that limits each PC to its own topics also keeps it from speaking for another PC. Serial numbers that could not work in MQTT topics and entity ids (`+`, `#`, `/`, `_`) are refused too.
- **Notification actions and hotkey presses name the PC they came in for.** The `device_name` in their events, which device triggers matched on, came from the message itself, so one PC could fire another PC's automations. It is now always the name of the device the message came in for, the events also carry its `serial_number`, and the *notification action* device trigger matches on that serial number. A PC that announces itself with the name of another PC keeps its own name.
- **Only picture paths are signed for a notification.** A path given as `image` was signed whatever it was, `/api/states` included, and the signed link went to the PC and over MQTT to the broker. Now only `/local/`, `/media/` and the camera and image proxies are; anything else is left out of the notification, with a warning in the log.
- **Actions refuse a device name that two PCs have.** `execute_command` and `set_app_volume` took the first PC with that name. They now say that the name is not unique, rather than shutting down the wrong PC.
- **The local HTTP API checks that it talks to the same PC.** Before each notification, and when the entry is set up, the integration asks the address who it is. If another device answers (a new IP from DHCP), it gets neither the notification nor the API key.
- The release notes link of the update entity has to lead to github.com.

**Also in this release**

- The setup dialog says why it stopped when a message is not from a HASS.Agent .NET10 client, instead of showing a bare key.
- The GitHub workflows are pinned to commits and checked by OpenSSF Scorecard, and there is a [contributing guide](https://github.com/v1k70rk4/HASS.Agent.NET10-Integration/blob/main/CONTRIBUTING.md).

## 10.9.0

A bigger release, going with the Windows client [10.9.0](https://github.com/v1k70rk4/HASS.Agent.NET10/releases/tag/v10.9.0): the PC's display as a light, audio device selects, hotkeys as events, per-app volume, notifications with pictures and text fields and with fields of their own in the editor, and the fixes of three betas. The new entities, services and notification fields need the client 10.9.0; the fixes help with every client.

**New entities and services** (client 10.9.0+)

- **The PC's display as a light.** With the Windows client **10.9.0** or newer and its *Display brightness* sensor turned on (tray app), the device gets a *Display* light: the brightness slider sets the screen brightness, off switches the monitor off, on wakes it. The client adjusts the built-in panel of a laptop and external monitors that speak DDC/CI; with no adjustable display (many TVs) the light is a plain on/off one. Works over MQTT and the HA API. The light disappears again when the sensor is turned off.
- **Audio device selects.** Two select entities choose the PC's default playback and recording device, from the list of devices Windows has active. The output one appears for every client **10.9.0** or newer whose *Audio output device* sensor is on (it is by default); the input one when the new *Audio input device* sensor is turned on.
- **Hotkeys as events.** A client 10.9.0+ with hotkeys set up gets a *Hotkeys* event entity whose event types are the hotkey names, for automations that start from the keyboard. The press also fires `hass_agent_hotkey_pressed` on the event bus.
- **`hass_agent.set_app_volume` service.** Sets the volume or mute of one app in the Windows volume mixer (client 10.9.0+ with its *Audio sessions* sensor on; the sensor lists the apps with their volumes as attributes).
- **Hibernate and Log off buttons**, for clients 10.9.0+ that have the command enabled (both are off by default in the client).

**Notifications**

- **Pictures in notifications, straight from Home Assistant.** `image` in a notification's `data` can now be a path on this Home Assistant (`/local/doorbell.jpg`, `/api/camera_proxy/camera.front_door`) or simply a camera or image entity (`camera.front_door`). The integration signs the address for five minutes, so the PC can fetch the picture without a login of its own; it sends both the internal and the external address of this Home Assistant, and the PC uses the one it can reach. A full web address is passed on as it is. Showing the picture needs the Windows client **10.9.0** or newer.
- **Text typed into a notification comes back.** The client 10.9.0 can show text fields (`inputs`) on a notification; what was typed arrives with the pressed button, as `input` in the data of the *Notification actions* event and of the `hass_agent_notifications` bus event.
- **The notification action has fields of its own.** `image`, `actions`, `inputs`, `style` and `duration` of `hass_agent.send_notification` no longer have to be written as YAML inside its `data` object: each is a field with its own input in the Home Assistant editor (a list editor for buttons and text fields, a drop-down for the style), named and described in English and Hungarian. The old form keeps working.
- The integration now names `http` as a dependency, which the signed picture addresses need.

**Fixes**

- **Fixed: a PC that only uses the HA API showed old data after a Home Assistant restart.** Its device was set up from what the integration stored on the day the PC was added (the version and the capabilities of that day), and the client's fresh data, sent the moment it reconnected, arrived before the integration listened. The device page showed an old firmware version, the update entity was unavailable, and capabilities gained since could be missing until the client announced itself again. The integration now keeps the latest device data, and asks the client to announce itself once Home Assistant has started (the client answers from 10.9.0 on; the stored data alone already helps with older ones).
- **Fixed: "has already been setup" errors at a Home Assistant start.** Capability messages of one PC arriving in a burst (the retained one and the client's fresh one) were handled side by side and could set a platform up twice or unload it mid-setup; Home Assistant refused the second with an error in the log, once per platform. They are applied one at a time now, the latest winning.
- **Fixed: a custom sensor with a unit and a value that is not a number no longer floods the log.** Home Assistant takes a sensor with a unit for a number and raised an error on every update when the value was a text such as `off`. Such a sensor now shows as unknown, and the log says once which sensor it is and what to change in the Windows client.

**And**

- **The README shows what it all looks like**, in Home Assistant and on the PC, says plainly that the first PC on the HA API is added by hand, and keeps only the latest release here; every release is in [CHANGELOG.md](https://github.com/v1k70rk4/HASS.Agent.NET10-Integration/blob/main/CHANGELOG.md).

## 10.7.3

- **A *Check for updates* button next to the update entity.** It makes the Windows client ask GitHub right away instead of waiting for its six-hourly check, so a fresh release shows up in Home Assistant at once. Needs HASS.Agent .NET10 **10.7.3** or newer (an older client ignores the command). Thanks to [@Taomyn](https://github.com/Taomyn) for the idea.
- **One update entity, on both transports.** Over MQTT the update entity came from Home Assistant's own MQTT discovery and over the HA API from this integration, so a PC that switched transports ended up with two, one of them always unavailable. The integration now builds the entity on MQTT as well and tells the client so (a retained message on `hass.agent/integration/{id}`); a client 10.7.3 or newer removes its discovered one in return. With an older client the discovered entity stays and the integration leaves it alone. The entity now follows the whole device rather than the tray app, so it stays available while only the service runs, and *Install* works with nobody logged in (client 10.7.3+).
- The media player image is served with the right content type (the client sends JPEG covers since 10.7.2).
- The issue templates link to the renamed client repository.

## 10.7.0

- **Five new sensors from the Windows client** (HASS.Agent .NET10 **10.7.0** or newer). They are switched off in the client until you enable them on its *Sensors* page, and only then appear in Home Assistant:
  - **GPU usage** — GPU load in percent, as Task Manager shows it, on Intel, AMD and NVIDIA alike. Attributes: load per engine (`3d`, `videodecode`, …), NPU load, dedicated / shared memory in use, the installed adapters.
  - **Sleep blocked** — `on` while something keeps the PC or its display awake; the attributes name what (`primary_blocker`, `blockers`).
  - **Last wake reason** — what woke the PC last (`Input Keyboard`, `Power Button`, `Lid`, a device, a wake timer…), with the time, how long it was away and whether it really slept.
  - **Camera in use** / **Microphone in use** — `on` while an app uses the camera or the microphone, with the apps in the `apps` attribute.
- **No more deprecation warnings at startup.** Home Assistant logged four of them at every start (`device_registry.async_get_device` … *will stop working in Home Assistant 2027.8.0*). The device lookup now uses the replacement on Home Assistant 2026.8 and newer, and keeps working on 2026.6 / 2026.7.
- **Nothing changes for existing devices.** Entities are only created for the sensors a client advertises, so no new entity appears until you enable a sensor in the client, and older clients keep working exactly as before.

## 10.6.8

- **The old HASS.Agent client is no longer added as a broken device.** The original pre-.NET10 client sends a discovery message of the same shape, so it used to pass validation and turn up as a device that could never work properly — a notify entity that would not come back, for example. Discovery now checks the client's version: the old client is not added, and a notice under **Settings → Repairs** explains that the Windows client needs updating to HASS.Agent .NET10. A HASS.Agent .NET10 older than **10.2.0** is still added, with a notice to update it. Either notice disappears on its own once the client is updated.
- The legacy line of this integration (v3.x) is **no longer maintained**.

Works with every supported HASS.Agent .NET10 client; no client update is needed for this release.

## 10.6.7

- **A PC can now be added over the HA API (WebSocket) transport without MQTT.** Automatic discovery only ever worked once the integration was already set up, which left the *first* device unable to arrive on its own — and MQTT was no help to the people most likely to be affected, since HA API is the transport you choose when Home Assistant is not on your local network. **Settings → Devices & services → Add integration → HASS.Agent → HA API** now waits for the PC to announce itself and adds it.
- **The update entity works on the HA API transport.** It came from Home Assistant's own MQTT discovery, so without a broker there was no update entity and no Install button. The integration now builds it from the agent's own events. Requires HASS.Agent .NET10 **10.6.7** or newer.

## 10.6.6

- **The tray app and the Windows service are now treated as two independent providers.** Previously only the tray app published the device's availability, so closing it (or logging out) turned *everything* unavailable — including sensors the service was still happily reporting. The device now stays reachable while either side is running, and each entity follows whichever side actually feeds it: tray-only entities (media player, active window, notifications) go **unavailable** instead of disappearing, and return as soon as it is back.
- **A provider that stops no longer has its entities deleted.** Entity creation is now independent of whether the side that offers it happens to be running, so its entities stay in place and simply grey out. Turning a capability off in the Windows client still removes those entities, as before. Requires HASS.Agent .NET10 **10.6.6** or newer.

## 10.6.5

- Added a **service channel for the HA API (WebSocket) transport**. Over MQTT the tray app and the Windows service each announce what they can handle on their own topic, and this integration merges the two — the WebSocket had no equivalent, so the service had to announce itself as the app. It now has its own event, and button presses name the side they are meant for, so a command runs exactly once and on the right side even when the tray app is not running. Requires HASS.Agent .NET10 **10.6.5** or newer; older clients keep working as before.

## 10.6.0

- Added **custom command buttons**: programs and PowerShell scripts you define in the Windows client (10.6.0+) now appear as button entities. The client advertises only each command's id and name; pressing the button asks the client to run the command you defined — Home Assistant never sends the underlying program or script. Buttons route to the tray app or the Windows service depending on where the command is enabled, and are removed automatically when the client stops advertising them.

## 10.5.0

- Fixed a spurious "received invalid discovery payload" warning: the device availability sub-topic (`hass.agent/devices/<serial>/availability`) matches the same MQTT discovery wildcard and is no longer treated as a discovery message

## 10.4.0

- Added device availability: entities now turn **unavailable** when the device disconnects — via the MQTT availability topic / Last Will, and via a heartbeat timeout on the HA API WebSocket transport
- Added `enum` device class with possible-value options for the monitor power state, power status, and session state sensors, so Home Assistant knows their selectable states
- Fully backwards compatible — these activate with HASS.Agent .NET10 v10.4.0 or newer; older clients keep working unchanged

## 10.3.0

- Added persistent notification support: the device can create Home Assistant persistent notifications (update progress, update completed, errors) over MQTT and the HA API WebSocket transport
- Fully backwards compatible — the notification feature activates with HASS.Agent .NET10 v10.3.0 or newer, older clients work unchanged

## 10.2.0

- Added standalone HA API auto-discovery so devices can be added without an MQTT broker
- Added `async_step_ha_api` config flow and user menu with HA API info and Local API options
- Fixed `event.py` missing WebSocket dispatcher listener for notification actions
- Updated all entity platforms to skip MQTT operations for HA API-only entries

## 10.1.0

- Added HA API WebSocket transport handling for device, sensor, media, thumbnail, and notification action events
- Added serial-number based MQTT topic and WebSocket command routing so Home Assistant device renames do not break commands
- Updated button, media player, notification, and service command fallbacks to route commands with `serial_number`
- Documented the HA API WebSocket mode and its event payloads
- Bumped the integration version to 10.1.0

## 10.0.0

HASS.Agent .NET10 support:

- Added command button entities
- Added system sensor entities (built-in + custom)
- Added dynamic standard/custom sensor discovery
- Added sensor attributes for richer Windows state
- Added service-aware command routing
- Added `hass_agent.execute_command` service
- Added shutdown/restart parameters: `comment`, `force`, `time`, `restart_cancel`
- Added inactive entity removal when features are disabled in the Windows client
- Added API key authentication for Local HTTP API mode

## 3.x (pre-.NET10)

- Replaced the custom unauthenticated thumbnail endpoint with Home Assistant's built-in media player image proxy
- Added a notification action event entity
- Improved config entry setup retry behavior
- Improved platform unload handling
- Hardened MQTT and config flow payload parsing
- Updated MQTT publish calls with explicit `qos` and `retain`
- Updated media source typing for Home Assistant 2026.6
- Added Ruff linting workflow
- Enabled hassfest and HACS validation on push and pull request
- Added Hungarian translations
