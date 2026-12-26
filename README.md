# ELV / eQ-3 MAX! Cube for Home Assistant

[![hacs_badge](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://hacs.xyz)
![version](https://img.shields.io/badge/version-3.0.0-blue)

Custom integration for the **eQ-3 / ELV MAX!** heating system, driven through the
**MAX! Cube LAN Gateway**. Fully local, fully asynchronous, no cloud.

It exposes every radiator thermostat, wall thermostat and window contact paired
with the Cube, lets you change their configuration from Home Assistant and
includes a Lovelace card to edit the weekly schedule graphically.

---

## Features

| Platform | Entities |
|---|---|
| `climate` | One per radiator / wall thermostat and one **whole-house** entity (the Cube) |
| `sensor` | Valve opening (%), room id, RF address; Cube duty cycle (%), free memory slots, pending radio commands, IP address, firmware |
| `binary_sensor` | Window open/closed, low battery, radio link error; Cube *Connection* |
| `number` | Comfort / eco / min / max temperature, temperature offset, window-open temperature and duration, boost valve %, max valve %, valve offset |
| `select` | Boost duration, decalcification day and hour |
| `switch` | Wall thermostat display: measured or target temperature |
| `button` | Cube: *Reconnect*, *Find Cube on network* |

* **HVAC modes**: `off` (valve closed, 4.5 °C), `heat` (manual), `auto` (weekly programme).
* **Presets**: `comfort`, `eco`, `boost`, `on` (valve fully open, 30.5 °C), `window_open`, `none` (back to auto).
* **Presets** also include `vacation` (read-only, shown while a vacation is active, with the `vacation_until` attribute).
* **Actions**: `max.get_program`, `max.set_program`, `max.set_vacation`, `max.cube_send_command`.
* **Automatic discovery** of the Cube on the LAN (UDP broadcast). If the Cube gets a new IP from DHCP, the integration finds it again by serial number.
* **Radio queue**: when the 1 % duty cycle is exhausted, commands wait in a queue (up to 10 minutes) instead of failing.
* **Diagnostics** download from the device page.
* **House management** (no eQ-3 software needed): add (pair), move, rename and remove devices; create, rename and delete rooms; automatic backup and restore of the Cube metadata.
* **Lovelace cards**: `custom:max-schedule-card` and `custom:max-vacation-card` (registered automatically).
* Rooms of the Cube are suggested as Home Assistant **areas**.

### What's new in 2.0

* Brand-new **asyncio** client for the Cube (`custom_components/max/maxcube`):
  no threads, no blocking sockets, no `time.sleep` on the event loop.
* **Instant feedback**: after a command the integration no longer waits a fixed
  2 seconds. It polls the Cube every 0.5 s and stops **as soon as the device
  reports the new value** (typically 1–3 s, timeout 15 s).
* **Push updates**: every status line the Cube sends is parsed straight away and
  the entities are refreshed without waiting for the next 30 s poll.
* Automatic reconnection when the Cube drops the TCP connection.
* Errors (Cube unreachable, duty cycle exhausted, invalid values) are shown
  in the UI instead of failing silently in the log.
* Many bug fixes, see [CHANGELOG](#changelog).

---

## Requirements

* Home Assistant **2024.11** or newer.
* A MAX! Cube reachable on your LAN (default TCP port **62910**), already
  set up with the official eQ-3 software (rooms and devices paired).
* ⚠️ The Cube accepts **one LAN client at a time**. Close the eQ-3 desktop app,
  any FHEM/openHAB bridge and the built-in `maxcube` integration of Home Assistant
  before you use this one.

## Installation

### HACS (recommended)
1. HACS → ⋮ → *Custom repositories* → add `https://github.com/MassiPI/ha-max`, category **Integration**.
2. Search for **ELV MAX! Cube** and install it.
3. Restart Home Assistant.

### Manual
1. Copy `custom_components/max` to `<config>/custom_components/max`.
2. Restart Home Assistant.

## Configuration

*Settings → Devices & services → Add integration → **ELV MAX! Integration***

| Field | Description |
|---|---|
| Host | IP address or hostname of the Cube (giving it a static DHCP lease is a good idea) |
| Port | `62910` unless you changed it |

When you add the integration, Cubes on the network are found automatically; pick yours or choose *Manual*. The connection is tested before the entry is created. If the IP changes later,
use **Reconfigure** on the integration card, or the *Find Cube on network* button.

### Connection options

*Settings → Devices & services → ELV MAX! → **Configure***

| Option | Default | Meaning |
|---|---|---|
| Polling interval | 30 s | Full refresh. Changes are pushed anyway as soon as the Cube reports them |
| Max wait for device confirmation | 15 s | After a command, how long to keep checking that the devices applied it |
| Max wait in radio queue | 10 min | When the duty cycle is full, how long a command may wait before it is dropped (0 = fail immediately) |

### House management

*Settings → Devices & services → ELV MAX! → **Configure*** opens a menu:

| Entry | What it does |
|---|---|
| Connection options | The options above |
| Add a device (pairing) | Choose room and name, press *Submit*, then put the device in pairing mode within 60 s. The integration links it to the other devices of the room, sets its room group, copies the room temperatures and weekly programme, and updates the Cube |
| Move a device | Unlinks it from its room and links it to the new one |
| Rename a device / a room | Names are stored in the Cube (max 32 bytes; room names must be unique) |
| Create a room / Delete an empty room | Up to 20 rooms |
| Remove a device | Unlinks it and deletes it from the Cube. *Force* skips the radio part (device broken or gone) |
| Make a backup | Stores a copy of the current Cube metadata (names, rooms, membership) |
| Restore a metadata backup | Writes back names, rooms and membership as they were before an operation |

How it works: like the original eQ-3 software, every operation first **wakes up
the devices of the room**, then sends the radio messages that create or remove the
direct links between the devices and the room group, and finally writes the
**metadata block** of the Cube as a whole. A backup of the metadata is stored in
Home Assistant before every change, or on demand with *Make a backup* or `max.backup_metadata`.
The last 20 are kept in `config/.storage/max.<entry id>.metadata_backups`, which is also
included in the Home Assistant backups.

While waiting (pairing, radio messages) the dialog shows Home Assistant's standard
progress spinner. If a radio message fails half way (duty cycle, device out of range),
the operation stops and the error lists what was done and what was not: retry, or
restore the backup.

⚠️ These operations change the configuration of your heating system. Keep the
devices close to the Cube while pairing, and avoid doing many operations in a row
(each one uses radio airtime: watch the *Duty cycle* sensor).

### The Cube device

Besides the whole-house climate entity, the Cube device groups everything about
the **connection**: *Connection* status, *IP address*, *Firmware*, *Duty cycle*,
*Free memory slots*, *Pending radio commands*, and the *Reconnect* /
*Find Cube on network* buttons (they stay usable while the Cube is offline).
Device settings (temperatures, valve, display...) stay on each device.

---

## Usage

### Thermostats

```yaml
action: climate.set_temperature
target:
  entity_id: climate.living_room
data:
  temperature: 21.5          # switches to manual (heat) at 21.5 °C
```

```yaml
action: climate.set_preset_mode
target:
  entity_id: climate.living_room
data:
  preset_mode: boost
```

The **Cube** climate entity (`climate.cube`) sends the same command to every
room at once: handy for "everything to eco" or "everything to auto" automations.

### Rooms

In MAX! a room is a group of devices that talk to each other directly: a command
sent to **any** thermostat of a room (e.g. the wall thermostat) is applied by the
whole room. So there is no separate "room" entity: use the wall thermostat (or one
of the radiator thermostats) of the room in automations and dashboards. A wall
thermostat shows *heating* when any radiator valve of its room is open.

### Vacation

The standard thermostat card cannot set an end date, so there are two ways:

**1. The vacation card** (recommended)

```yaml
type: custom:max-vacation-card
default_temp: 16            # optional
default_days: 7             # optional: proposed end = today + 7 days at 18:00
```

No entity to configure. The drop-down shows *Whole house* (the Cube) and **one entry
per room** (the wall thermostat, or the first radiator thermostat if the room has
none): a vacation set on it applies to the whole room. With `one_per_room: false`
the drop-down lists every thermostat, grouped by room. The card shows whether a
vacation is active there and until when, and lets you start, change or cancel it
(cancel = back to the weekly programme).

**2. The action** (automations, scripts, voice assistants)

```yaml
action: max.set_vacation
data:
  entity_id: climate.cube           # a thermostat (= its whole room) or climate.cube (whole house)
  temperature: 16
  until: "2027-01-06 18:00:00"      # local time, 30-minute resolution
```

The devices keep the temperature until the end date, then go back to the weekly
programme on their own (no need for Home Assistant to be running). While active,
the preset is `vacation` and the attribute `vacation_until` shows the end.
To stop it early, set any other preset or HVAC mode (e.g. `auto`).

Example: start the vacation when the alarm is armed "away" for a trip:

```yaml
triggers:
  - trigger: state
    entity_id: alarm_control_panel.home
    to: armed_vacation
actions:
  - action: max.set_vacation
    data:
      entity_id: climate.cube
      temperature: 15
      until: "{{ (now() + timedelta(days=7)).strftime('%Y-%m-%d 18:00:00') }}"
```

### Weekly programme

Read:

```yaml
action: max.get_program
data:
  entity_id: climate.living_room
response_variable: prog
```

Write (each day: 1–7 slots, each slot is *"keep `temp` until `until`"*, the last
one must end at `24:00`; times in 5-minute steps, temperatures 5–30 °C in 0.5 steps):

```yaml
action: max.set_program
data:
  entity_id: climate.living_room
  program:
    mon: [{until: "06:00", temp: 17}, {until: "08:00", temp: 21}, {until: "17:00", temp: 17}, {until: "22:00", temp: 21}, {until: "24:00", temp: 17}]
    tue: [...]
    wed: [...]
    thu: [...]
    fri: [...]
    sat: [...]
    sun: [...]
```

With `whole_room: true` each day is written to every thermostat of the room with a single radio message.

Only days that actually changed are sent over the air. The action returns
once the Cube confirms the new programme.

### Schedule card

```yaml
type: custom:max-schedule-card
```

No entity to configure: the card finds the MAX! thermostats by itself and shows
a drop-down. By default there is **one entry per room** (the wall thermostat, or
the first radiator thermostat if the room has none) and the programme you save is
written to every thermostat of that room. The last room you picked is remembered
in the browser. The card warns if the thermostats of a room have different programmes.

Only option:

```yaml
one_per_room: false   # list every thermostat (grouped by room) and save to one
                      # device, with an optional "Save to the whole room" tick
```

### Raw command (advanced)

```yaml
action: max.cube_send_command
data:
  command: l          # one letter of the Cube LAN protocol
  argument: ""
response_variable: reply
```

Use this for debugging only. Commands like `a:` (pair) or `t:` (delete) can
change your installation.

---

## Good to know

* **Duty cycle**: by law the 868 MHz band allows ~1 % airtime per hour. The Cube
  shows it as the *Duty Cycle* sensor. When it reaches 100 %, commands are refused
  until it drops. You get a clear error in the UI. Avoid automations that change
  temperatures every few minutes.
* **Latency**: radiator thermostats wake up periodically, so a setting can take a
  few seconds to show up. Configuration changes (numbers/selects) are confirmed by
  re-reading the device configuration.
* The wall thermostat *display* setting is not reported back by the Cube: the switch shows the last value written from Home Assistant (unknown until you set it once).
* Wall thermostats don't store the window-open temperature. It is taken from a
  radiator thermostat in the same room.

## Troubleshooting

Enable debug logging:

```yaml
logger:
  logs:
    custom_components.max: debug
```

| Symptom | Likely cause |
|---|---|
| *MAX! Cube unreachable* repair issue | Wrong IP, Cube off, or another client is connected |
| "duty cycle exhausted" error | The command waited 10 minutes in the queue and was dropped. Reduce automations that change temperatures often |
| *Pending radio commands* > 0 for a long time | Same cause: the Cube is waiting for airtime |
| "sent, but not yet confirmed" in the log | The thermostat is out of radio range or asleep. Check the *Link error* sensor |

---

## Project layout

```
custom_components/max/
├── __init__.py          setup / unload, card registration
├── config_flow.py       UI configuration (discovery + connection test)
├── diagnostics.py       diagnostics download
├── coordinator.py       polling + push updates + write helpers
├── entity.py            shared base entity / device info
├── climate.py  sensor.py  binary_sensor.py  number.py  select.py  switch.py  button.py
├── services.py          get_program / set_program / cube_send_command
├── frontend/max-schedule-card.js  max-vacation-card.js
└── maxcube/             stand-alone asyncio client (no HA dependency)
    ├── connection.py    TCP streams, reader task, request/reply matching
    ├── cube.py          state model, parsers, commands with confirmation
    ├── protocol.py      pure encode/decode helpers
    ├── discovery.py     UDP discovery of the Cube
    ├── topology.py      metadata codec + radio plans for rooms and devices
    └── device.py thermostat.py wallthermostat.py windowshutter.py room.py
```

The `maxcube` package can be used outside Home Assistant:

```python
import asyncio
from maxcube import MaxCube

async def main():
    cube = MaxCube("192.168.1.50")
    await cube.connect()
    for dev in cube.climate_devices():
        print(dev)
    await cube.set_temperature_mode(cube.climate_devices()[0], 21.0, 1)  # 1 = manual
    await cube.disconnect()

asyncio.run(main())
```

## Development

```bash
pip install -r requirements_test.txt
pytest
```

The tests run the `maxcube` library against a fake Cube (`tests/fake_cube.py`),
no Home Assistant needed. GitHub Actions also runs `hassfest` and the HACS validation.

## Changelog

### 3.0.0 – 2026-12-18
**Configure dialog**
* *Make a backup* entry in the menu (manual backup of the Cube metadata).
* Connection options shown as number boxes with unit instead of sliders, so the
  current value is always visible.

**Card fixes**
* Schedule card: when the thermostats of a room have different programmes, the
  *Align the room* button writes the programme shown to every thermostat of the
  room, even without changes.
* Vacation card: the drop-down closed by itself, because the card was redrawn at
  every state change of any entity. It now redraws only when the selected entity
  changes, and never while the drop-down or a field is in use.

**Vacation card – simpler configuration**
* No `entity` needed: `type: custom:max-vacation-card` is enough.
* New `one_per_room` option (default `true`): *Whole house* plus one entry per room
  (wall thermostat first).
* Removed options: `entity`, `name`, `selector`, `entities`.

**Schedule card – simpler configuration**
* No `entity` needed any more: `type: custom:max-schedule-card` is enough.
* New `one_per_room` option (default `true`): one entry per room (wall thermostat
  first), programme saved to the whole room.
* Removed options that were not useful: `entity`, `domain`, `get_service`,
  `set_service`, `min_temp`, `max_temp`, `max_slots`, `name`, `editable`,
  `selector`, `entities`. The temperature range (4.5–30.5 °C) and the 7 slots per
  day are fixed by the protocol.
* The last room / thermostat picked is remembered in the browser.

**Cards**
* Schedule card: drop-down with the thermostats grouped by room, room badge, warning
  when the thermostats of the room have different programmes, *Save to the whole room*.
* Vacation card: drop-down *Whole house* + thermostats grouped by room, with the scope
  of the vacation shown.
* `max.get_program` also returns the room of the thermostat and its members.

**Removed**
* The per-room climate entities introduced in 2.1: they duplicated the thermostats,
  because a command to any thermostat of a room already applies to the whole room.
  Their devices are removed automatically at start-up. Use the wall thermostat
  (or a radiator thermostat) of the room instead; `whole_room: true` of
  `max.set_program` remains.

**House management** – replaces the eQ-3 desktop software for the setup of the system.
* New `maxcube.topology` module: metadata block encoder/decoder (rooms, names,
  membership, master device) and planner of the radio messages (direct links
  0x20/0x21, room group 0x22/0x23) for adding a device to a room or removing it.
* Cube client: room wake-up (`z:`), metadata write (`m:`, split in blocks),
  pairing (`n:` / `N:`, cancellable with `x:`), deletion (`t:`), acknowledge handling (`A:`).
* Operations: create / rename / delete rooms, rename devices, pair a device into
  a room (with copy of the room temperatures and weekly programme), move a device,
  remove a device (normal or forced). Multi-step operations stop at the first
  failure and report what was done and what was not.
* "Configure" dialog turned into a menu (connection options + house management),
  with Home Assistant progress steps while the Cube waits.
* Automatic metadata backup before every change (20 kept), restore from the
  dialog, new `max.backup_metadata` action.
* Fix: metadata split in several `M:` lines (large houses) was not supported.
* Tests for the metadata codec and the radio plans.


### 2.2.0 – 2026-12-18
**New**
* `custom:max-vacation-card`: start, show and cancel the vacation (whole house, room or thermostat).
* Cube device as the place for **connection** settings: *Connection* sensor,
  *IP address*, *Firmware*, *Reconnect* and *Find Cube on network* buttons.
* Integration options: polling interval, confirmation timeout, maximum radio queue wait.
* The whole-house climate entity now reflects the real mode of the devices and the
  vacation end when every device agrees.

### 2.1.0 – 2026-12-18
**New**
* One climate entity per **room**: a single radio command for every thermostat in the room,
  confirmation checked on all of them.
* Room-wide weekly programme (room entity or `whole_room: true`): one radio message per day.
* `max.set_vacation` action, `vacation` preset and `vacation_until` attribute.
* Wall thermostat display switch (measured / target temperature).
* Duty-cycle-aware radio queue and *Pending radio commands* sensor; translated
  "duty cycle exhausted" error.
* Cube discovery (UDP) in the config flow; the integration follows the Cube if its IP changes.
* Diagnostics download; pytest suite with a fake Cube; GitHub Actions (hassfest, HACS, tests).
* Translated names and descriptions of all actions (EN / IT).

**Schedule card fixes**
* Slot limit aligned with the backend (7 instead of 13, saving more slots always failed).
* Temperature range 4.5–30.5 °C (off / fully open were not selectable).
* "Reload" asked no confirmation and silently discarded unsaved changes.
* Day and "now" line used the browser clock instead of the Home Assistant time zone;
  the "now" line did not move.
* Window listeners leaked when the card was removed during a drag.
* Card name inserted as raw HTML.
* Crash when the card was registered twice (integration + manual resource).
* Uses the standard `hass.callService(..., returnResponse)`; duplicated read code removed.

### 2.0.0 – 2026-12-18
**Rewrite**
* New `maxcube` client on **asyncio**: persistent connection, background reader,
  serialised requests, automatic reconnection, typed exceptions. No threads,
  no blocking sockets, no `time.sleep`.
* **No fixed 2-second wait** after a command: the Cube is polled every 0.5 s until the
  device reports the value written (timeout 15 s, then a warning).
* **Push updates**: every status line received refreshes the entities immediately.
* Modern Home Assistant patterns: `entry.runtime_data`, shared base entity, entity
  descriptions, `ServiceValidationError` / `HomeAssistantError`, `CONFIG_SCHEMA`,
  `async_update_reload_and_abort`, unique id = Cube serial.

**Bug fixes**
1. Blocking TCP connection opened on the event loop at start-up.
2. A connection closed by the Cube was never detected and reused forever.
3. `climate.set_temperature` with `hvac_mode` sent an invalid mode byte (HA string instead of MAX! mode).
4. Negative temperature offsets (-3.5…-0.5 °C) were rejected.
5. Valve percentages drifted down 1 % on every write (truncation instead of rounding).
6. Writing the configuration of a wall thermostat crashed (missing arguments).
7. Errors (Cube unreachable, duty cycle) were lost in background tasks and never shown.
8. Device model hard-coded per platform (wall thermostats shown as radiator thermostats).
9. `via_device_id` read from the registry when it was still empty on first setup.
10. "Cube unreachable" repair text never shown (`issues` nested inside `config` in translations).
11. Room ids / name lengths > 127 parsed as negative numbers in the `M:` message.
12. The same Cube could be added twice; connection not tested in the config flow.
13. Cube climate entity faked its state locally and sent temperature 0 in auto with inconsistent logic.
14. Climate state computed twice (coordinator and entity constructor).
15. Dead code removed: unused `update()`, thread `Lock`, duplicated lines, `NotImplemented` stub.
16. `HVACMode` imported inside the protocol library (mapping moved to `climate.py`).
17. Manifest: `local_push`, HACS fields (`documentation`, `issue_tracker`, `loggers`, `integration_type`).
18. Missing `CONFIG_SCHEMA` (warning at every start).

### 1.0.0
* First release.

## Credits

Protocol knowledge comes from the community project
[`python-maxcube-api`](https://github.com/hackercowboy/python-maxcube-api),
which the original 1.x library was based on.

## License

MIT
