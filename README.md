# UniFi Access Family Router

🇮🇹 [Leggi in italiano](LEGGIMI.md)

![Animation: with the usual HomeKit setup every call rings every home; with the Family Router a visitor calls Family A and only Family A's Apple Home and Home Assistant ring, then Family A unlocks the door](docs/images/explainer.gif)

*Illustrative animation, not a screen recording.*

**One UniFi G3 Intercom, several families, each with its own Home Assistant
and its own Apple Home: only the family the visitor called gets the ring.**

UniFi Access lets visitors pick a family from the intercom directory, but
smart-home integrations only learn that "someone rang". This project listens
to the **official UniFi Access API**, reads which directory entry was pressed
(from the Access system log) and rings **only that family**:

- 🍎 **Apple Home**: doorbell with snapshot and live video plus one lock
  tile per door through the Home Assistant HomeKit Bridge
  ([ready-to-copy package](examples/packages/intercom_family.yaml)); talking
  through [homebridge-unifi-protect](https://github.com/hjdhjd/homebridge-unifi-protect)
- 🏠 **Home Assistant**, through MQTT discovery (doorbell event, call state,
  one unlock button and one lock per door: *Portone*, *Cancello*, *Garage*…)

Every family runs its **own copy**, with its own API token, its own MQTT
broker, its own Homebridge and its own Home Assistant. Nothing is shared
except the intercom and the UniFi console in the stairwell.

> **Status:** 0.4.4. **Tested on a real G3 Intercom** with the add-on
> ([test by a G3 owner](https://github.com/imhotep/hass-unifi-access/issues/243)):
> routing by **directory entry name** (read from the Access system log)
> rang only the pressed entry's family, a normal call rang exactly once, and
> a call to an entry that rings **only Intercom Viewers** (no notification)
> was found in the system log and rang about 3 s after the press. A stress
> test (120 random calls, 3 families) found that two calls a moment apart
> could swap families: fixed in 0.4.2 (120 out of 120 right). Ubiquiti
> support confirmed that the entry name in the system log is not a
> supported API and may change: since 0.4.4 a **Routing problem** sensor
> tells you if an Access update breaks it. See
> [Known limitations](#known-limitations) and the
> [test checklist](docs/testing-checklist.md).

[![Open your Home Assistant instance and show the add add-on repository dialog with this repository pre-filled.](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Falfo152%2Funifi-access-family-router)

## 🧪 Testers wanted

Do you have a **G3 Intercom** (or Intercom) with **UniFi Access** and at
least two directory entries? Try one of the checks below, press **entry A
twice and entry B once**, and
[send a test report](https://github.com/alfo152/unifi-access-family-router/issues/new?template=test_report.yml)
(English or Italian). Remove tokens and passwords from anything you paste.

What we still want to know:

- does the router ring **only** the family whose entry was pressed (confirmed
  on one G3: more reports welcome)?
- how long after the press does it ring?
- for an entry that rings **only Intercom Viewers** (no phone among its
  receivers): what found the call and after how long? The log line says,
  for example,
  `[no notification: found in the system log by thumbnail 3.0 s after the press]`.
- **Alexa or Google Home user?** It should work through Home Assistant's own
  Alexa / Google Assistant integration, with no change to the router: expose
  the *Doorbell* event and the door *lock* entities, turn on doorbell
  announcements in the Alexa app, and set the unlock PIN. **Not tested
  yet**: tell us if the announcement plays and the door opens.

### Router add-on

Install the add-on (0.4.4 or later), give it a token with **view:device**
and **view:system_log**, and set `family.name` to the name of one directory
entry. With `learn_mode: true` (the default) the log shows every call:

```text
LEARN: ring on … entry='Famiglia Rossi' … -> MATCH
```

Unlock stays off unless you turn it on, so no door is opened.

### Five-minute check without Home Assistant

No Home Assistant, Homebridge or MQTT? [`tools/watch_calls.py`](tools/watch_calls.py)
shows the pressed entry of every call with nothing but Python 3.8+ on a
computer that reaches the console. It only reads.

1. In UniFi Access: *Settings → General → Advanced → API Token*, create a
   token with only **view:device** and **view:system_log** (it cannot open
   doors; delete it after the test).
2. Download and run the script:

   ```sh
   curl -O https://raw.githubusercontent.com/alfo152/unifi-access-family-router/main/tools/watch_calls.py
   python3 watch_calls.py CONSOLE_IP
   ```

   On Windows, use `py` instead of `python3`. Messages are in English, or
   in Italian with `--lang it` (automatic on an Italian computer).

3. Paste the token when asked, press entry A twice and entry B once on the
   intercom, press **Ctrl+C** and share the summary it prints (no token
   inside).
4. Optional, **webhook test**: add **view:webhook** and **edit:webhook** to
   the token and run `python3 watch_calls.py CONSOLE_IP --webhook`. The
   script registers a temporary webhook on the console and removes it at
   the end. Press a normal entry and an entry that rings only Intercom
   Viewers: the summary shows whether webhooks arrive for both. The console
   must reach your computer on port 8765 (allow it in the firewall, or pick
   another port with `--webhook PORT`).

---

## How it works

```text
                 Stairwell (shared)                      Family A (private)
  ┌───────────────────────────────────────┐   ┌──────────────────────────────────────┐
  │ G3 Intercom ── directory: A / B / C   │   │ family-router (token A)              │
  │      │                                │   │   entry == "A" ? ──► MQTT broker A   │
  │ UniFi console (Access + Protect) ─────┼──►│                          │           │
  │   1. WebSocket access.remote_view     │   │   Home Assistant A ◄─────┘           │
  │   2. system log: entry "A" pressed    │   │   (doorbell event, doors)            │
  │                                       │   │    └─► HomeKit Bridge ─► Apple Home A│
  │                                       │   │        (ring, video, lock tiles)     │
  │                                       │   │   Homebridge A ─► Apple Home A (talk)│
  └───────────────────────────────────────┘   └──────────────────────────────────────┘
                                         (same for family B and family C)
```

1. A visitor selects a family in the G3 Intercom directory.
2. The console sends `access.remote_view` on the notifications WebSocket. Its
   `room_id` is a new session id on every call, so it does not say which
   entry was pressed. (A call to an entry that rings only Intercom Viewers
   sends no notification at all: see step 3.)
3. Each family's router reads the Access **system log** (official API,
   `view:system_log`), where the call is recorded with the exact name of the
   pressed entry, and compares it with its own entry name. Calls without a
   notification are found there too, when the door thumbnail changes or at
   the next regular check. Only the matching router reacts:
   - fires the **Doorbell** event entity and turns **Call active** on in that
     family's Home Assistant; the Home Assistant HomeKit Bridge rings that
     family's Apple Home (notification with snapshot, live video);
   - optionally publishes `true` on `unifi/protect/<G3 MAC>/doorbell/set` for
     homebridge-unifi-protect (useful once
     [HBUP#1363](https://github.com/hjdhjd/homebridge-unifi-protect/issues/1363)
     is available, see [Known limitations](#known-limitations)).
4. When the call ends (answered, unlocked, canceled, timeout) Home Assistant
   receives a **Call result** event and **Call active** turns off.
5. **Unlock**: each door has a Home Assistant button and a lock (the lock is
   what Apple Home shows, with Face ID). Both call the official unlock
   endpoint; the Access log shows which family opened the door.

## Features

- Routing by **directory entry name** (by default the family name), read
  from the Access system log; optional intercom `device_ids`; `ring_all`
  for single-family buildings.
- **Learn mode**: the log shows the pressed entry of every call and whether
  it matches.
- **Routing problem** sensor: turns on when the pressed entry can no longer
  be read from the system log (e.g. after an Access update), with an
  optional fallback, `ring_when_unknown`, that rings anyway.
- Home Assistant MQTT discovery: `event` Doorbell (`device_class: doorbell`,
  usable as HomeKit `linked_doorbell_sensor`), `event` Call result,
  `binary_sensor` Call active, diagnostic `binary_sensor` Routing problem,
  diagnostic learn sensor.
- **Several doors per family** (up to 10): one `button` and one `lock` each.
  The lock shows *unlocked* after opening, *locked* again after a few
  seconds, *jammed* if the console refused. Entities of removed doors are
  cleaned up automatically.
- Unlock with per-family actor name, per-door cooldown, retained commands
  ignored and cleared (they would otherwise open the door at every
  reconnect).
- **TLS pinning** of the console certificate (SHA-256 fingerprint).
- Automatic reconnection of the Access WebSocket (with heartbeat) and of MQTT,
  independent of each other. Rings queued during an MQTT outage are dropped
  if older than 15 s: nobody is rung minutes after the visitor left.
- Home Assistant **add-on**, standalone **Docker** image, per-family
  **docker compose stack** (Mosquitto + router + Homebridge).
- **No third-party runtime dependency** (Python 3.11+ standard library).

## Requirements

| Component | Notes |
| --- | --- |
| UniFi console with **UniFi Access** and **UniFi Protect** | e.g. UCG-Max (with storage for Protect) |
| **G3 Intercom** + door hub (e.g. Door Hub Mini) | Directory with one entry per family |
| Per family: a small always-on computer | Runs HA OS (add-on) or Docker (stack) |
| Per family: MQTT broker | Mosquitto add-on or the stack's Mosquitto |
| Per family: Home Assistant HomeKit Bridge | Apple Home ring and lock tiles ([guide](docs/homekit-bridge.md)) |
| Per family: Homebridge + homebridge-unifi-protect ≥ 8.0 | Talking from Apple Home (requires Homebridge 2.0) |
| Network | Each family reaches the console on TCP 12445 (Access API) and the ports used by Protect |

## Quick start

1. **UniFi setup** (directory, one API token and one local user per family,
   network isolation): [docs/unifi-setup.md](docs/unifi-setup.md)
2. **Install the router for each family**
   - Home Assistant OS: add this repository with the **Add repository**
     button above (or in *Settings → Add-ons → Add-on Store → ⋮ →
     Repositories*), install **UniFi Access Family Router**;
   - or Docker: copy [`stack/`](stack/) to the family's computer and follow
     the comments in [`stack/docker-compose.yml`](stack/docker-compose.yml).
3. **Find the TLS fingerprint** of the console and put it in
   `access.tls_fingerprint`:

   ```bash
   python -m family_router --fingerprint 192.168.50.1
   # Docker stack: docker compose run --rm router --fingerprint 192.168.50.1
   ```

4. **Entry name**: set `family.name` to the name of your directory entry
   (or list it in `family.match.directory_names`). With `learn_mode: true`
   press your entry: the log (and the *Last ring entry* sensor) shows
   `entry='…' -> MATCH`. Then set `learn_mode: false`.
5. **Doors** (optional): learn mode also prints one ready line per door,
   e.g. `unlock.doors "Portone=0ed545f8-…"`; set `unlock.enabled: true`
   and list your doors ([details](docs/home-assistant.md#3-doors)).
6. **Apple Home**: [docs/homekit-bridge.md](docs/homekit-bridge.md) (ring
   and locks, ready-to-copy package) and [docs/homekit.md](docs/homekit.md)
   (talking)
7. **Home Assistant** (dashboard, notification with Unlock):
   [docs/home-assistant.md](docs/home-assistant.md)
8. **Run the checklist**: [docs/testing-checklist.md](docs/testing-checklist.md)

**Command line.** From a clone of the repository run `pip install .` once:
then `family-router …` is the same as `python -m family_router …`
(or use `PYTHONPATH=family_router/app python -m family_router …` without
installing). Inside the Docker stack use `docker compose run --rm router …`.

Check a configuration and the token at any time:

```bash
python -m family_router --config config.yaml --check
python -m family_router --config config.yaml --list-doors
# Docker stack:
docker compose run --rm router --config /config/config.yaml --check
```

## Configuration

Full example: [`config.example.yaml`](config.example.yaml). The add-on uses
the same options (match rules directly under `family`).

| Option | Default | Description |
| --- | --- | --- |
| `access.host` | – | IP or name of the UniFi console (no `https://`) |
| `access.port` | `12445` | Access API port |
| `access.token` | – | This family's API token. Env override: `FAMILY_ROUTER_ACCESS_TOKEN` |
| `access.tls_fingerprint` | `""` | SHA-256 of the console certificate (colons allowed). **Recommended** |
| `access.verify_ssl` / `access.ca_file` | `false` / `""` | CA verification instead of pinning |
| `family.name` / `family.id` | – | Name / topic id (`a-z`, `0-9`, `_`; derived from the name if empty). Without other rules, `name` is also the directory entry name |
| `family.match.directory_names` | `[]` | Directory entry names of this family (case and extra spaces ignored) |
| `family.match.device_ids` | `[]` | Only react to these intercom device IDs |
| `family.match.room_ids` / `door_guard_ids` | `[]` | Obsolete rules for old configurations (`room_id` changes on every call) |
| `family.match.ring_all` | `false` | Ring on every call (single-family building) |
| `family.match.ring_when_unknown` | `false` | Ring when a notified call's entry cannot be read (e.g. after an Access update): every family rings instead of none. See [Known limitations](#known-limitations) |
| `mqtt.host` / `mqtt.port` | – / `1883` | The family's broker. Add-on: empty = Home Assistant broker |
| `mqtt.username` / `mqtt.password` | `""` | Broker credentials |
| `mqtt.tls` / `mqtt.tls_insecure` | `false` | MQTT over TLS / skip its verification |
| `mqtt.base_topic` | `access_family_router` | Topic prefix |
| `mqtt.discovery` / `mqtt.discovery_prefix` | `true` / `homeassistant` | Home Assistant discovery |
| `homebridge.enabled` | `false` | Trigger the homebridge-unifi-protect doorbell |
| `homebridge.topic_prefix` | `unifi/protect` | = `mqttTopic` of the plugin |
| `homebridge.camera_mac` | – | MAC of the G3 Intercom in Protect (any format) |
| `unlock.enabled` | `false` | Create one Unlock button and one lock per door |
| `unlock.doors` | `[]` | Doors to open: `{name, door_id}` items, or `"Name=door_id"` strings (add-on). IDs from learn mode or `--list-doors`; up to 10 |
| `unlock.door_id` | – | Older single-door option (use either this or `unlock.doors`) |
| `unlock.actor_name` | `<name> (family router)` | Name shown in the Access logs |
| `unlock.cooldown_seconds` | `3` | Ignore repeated presses (per door) |
| `unlock.relock_seconds` | `5` | Seconds the lock shows *unlocked* before *locked* again (1–60) |
| `learn_mode` | `false` | Log/publish the pressed entry of every call (add-on default: `true`) |
| `call_timeout_seconds` | `60` | Close a call that never received an end event |
| `log_poll_seconds` | `10` | Seconds between system log checks for calls without a notification (Viewer-only entries); `0` = off |
| `log_level` | `info` | `debug`, `info`, `warning`, `error`. `debug` lists every call in the building: don't post it publicly |

## MQTT topics

`<base>` = `access_family_router/<family.id>`

| Topic | Direction | Payload |
| --- | --- | --- |
| `<base>/status` | out, retained | `online` / `offline` (Last Will) |
| `<base>/ring` | out | `{"event_type":"ring","request_id","source","directory_name","room_id","door_name","device_name"}` |
| `<base>/call` | out, retained | `ON` / `OFF` |
| `<base>/call_result` | out | `{"event_type":"answered_elsewhere\|unlocked\|rejected\|canceled\|timeout\|expired\|unknown","reason_code","request_id"}` |
| `<base>/learn` | out, retained | Entry name and IDs of the last call (learn mode only) |
| `<base>/routing` | out, retained | `{"problem":false,"reason":"","missed_in_a_row":0}`; `reason` = `entries_not_found` or `no_system_log_permission` |
| `<base>/unlock/<door>/set` | in | `PRESS` or `UNLOCK` opens; `LOCK` only refreshes the state; retained messages are ignored and cleared |
| `<base>/unlock/<door>/state` | out, retained | `LOCKED` / `UNLOCKED` / `JAMMED` |
| `<base>/unlock/<door>/result` | out | `{"ok":true,"door":"portone","time":…}` or `{"ok":false,"door":…,"error":…}` |
| `<homebridge.topic_prefix>/<MAC>/doorbell/set` | out | `true` |

`<door>` is the door name in lower case without accents (`Cancello
carrabile` → `cancello_carrabile`). With the older `unlock.door_id` the door
topics are `<base>/unlock/set`, `<base>/unlock/state` and
`<base>/unlock/result`.

## Security

- **One API token per family**, with only the permissions it needs:
  `view:device` (notifications), `view:system_log` (pressed entry) and, only
  if unlock is wanted, `view:space` + `edit:space`. Never use an admin
  account.
- Each token can see the notification stream and the **whole system log** of
  Access (calls of every family, door openings, admin activity). Each router
  only acts on its own calls, but give each token only to its family.
- **Pin the console certificate** (`access.tls_fingerprint`).
- The unlock command travels over the family's broker: **disable anonymous
  access** and use one password per client (the stack does this).
- Isolate each family's network from the others; allow only the console
  ports they need ([docs/unifi-setup.md](docs/unifi-setup.md)).

## Known limitations

- **The entry name in the system log is not a supported API.** Ubiquiti
  support confirmed (December 2026) that the directory target of
  `access.remotecall.request` is an internal log detail whose format and
  timing may change, and that `access.remote_view` does not carry the entry.
  Support forwarded a feature request to the Access team: **please upvote it
  on the [UniFi Community](https://community.ui.com/questions/Feature-Request-UniFi-Access-notification-webhook-for-every-intercom-call-with-the-selected-directo/88fe86a9-9441-4f5d-8c42-e7a699e86129)**. If an Access update changes it, calls stop
  ringing in the right home. Since 0.4.4:
  - the **Routing problem** sensor turns on (and the log shows `ROUTING
    PROBLEM`) after 3 calls in a row whose entry could not be read; the
    next entry found turns it off. In a simulation of four kinds of log
    change (3 and 20 families) it turned on at most 30 s after the third
    affected call, went off within 4 s once the log was back to normal, and
    never turned on in 12 runs with slow, lost and unreadable log entries.
    If Access renamed the call event itself, only notified calls could show
    the problem;
  - with `ring_when_unknown: true`, a **notified** call whose entry cannot be
    read rings anyway: every family that enabled it rings, instead of none.
    The first ones ring after the 15 s lookup; once the problem is known
    they ring at once. The first call after a fix still rings everyone,
    then routing is normal again. Calls that only ring Intercom Viewers
    cannot be rung this way (they send no notification);
  - turn off automatic updates of UniFi Access and update by hand after
    checking the release notes and this project's issues.
- **Ring delay**: the router rings once the pressed entry can be read from
  the system log. On a real G3 this took about 3 s for most presses and
  about 10 s for one, so the router keeps looking for about 15 s.
- **Calls that only ring Intercom Viewers** send no WebSocket notification
  (confirmed on a G3). The router finds them in the system log when the
  door thumbnail changes (a few seconds) or at the next regular check
  (`log_poll_seconds`, every 10 s by default). On a real G3 such a call
  rang about 3 s after the press, while the Viewer itself rings at once.
  The log line says what found the call (`thumbnail`, `access.logs.add` or
  `poll`) and how long after the press: if it is often `poll`, lower
  `log_poll_seconds`.
- **Entry names** must be different for each family on the same intercom.
- **Apple Home, automatic rings**: homebridge-unifi-protect ≥ 8.0 rings
  HomeKit for *every* intercom press, and its `Doorbell.Mute` switch also
  silences MQTT-triggered rings (checked in the 8.4.0 source). Per-family
  rings in Apple Home therefore go through the Home Assistant HomeKit Bridge
  today ([docs/homekit-bridge.md](docs/homekit-bridge.md)), with the HBUP
  tile kept muted for talking. An HBUP option to ignore automatic Access
  rings has been requested
  ([homebridge-unifi-protect#1363](https://github.com/hjdhjd/homebridge-unifi-protect/issues/1363)).
- **G3 Intercom camera in Home Assistant**: the HomeKit Bridge path needs the
  G3 Intercom to appear as a camera in the official UniFi Protect
  integration; still to be confirmed on real hardware.
- **Two-way audio in Apple Home** is provided by homebridge-unifi-protect and
  depends on Protect exposing talkback for the G3 Intercom (a G3 owner
  confirmed Protect's native talkback session works). The plugin has no
  echo cancellation: you hear your own voice in the Home app.
- **Talking from a Home Assistant dashboard** is not part of this project.
- Each family's router must reach the console directly (TCP 12445).

## Development

```bash
python -m unittest discover -s tests -t .     # 3.11+, no dependency
python -m pytest                              # same tests with pytest
python -m mypy --strict family_router/app/family_router
```

The tests include: configuration validation, parsing of the official
payloads, routing for three families, MQTT encoding checked against the
MQTT 3.1.1 specification, the MQTT client against a test broker, the
WebSocket client against the Node.js `ws` library over TLS (fragmentation,
large frames, ping/pong, close codes, heartbeat, wrong token, certificate
pinning), the REST client, the service with reconnections, the command line,
the consistency of docs and examples in both languages, and an end-to-end
simulation of a 3-family building. The WebSocket and
end-to-end tests are skipped if `node` and the `ws` module are not available
(`WS_MODULE_PATH`).

## Disclaimer

Not affiliated with or endorsed by Ubiquiti Inc. UniFi, UniFi Access and
UniFi Protect are trademarks of Ubiquiti Inc. HomeKit and Apple Home are
trademarks of Apple Inc. Use at your own risk: this software can open a door.

## License

[MIT](LICENSE)
