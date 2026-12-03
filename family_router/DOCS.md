# UniFi Access Family Router (add-on)

🇮🇹 *La versione italiana è più sotto.*

Rings **only this family** when a visitor calls its entry in the directory of
a UniFi Access intercom (G3 Intercom). Install the add-on in **each family's
own** Home Assistant.

## Before you start

The console administrator gives each family:

- the console IP;
- an Access **API token** for this family (`view:device` and
  `view:system_log`, plus `view:space` and `edit:space` if you want to open
  doors);
- the **name of this family's entry** in the intercom directory;
- the **MAC** of the G3 Intercom (only for homebridge-unifi-protect).

Details: <https://github.com/alfo152/unifi-access-family-router/blob/main/docs/unifi-setup.md>

Install the **Mosquitto broker** add-on and the MQTT integration first.

## First start

1. Fill in `access.host`, `access.token` and `family.name`. Write the name
   **exactly as your entry in the intercom directory** (for example
   `Famiglia Rossi`; upper/lower case does not matter).
2. Start the add-on and open the **Log** tab.
3. Press your entry on the intercom. The log shows:

   ```text
   LEARN: ring on … entry='Famiglia Rossi' … -> MATCH
   LEARN: door 'UCG-Max - GF - Portone' -> door_id 0ed545f8-… (add-on: unlock.doors "Portone=0ed545f8-…")
   ```

   If it says `no match`, copy the name it shows into `family.directory_names`.
4. To open doors: turn `unlock.enabled` on and add one line per door to
   `unlock.doors`, copied from the log, e.g. `Portone=0ed545f8-…`,
   `Cancello=a8f2c6d1-…` (up to 10).
5. When it works, turn `learn_mode` off and restart.

How it works: the router reads the pressed entry from the Access **system
log** (official API), right after the ring. `room_id` changes on every call,
so it is no longer used. A call to an entry that rings **only Intercom
Viewers** sends no notification: the router finds it in the system log when
the door thumbnail changes, or at the next check (`log_poll_seconds`). The
log says what found it (`thumbnail`, `access.logs.add` or `poll`) and how
many seconds after the press: if it is often `poll`, lower
`log_poll_seconds`.

## Options

| Option | Description |
| --- | --- |
| `access.host` / `access.port` | Console IP / `12445` |
| `access.token` | This family's API token |
| `access.tls_fingerprint` | SHA-256 of the console certificate (recommended) |
| `family.name` / `family.id` | Directory entry name / topic id (derived from the name if empty) |
| `family.directory_names` | Only if the entry has another name, or the family has several entries |
| `family.device_ids` | Optional: only calls from these intercoms |
| `family.room_ids` / `family.door_guard_ids` | Obsolete rules, kept for old configurations |
| `family.ring_all` | Ring on every call (single-family building only) |
| `family.ring_when_unknown` | Ring when a call's entry cannot be read (e.g. after an Access update): every family rings instead of none (default off) |
| `mqtt.*` | Leave `host` empty to use the Home Assistant broker |
| `homebridge.enabled` / `camera_mac` / `topic_prefix` | Trigger the homebridge-unifi-protect doorbell |
| `unlock.enabled` | One Unlock button and one lock per door |
| `unlock.doors` | One `Name=door_id` line per door |
| `unlock.door_id` | Older single-door option (leave empty when you use `doors`) |
| `unlock.actor_name` / `cooldown_seconds` | Name in the Access logs / ignore repeated presses |
| `unlock.relock_seconds` | Seconds the lock shows *unlocked* before *locked* again |
| `call_timeout_seconds` | Close a call without end event after this time |
| `log_poll_seconds` | Seconds between system log checks for calls without a notification (default 10, 0 = off) |

## Entities

Device **Intercom - *family name***: *Doorbell* (event), *Call result*
(event), *Call active* (binary sensor), per door a button and a lock (e.g.
*Unlock Portone* and *Portone*), *Routing problem*, *Last ring entry* (learn
mode).

**Routing problem** turns on after 3 calls in a row whose directory entry
could not be read from the Access system log. Ubiquiti confirmed this log
detail is not a supported API: an Access update may change it. Turn off
automatic Access updates, and if the sensor turns on, open an issue:
<https://github.com/alfo152/unifi-access-family-router/issues>

## Apple Home

Ring, live video and one lock tile per door through the Home Assistant
HomeKit Bridge, with a ready-to-copy package:
<https://github.com/alfo152/unifi-access-family-router/blob/main/docs/homekit-bridge.md>

## Find the TLS fingerprint

From any computer with Python 3.11+ and a copy of the repository:

```bash
python -m family_router --fingerprint 192.168.50.1
```

(run it from the `family_router/app` folder of the repository).

Without Python, the same value can be read with OpenSSL (accepted as is):

```bash
openssl s_client -connect 192.168.50.1:12445 </dev/null 2>/dev/null | openssl x509 -noout -fingerprint -sha256
```

---

<!-- markdownlint-disable-next-line MD025 -->
# 🇮🇹 Italiano

Fa squillare **solo questa famiglia** quando un visitatore chiama la sua voce
nella rubrica del citofono UniFi Access (G3 Intercom). Installa l'add-on nel
Home Assistant **di ogni famiglia**.

## Prima di iniziare

Chi gestisce la console dà a ogni famiglia:

- l'IP della console;
- un **token API** di Access per questa famiglia (`view:device` e
  `view:system_log`, più `view:space` ed `edit:space` se vuoi aprire le
  porte);
- il **nome della voce di questa famiglia** nella rubrica del citofono;
- il **MAC** del G3 Intercom (solo per homebridge-unifi-protect).

Dettagli: <https://github.com/alfo152/unifi-access-family-router/blob/main/docs/it/unifi-setup.md>

Prima installa l'add-on **Mosquitto broker** e l'integrazione MQTT.

## Primo avvio

1. Compila `access.host`, `access.token` e `family.name`. Scrivi il nome
   **esattamente come la tua voce nella rubrica del citofono** (per esempio
   `Famiglia Rossi`; maiuscole e minuscole non contano).
2. Avvia l'add-on e apri la scheda **Registro**.
3. Premi la tua voce sul citofono. Il registro mostra:

   ```text
   LEARN: ring on … entry='Famiglia Rossi' … -> MATCH
   LEARN: door 'UCG-Max - GF - Portone' -> door_id 0ed545f8-… (add-on: unlock.doors "Portone=0ed545f8-…")
   ```

   Se c'è scritto `no match`, copia il nome che compare in
   `family.directory_names`.
4. Per aprire le porte: accendi `unlock.enabled` e aggiungi in
   `unlock.doors` una riga per porta, copiata dal registro, per esempio
   `Portone=0ed545f8-…`, `Cancello=a8f2c6d1-…` (fino a 10).
5. Quando funziona, spegni `learn_mode` e riavvia.

Come funziona: il router legge la voce premuta dal **registro di sistema**
di Access (API ufficiale), subito dopo lo squillo. Il `room_id` cambia a ogni
chiamata, quindi non si usa più. Una chiamata a una voce che fa squillare
**solo gli Intercom Viewer** non manda nessun avviso: il router la trova nel
registro di sistema quando cambia la foto della porta, o al controllo
successivo (`log_poll_seconds`). Il log dice cosa l'ha trovata
(`thumbnail`, `access.logs.add` o `poll`) e quanti secondi dopo la
pressione: se è spesso `poll`, abbassa `log_poll_seconds`.

## Opzioni

| Opzione | Descrizione |
| --- | --- |
| `access.host` / `access.port` | IP della console / `12445` |
| `access.token` | Token API di questa famiglia |
| `access.tls_fingerprint` | SHA-256 del certificato della console (consigliato) |
| `family.name` / `family.id` | Nome della voce in rubrica / id nei topic (ricavato dal nome se vuoto) |
| `family.directory_names` | Solo se la voce ha un altro nome, o la famiglia ha più voci |
| `family.device_ids` | Facoltativo: solo le chiamate da questi citofoni |
| `family.room_ids` / `family.door_guard_ids` | Regole superate, tenute per le vecchie configurazioni |
| `family.ring_all` | Squilla a ogni chiamata (solo palazzo con una famiglia) |
| `family.ring_when_unknown` | Squilla quando la voce di una chiamata non si può leggere (per esempio dopo un aggiornamento di Access): squillano tutte le famiglie invece di nessuna (di base spento) |
| `mqtt.*` | Lascia vuoto `host` per usare il broker di Home Assistant |
| `homebridge.enabled` / `camera_mac` / `topic_prefix` | Fa squillare il campanello di homebridge-unifi-protect |
| `unlock.enabled` | Un pulsante Apri e una serratura per porta |
| `unlock.doors` | Una riga `Nome=door_id` per porta |
| `unlock.door_id` | Vecchia opzione a porta singola (lasciala vuota se usi `doors`) |
| `unlock.actor_name` / `cooldown_seconds` | Nome nel registro di Access / ignora le pressioni ripetute |
| `unlock.relock_seconds` | Secondi in cui la serratura resta *aperta* prima di tornare *chiusa* |
| `call_timeout_seconds` | Chiude una chiamata senza evento di fine dopo questo tempo |
| `log_poll_seconds` | Secondi tra i controlli del registro per le chiamate senza avviso (di base 10, 0 = spento) |

## Entità

Dispositivo **Intercom - *nome famiglia***: *Doorbell* (evento campanello),
*Call result* (evento esito), *Call active* (chiamata in corso), per ogni
porta un pulsante e una serratura (per esempio *Unlock Portone* e
*Portone*), *Routing problem*, *Last ring entry* (solo modalità
apprendimento).

**Routing problem** si accende dopo 3 chiamate di fila di cui non si è
potuta leggere la voce dal registro di sistema di Access. Ubiquiti ha
confermato che questo dettaglio del registro non è un'API ufficiale: un
aggiornamento di Access può cambiarlo. Disattiva gli aggiornamenti
automatici di Access e, se il sensore si accende, apri una issue:
<https://github.com/alfo152/unifi-access-family-router/issues>

## Apple Casa

Squillo, video dal vivo e una serratura per porta tramite il HomeKit Bridge
di Home Assistant, con un pacchetto pronto da copiare:
<https://github.com/alfo152/unifi-access-family-router/blob/main/docs/it/homekit-bridge.md>

## Impronta del certificato TLS

Da un computer con Python 3.11+ e una copia del progetto:

```bash
python -m family_router --fingerprint 192.168.50.1
```

(eseguilo dalla cartella `family_router/app` del progetto).

Senza Python lo stesso valore si legge con OpenSSL (accettato così com'è):

```bash
openssl s_client -connect 192.168.50.1:12445 </dev/null 2>/dev/null | openssl x509 -noout -fingerprint -sha256
```
