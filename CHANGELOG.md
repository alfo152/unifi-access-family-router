# Changelog

## 0.4.4 - 2026-12-03

### English

Ubiquiti support confirmed that the directory entry in the Access system log
(how the router knows which family was called) is an internal detail, not a
supported API: an Access update may change it. This release makes sure you
notice, and optionally never miss a call because of it.

- **Routing problem sensor** (diagnostic, in every family's Home Assistant):
  turns on after 3 calls in a row whose entry could not be read, including
  calls the log records without an entry; the next entry found turns it off.
  The log shows `ROUTING PROBLEM` once. It also shows a token without
  `view:system_log`. MQTT: `<base>/routing` (retained JSON).
- **New option `ring_when_unknown`** (off by default): a notified call whose
  entry cannot be read rings anyway, so every family that enabled it rings
  instead of none. Once the problem is known these calls ring at once
  instead of after the 15 s lookup. If the entry turns up later in the log,
  the same call does not ring twice.
- **Simulation** (real router, virtual time, 3 and 20 families): four kinds
  of log change were all detected, at most 30 s after the third affected
  call; the sensor went off within 4 s once the log was normal again; no
  false alarm in 12 runs with slow, lost and unreadable entries. The
  891-scenario campaign gives the same results as 0.4.3.
- Docs: known limitation, a notification automation for the sensor, the
  advice to turn off automatic Access updates, and the recommended directory
  setup: the Viewer and at least one phone with the UniFi Access app on each
  entry, ringing together (Home Assistant and Apple Home then ring with the
  Viewer).

### Italiano

Il supporto Ubiquiti ha confermato che la voce della rubrica nel registro di
sistema di Access (il modo in cui il router sa quale famiglia è stata
chiamata) è un dettaglio interno, non un'API ufficiale: un aggiornamento di
Access può cambiarla. Questa versione fa in modo che te ne accorga e, se
vuoi, che nessuna chiamata vada persa per questo.

- **Sensore Routing problem** (diagnostico, nell'Home Assistant di ogni
  famiglia): si accende dopo 3 chiamate di fila di cui non si è potuta
  leggere la voce, comprese quelle che il registro scrive senza voce; la
  prossima voce trovata lo spegne. Il log scrive `ROUTING PROBLEM` una volta.
  Segnala anche un token senza `view:system_log`. MQTT: `<base>/routing`
  (JSON retained).
- **Nuova opzione `ring_when_unknown`** (spenta di base): una chiamata con
  avviso di cui non si legge la voce squilla lo stesso, quindi squillano
  tutte le famiglie che l'hanno attivata invece di nessuna. Quando il
  problema è noto queste chiamate squillano subito invece che dopo i 15 s di
  ricerca. Se la voce compare più tardi nel registro, la stessa chiamata non
  squilla due volte.
- **Simulazione** (router vero, tempo virtuale, 3 e 20 famiglie): quattro
  tipi di cambiamento del registro tutti rilevati, al massimo 30 s dopo la
  terza chiamata colpita; il sensore si è spento entro 4 s col registro di
  nuovo normale; nessun falso allarme in 12 prove con voci lente, perse e
  illeggibili. La campagna da 891 scenari dà gli stessi risultati della
  0.4.3.
- Documentazione: limite da conoscere, un'automazione di notifica per il
  sensore, il consiglio di disattivare gli aggiornamenti automatici di
  Access e la rubrica consigliata: in ogni voce il Viewer e almeno un
  telefono con l'app UniFi Access, che squillano insieme (così Home
  Assistant e Apple Casa squillano insieme al Viewer).

## 0.4.3 - 2026-12-03

### English

Found by a test campaign on the real router code: 891 scenarios (3, 20 and
50 families, up to 4 intercoms, from everyday use to absurd conditions),
23,261 calls and 39,176 checks, plus 87 security and privacy checks.

- **Two intercoms pressed at the same moment no longer swap families.** Once
  the log is known to name intercoms like the notifications do, an entry from
  another intercom is never taken.
- **No more guessing:** a call no longer takes an entry a few seconds away
  when its own is missing (it could be a neighbour's Viewer-only call). An
  entry nobody claimed is still rung, by its own name, by the system log
  check.
- **Busy logs:** the lookup reads only the seconds around the call, so badge
  and door events can no longer push the call's entry off the page; a full
  page is read again for the last 40 s.
- **Wrong clock on this computer:** calls are matched on the console's own
  clock, and the system log check learns the difference from the
  notifications (one warning: check NTP).
- **A failed first read no longer hides a call:** after start-up or an
  outage, calls made since the router started (or in the last 30 s) still
  ring.
- **Privacy:** every family's router looks up every call, so the normal log
  no longer names other families' entries (they stay in the debug log only).
  Do not post debug logs publicly: they list the building's calls.
- **Configuration:** a family name with control characters (new lines) is
  refused.

### Italiano

Trovati da una campagna di test sul codice vero del router: 891 scenari (3,
20 e 50 famiglie, fino a 4 citofoni, dall'uso quotidiano a condizioni
assurde), 23.261 chiamate e 39.176 controlli, più 87 controlli di sicurezza e
privacy.

- **Due citofoni premuti nello stesso istante non si scambiano più le
  famiglie.** Appena si vede che il registro chiama i citofoni come le
  notifiche, una voce di un altro citofono non viene mai presa.
- **Niente più tentativi a indovinare:** una chiamata non prende più una voce
  a qualche secondo di distanza quando la sua manca (potrebbe essere la
  chiamata ai soli Viewer di un vicino). Una voce che nessuno ha preso
  squilla comunque, col suo nome, grazie al controllo del registro.
- **Registro molto pieno:** la ricerca legge solo i secondi attorno alla
  chiamata, così badge e porte non possono più spingere la voce fuori dalla
  pagina; una pagina piena viene riletta per gli ultimi 40 s.
- **Orologio sbagliato su questo computer:** le chiamate si abbinano con
  l'orologio della console, e il controllo del registro impara la differenza
  dalle notifiche (un solo avviso: controlla l'NTP).
- **Una prima lettura fallita non nasconde più una chiamata:** dopo l'avvio o
  un'interruzione, le chiamate fatte da quando il router è partito (o negli
  ultimi 30 s) squillano comunque.
- **Privacy:** il router di ogni famiglia controlla tutte le chiamate, quindi
  il log normale non scrive più i nomi delle voci delle altre famiglie
  (restano solo nel log di debug). Non pubblicare i log di debug: elencano le
  chiamate del palazzo.
- **Configurazione:** un nome famiglia con caratteri di controllo (a capo)
  viene rifiutato.

## 0.4.2 - 2026-12-02

### English

- **Fix: two calls a moment apart could swap families.** A stress test (one
  G3, 3 families, 120 random calls, Viewer-only calls, quick second presses,
  WebSocket and MQTT drops) showed that a call could take the system log
  entry of the call just before it (or of a Viewer-only call) when its own
  entry was not in the log yet: 14 calls out of 120 rang the wrong family,
  4 did not ring. Now a call takes only an entry published within about a
  second of its own start time, and leaves an entry that fits another call
  still waiting for its entry. Same test after the fix: 120 out of 120
  right.
- The log line of a found entry now says when the entry was pressed,
  relative to the call (`pressed at -0.3 s from the call time`). If an entry
  is found only further away (last read), a warning asks to report it, so
  the time window can be adjusted.
- After a console reboot or a network outage the router now retries the
  notifications connection at least every 15 s (was up to 60 s). In the
  full stress test (console reboot, LAN outage, Home Assistant and add-on
  restarts, phones on slow mobile data) every call still rang its family:
  calls during the gap are found in the system log, at most ~14 s late.

### Italiano

- **Correzione: due chiamate ravvicinate potevano scambiarsi le famiglie.**
  Un test sotto stress (un G3, 3 famiglie, 120 chiamate a caso, chiamate
  solo ai Viewer, seconde pressioni veloci, cadute di WebSocket e MQTT) ha
  mostrato che una chiamata poteva prendere la voce del registro di sistema
  della chiamata appena precedente (o di una chiamata solo ai Viewer) quando
  la propria non era ancora nel registro: 14 chiamate su 120 hanno fatto
  squillare la famiglia sbagliata, 4 non hanno squillato. Ora una chiamata
  prende solo una voce pubblicata entro circa un secondo dal proprio inizio,
  e lascia una voce che corrisponde meglio a un'altra chiamata ancora in
  attesa. Stesso test dopo la correzione: 120 su 120 giuste.
- La riga di log di una voce trovata ora dice quando è stata premuta
  rispetto alla chiamata (`pressed at -0.3 s from the call time`). Se una
  voce si trova solo più lontana nel tempo (ultima lettura), un avviso
  chiede di segnalarlo, così si può regolare la finestra.
- Dopo un riavvio della console o un'interruzione di rete il router ora
  riprova la connessione degli avvisi almeno ogni 15 s (prima fino a 60 s).
  Nello stress test completo (riavvio della console, rete di casa giù,
  riavvii di Home Assistant e dell'add-on, telefoni su dati mobili lenti)
  ogni chiamata ha comunque squillato alla sua famiglia: le chiamate nel
  frattempo vengono trovate nel registro di sistema, al massimo ~14 s dopo.

## 0.4.1 - 2026-11-30

### English

- **0.4.0 tested on a real G3 Intercom** (thanks to Zoltun): a call to an
  entry that rings only Intercom Viewers was found in the system log and
  rang its family about 3 s after the press; a normal call rang exactly
  once, with no duplicate from the system log.
- Calls found in the system log now say **what found them** and **how long
  after the press**: `thumbnail` (reads after a door thumbnail update),
  `access.logs.add` (entry pushed by the console) or `poll` (the regular
  check). Shown in the log line, in the learn mode line
  (`[no notification: found in the system log by thumbnail 3.0 s after the
  press]`) and in the "Last ring entry" attributes (`found_by`,
  `found_after`). If it is often `poll`, lower `log_poll_seconds`.
  Suggested by Zoltun.
- Calls found in the system log now fill `device_name` (and `device_type`)
  with the intercom named in the log entry, as notified calls already did.
  Suggested by Zoltun.
- `tools/watch_calls.py` 2.2: optional **webhook test** (`--webhook [PORT]`).
  It registers a temporary Access webhook (`access.doorbell.incoming` and
  related events), shows each event with its payload, matches it with the
  notified call of the same press, looks up the entry for webhooks that
  come without a notification and removes the webhook at the end. The goal:
  find out whether calls to entries that ring only Intercom Viewers send a
  webhook, which would let the router ring sooner than with log polling.
  The token needs `view:webhook` and `edit:webhook` for this test only.

### Italiano

- **0.4.0 provata su un G3 Intercom vero** (grazie a Zoltun): una chiamata a
  una voce che fa squillare solo gli Intercom Viewer è stata trovata nel
  registro di sistema e ha fatto squillare la sua famiglia circa 3 s dopo la
  pressione; una chiamata normale ha squillato una volta sola, senza doppioni
  dal registro di sistema.
- Le chiamate trovate nel registro di sistema ora dicono **cosa le ha
  trovate** e **dopo quanto dalla pressione**: `thumbnail` (letture dopo
  l'aggiornamento della foto della porta), `access.logs.add` (voce mandata
  dalla console) o `poll` (controllo regolare). Si vede nella riga del log,
  nella riga della modalità apprendimento
  (`[no notification: found in the system log by thumbnail 3.0 s after the
  press]`) e negli attributi di "Last ring entry" (`found_by`,
  `found_after`). Se è spesso `poll`, abbassa `log_poll_seconds`.
  Suggerito da Zoltun.
- Le chiamate trovate nel registro di sistema ora riempiono `device_name` (e
  `device_type`) con il citofono indicato nella voce del registro, come già
  facevano le chiamate con avviso. Suggerito da Zoltun.
- `tools/watch_calls.py` 2.2: **prova dei webhook** facoltativa
  (`--webhook [PORTA]`). Registra un webhook di Access temporaneo
  (`access.doorbell.incoming` ed eventi collegati), mostra ogni evento con il
  suo contenuto, lo abbina alla chiamata con avviso della stessa pressione,
  cerca la voce per i webhook che arrivano senza avviso e alla fine toglie il
  webhook. Lo scopo: capire se le chiamate alle voci che fanno squillare solo
  gli Intercom Viewer mandano un webhook, così il router potrebbe squillare
  prima che leggendo il registro. Solo per questa prova il token deve avere
  `view:webhook` ed `edit:webhook`.

## 0.4.0 - 2026-11-29

### English

- **Calls to entries that ring only Intercom Viewers.** Tested on a G3
  Intercom: such calls send no `access.remote_view`, but they are in the
  system log (thanks to Zoltun). The router now finds them there:
  - right away when the door's location update carries a new thumbnail,
    reading the log a few times over about 15 s;
  - at once when the console pushes the log entry (`access.logs.add`);
  - every `log_poll_seconds` (new option, default 10, 0 = off) as a safety
    net.
- A call is never routed twice: log entries taken by notified calls are
  skipped, and log-only calls wait while a notified call is still looking
  for its own entry. Nothing old rings at start-up or after a long
  connection loss.
- The pressed entry must be within 5 s of the notification (20 s if the
  clocks differ), so two calls close together keep their own entries.
- The ring MQTT message carries `source` (`notification` or `system_log`);
  learn mode marks log-only calls.
- With unlock off, "cannot list doors" is logged at info level.
- 0.3.1 was tested on a real G3: 3 presses out of 3 routed correctly, the
  entry found after 2.2 to 4.8 s.

### Italiano

- **Chiamate alle voci che fanno squillare solo gli Intercom Viewer.**
  Provato su un G3 Intercom: queste chiamate non mandano nessun
  `access.remote_view`, ma sono nel registro di sistema (grazie a Zoltun).
  Ora il router le trova lì:
  - subito, quando l'aggiornamento della porta porta una nuova foto,
    leggendo il registro alcune volte in circa 15 s;
  - subito, quando la console invia la voce del registro
    (`access.logs.add`);
  - ogni `log_poll_seconds` (nuova opzione, di base 10, 0 = spento) come
    rete di sicurezza.
- Una chiamata non viene mai smistata due volte: le voci del registro già
  prese dalle chiamate con avviso vengono saltate, e le chiamate senza
  avviso aspettano finché una chiamata con avviso sta ancora cercando la
  sua voce. All'avvio o dopo una lunga disconnessione non squilla niente di
  vecchio.
- La voce premuta deve essere entro 5 s dall'avviso (20 s se gli orologi
  non coincidono), così due chiamate ravvicinate tengono ciascuna la sua.
- Il messaggio MQTT dello squillo contiene `source` (`notification` o
  `system_log`); la modalità apprendimento segna le chiamate senza avviso.
- Con l'apertura spenta, "cannot list doors" compare come messaggio
  informativo.
- La 0.3.1 è stata provata su una G3 vera: 3 pressioni su 3 smistate
  correttamente, voce trovata dopo 2,2–4,8 s.

## 0.3.1 - 2026-11-29

### English

- The pressed entry is looked up for about 15 s instead of 6 s. On a real
  G3 Intercom the system log entry was searchable within 3 s for most
  presses but only after about 10 s for one (thanks to Zoltun for the
  measurements). The router reads the log at about +0, 1, 2, 3, 4.5, 6, 8,
  10, 12.5 and 15.5 s and logs after how many seconds the entry was found.
- `tools/watch_calls.py` 2.1 uses the same schedule.

### Italiano

- La voce premuta viene cercata per circa 15 s invece di 6. Su un G3
  Intercom vero la voce si poteva leggere dal registro entro 3 s per quasi
  tutte le pressioni, ma per una solo dopo circa 10 s (grazie a Zoltun per
  le misure). Il router legge il registro a circa +0, 1, 2, 3, 4,5, 6, 8,
  10, 12,5 e 15,5 s e scrive nel log dopo quanti secondi l'ha trovata.
- `tools/watch_calls.py` 2.1 usa gli stessi tempi.

## 0.3.0 - 2026-11-29

### English

- **Calls are routed by directory entry name.** A G3 owner confirmed on real
  hardware that `room_id` changes on every call (it is a session id), while
  the Access system log names the pressed entry
  ([imhotep/hass-unifi-access#243](https://github.com/imhotep/hass-unifi-access/issues/243)).
  Right after each ring the router reads the system log (official API,
  `POST /api/v1/developer/system/logs`) and rings only if the pressed entry
  is this family's.
- **Simplest setup**: without other rules the family name is the entry name.
  New option `family.directory_names` (add-on: `family.directory_names`) for
  an entry with another name, or several entries. Case and extra spaces are
  ignored.
- The token now also needs **`view:system_log`**. `--check` tests it.
- Learn mode shows the pressed entry (`entry='…'`) and a ready-made
  `family.directory_names` line; the learn sensor is now *Last ring entry*.
- The ring MQTT message carries `directory_name`.
- A call that ends before its entry is found does not ring.
- `room_ids` and `door_guard_ids` still load but are obsolete (a warning is
  logged for `room_ids`).
- `tools/watch_calls.py` 2.0 shows the pressed entry of every call (token
  with `view:device` and `view:system_log`).
- Docs, test checklist and test report form updated in English and Italian.

### Italiano

- **Le chiamate vengono smistate per nome della voce della rubrica.** Un
  possessore di G3 ha confermato su hardware vero che il `room_id` cambia a
  ogni chiamata (è un codice di sessione), mentre il registro di sistema di
  Access riporta la voce premuta
  ([imhotep/hass-unifi-access#243](https://github.com/imhotep/hass-unifi-access/issues/243)).
  Subito dopo ogni squillo il router legge il registro di sistema (API
  ufficiale, `POST /api/v1/developer/system/logs`) e squilla solo se la voce
  premuta è di questa famiglia.
- **Configurazione più semplice**: senza altre regole il nome della famiglia
  è il nome della voce. Nuova opzione `family.directory_names` (add-on:
  `family.directory_names`) per una voce con un altro nome, o più voci.
  Maiuscole e spazi in più non contano.
- Il token ora serve anche con **`view:system_log`**. `--check` lo verifica.
- La modalità apprendimento mostra la voce premuta (`entry='…'`) e una riga
  `family.directory_names` già pronta; il sensore diventa *Last ring entry*.
- Il messaggio MQTT dello squillo contiene `directory_name`.
- Una chiamata che finisce prima che la sua voce venga trovata non squilla.
- `room_ids` e `door_guard_ids` si caricano ancora ma sono superati (per
  `room_ids` compare un avviso nel log).
- `tools/watch_calls.py` 2.0 mostra la voce premuta in ogni chiamata (token
  con `view:device` e `view:system_log`).
- Guide, lista di prova e modulo di resoconto aggiornati in inglese e
  italiano.

## 0.2.0 - 2026-11-27

### English

- **Several doors per family** (`unlock.doors`, up to 10): one *Unlock*
  button and one **lock** entity per door, e.g. *Portone*, *Cancello*,
  *Garage*. Add-on format: `Name=door_id`; YAML/Docker: `{name, door_id}`.
  The older `unlock.door_id` keeps working with the same entities.
- The lock shows *unlocked* after opening, *locked* again after
  `unlock.relock_seconds` (default 5), *jammed* if the console refused.
  New MQTT topics `<base>/unlock/<door>/set|state|result`; `LOCK` only
  refreshes the state. Cooldown is per door.
- Entities of removed doors (and of the old single door) are removed from
  Home Assistant automatically at start.
- Learn mode and `--list-doors` print a ready `unlock.doors` line for each
  door; `--check` lists the configured doors.
- Family names with accents give clean IDs (*Città* → `citta`).
- **Apple Home through the Home Assistant HomeKit Bridge**: step-by-step
  guide (`docs/homekit-bridge.md`) and ready-to-copy package
  (`examples/packages/intercom_family.yaml`): doorbell that rings only for
  this family, live video, lock tiles with Face ID; the
  homebridge-unifi-protect tile stays muted for talking. `Doorbell.Mute`
  also silences MQTT-triggered rings (checked in the HBUP 8.4.0 source);
  an option was requested in hjdhjd/homebridge-unifi-protect#1363.
- `tools/watch_calls.py`: standalone, read-only check (Python 3.8+, standard
  library only) that prints the `room_id` of every intercom call and says
  whether different directory entries produce different `room_id`s.
- The whole project in **English and Italian**: README/LEGGIMI (full
  mirror), every guide (`docs/` and `docs/it/`), add-on documentation and
  log hints, issue forms, examples, configuration files, changelog.
  `tools/watch_calls.py` speaks Italian on an Italian computer or with
  `--lang it`. Network docs list TCP 7446 for HBUP 8.4+ direct livestreams.

### Italiano

- **Più porte per famiglia** (`unlock.doors`, fino a 10): un pulsante
  *Unlock* e una **serratura** per ogni porta, per esempio *Portone*,
  *Cancello*, *Garage*. Formato dell'add-on: `Nome=door_id`; YAML/Docker:
  `{name, door_id}`. La vecchia opzione `unlock.door_id` continua a
  funzionare con le stesse entità.
- La serratura mostra *aperta* dopo l'apertura, di nuovo *chiusa* dopo
  `unlock.relock_seconds` (di base 5), *bloccata* se la console ha
  rifiutato. Nuovi topic MQTT `<base>/unlock/<porta>/set|state|result`;
  `LOCK` aggiorna solo lo stato. L'attesa tra due aperture vale per porta.
- Le entità delle porte tolte (e della vecchia porta singola) spariscono da
  sole da Home Assistant all'avvio.
- La modalità apprendimento e `--list-doors` scrivono una riga
  `unlock.doors` pronta per ogni porta; `--check` elenca le porte
  configurate.
- I nomi di famiglia con accenti danno ID puliti (*Città* → `citta`).
- **Apple Casa tramite il HomeKit Bridge di Home Assistant**: guida passo
  passo (`docs/it/homekit-bridge.md`) e pacchetto pronto da copiare
  (`examples/packages/intercom_family.yaml`): campanello che squilla solo
  per questa famiglia, video dal vivo, serrature con Face ID; il riquadro di
  homebridge-unifi-protect resta silenzioso e serve per parlare.
  `Doorbell.Mute` zittisce anche gli squilli via MQTT (verificato nel codice
  di HBUP 8.4.0); è stata chiesta un'opzione in
  hjdhjd/homebridge-unifi-protect#1363.
- `tools/watch_calls.py`: verifica autonoma che legge soltanto (Python 3.8+,
  solo libreria standard): scrive il `room_id` di ogni chiamata e dice se
  voci diverse della rubrica danno `room_id` diversi.
- Tutto il progetto in **inglese e italiano**: README/LEGGIMI (traduzione
  completa), ogni guida (`docs/` e `docs/it/`), documentazione e messaggi
  dell'add-on, moduli delle issue, esempi, file di configurazione,
  changelog. `tools/watch_calls.py` parla italiano su un computer in
  italiano o con `--lang it`. La guida di rete indica la porta TCP 7446 per
  il video diretto di HBUP 8.4+.

## 0.1.1 - 2026-11-26

- 🇬🇧 Add-on: without the Mosquitto broker the log no longer shows the
  Supervisor's "Service not enabled" ERROR; a clear warning explains how to
  add a broker instead.
- 🇬🇧 README/LEGGIMI: one-click "Add repository" button and tester call.
- 🇬🇧 GitHub issue forms for test reports and bugs.
- 🇮🇹 Add-on: senza il broker Mosquitto il log non mostra più l'ERRORE
  "Service not enabled" del Supervisor; un avviso chiaro spiega come
  aggiungere un broker.
- 🇮🇹 README/LEGGIMI: pulsante "Aggiungi repository" con un tocco e
  richiesta di tester.
- 🇮🇹 Moduli GitHub per resoconti di prova e segnalazioni di errori.

## 0.1.0 - 2026-11-26

First release. / Prima versione.

### English

- Per-family routing of UniFi Access intercom calls using the `room_id` of
  the called directory entry (official WebSocket API, `access.remote_view`).
- Optional matching on `door_guard_ids` and intercom `device_ids`; `ring_all`
  for single-family buildings; learn mode to discover the IDs.
- Apple Home: triggers the doorbell of homebridge-unifi-protect through MQTT
  (`<prefix>/<MAC>/doorbell/set`).
- Home Assistant: MQTT discovery of Doorbell and Call result event entities,
  Call active binary sensor, Unlock button, learn-mode sensor.
- Unlock through the official API (`PUT /doors/:id/unlock`) with the family
  shown as actor in the Access logs; retained commands are ignored and
  cleared; cooldown.
- TLS certificate pinning for the console, automatic reconnection of the
  Access WebSocket (with heartbeat) and of MQTT; stale rings are never
  delivered late.
- Home Assistant add-on and standalone Docker image; per-family Docker stack
  (Mosquitto + router + Homebridge).
- No third-party runtime dependency (Python 3.11+ standard library).

### Italiano

- Smistamento per famiglia delle chiamate del citofono UniFi Access con il
  `room_id` della voce chiamata in rubrica (API WebSocket ufficiale,
  `access.remote_view`).
- Regole facoltative su `door_guard_ids` e sugli ID dei citofoni
  `device_ids`; `ring_all` per i palazzi con una sola famiglia; modalità
  apprendimento per scoprire gli ID.
- Apple Casa: fa suonare il campanello di homebridge-unifi-protect via MQTT
  (`<prefix>/<MAC>/doorbell/set`).
- Home Assistant: MQTT discovery degli eventi Doorbell e Call result, del
  sensore Call active, del pulsante Unlock e del sensore di apprendimento.
- Apertura con l'API ufficiale (`PUT /doors/:id/unlock`) con il nome della
  famiglia nel registro di Access; comandi retained ignorati e cancellati;
  attesa tra due pressioni.
- Certificato della console fissato, ricollegamento automatico del
  WebSocket di Access (con heartbeat) e di MQTT; uno squillo vecchio non
  arriva mai in ritardo.
- Add-on di Home Assistant e immagine Docker autonoma; pacchetto Docker per
  famiglia (Mosquitto + router + Homebridge).
- Nessuna dipendenza esterna per funzionare (libreria standard di Python
  3.11+).
