# Test checklist on the real installation

🇮🇹 [Leggi in italiano](it/testing-checklist.md)

Run it once after installing, with someone at the intercom. Tick every line
for **each** family.

## Preparation

- [ ] `python -m family_router --config config.yaml --check` (or the add-on
      log at start) shows `OK notifications WebSocket` and `OK system log`
      for every family.
- [ ] `access.tls_fingerprint` is set (no "NOT verified" warning in the log).
- [ ] The MQTT broker refuses a client without password.

## Learn mode

- [ ] Each directory entry, when pressed, logs its own name
      (`entry='Famiglia Rossi'`) and `MATCH` only in its family's router.
- [ ] The log line appears within a few seconds of the press (usually up
      to 3 s, sometimes about 10 s). The log says after how many seconds the
      entry was found: please include it in your report.
- [ ] An entry that rings **only Intercom Viewers** (no phone) still rings
      its family, with `[no notification: found in the system log by …]`
      in the log line. The line says what found the call (`thumbnail`,
      `access.logs.add` or `poll`) and how long after the press: include it
      in your report, and report it if it does not ring.
- [ ] A normal call never rings twice (once from the notification, once
      from the system log).

If the log says the entry was not found in the system log, check the
`view:system_log` permission of the token and report it in an issue.

## Calls

| # | Action at the intercom | Expected |
| --- | --- | --- |
| 1 | Call family A | Only A: Apple Home rings with live video, HA *Doorbell* fires, *Call active* on. B and C: nothing. UniFi app/viewers: only A's receivers. |
| 2 | Repeat for B and C | Same, each family alone |
| 3 | Answer and unlock from the UniFi app | HA *Call result* = `unlocked`, *Call active* off |
| 4 | Let it ring without answering | *Call result* = `timeout` (or `expired` after `call_timeout_seconds`) |
| 5 | Visitor cancels | *Call result* = `canceled` |
| 6 | Call A with A's Viewer and a phone on the same entry, ringing together | The Viewer, the UniFi app, HA and Apple Home ring at about the same time; the router log shows a normal call (not *without a notification*) |

## Apple Home

- [ ] Only your family's calls ring the HomeKit Bridge camera
      ([homekit-bridge.md](homekit-bridge.md)); the muted HBUP tile never
      rings.
- [ ] Talk: the visitor hears you (you will hear your own echo).
- [ ] Each lock tile asks for Face ID / Touch ID and opens its own door; it
      shows *unlocked*, then *locked* after `relock_seconds`.

## Home Assistant

- [ ] Each *Unlock* button opens its own door (and only that one); the
      Access log shows the family name.
- [ ] A wrong `door_id` shows the lock as *jammed* and the router log
      explains the error.
- [ ] Phone notification with *Apri* works from outside home (Companion app).
- [ ] *Routing problem* stays *off* after the test calls.

## Resilience

- [ ] Turn off family A's computer: B and C still work.
- [ ] Reboot the console: every router reconnects by itself (log
      `Connected to UniFi Access notifications`) within about a minute.
- [ ] Restart a family broker: the router reconnects and HA entities come
      back available.
