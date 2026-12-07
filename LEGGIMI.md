# UniFi Access Family Router

🇬🇧 [Read in English](README.md)

![Un G3 Intercom, tre famiglie: il visitatore chiama la Famiglia A, squilla solo la Famiglia A](docs/images/hero-it.png)

**Un G3 Intercom UniFi, più famiglie, ognuna con il suo Home Assistant e la
sua Apple Casa: squilla solo la famiglia che il visitatore ha chiamato.**

UniFi Access fa scegliere al visitatore una famiglia nella rubrica del
citofono, ma le integrazioni per la casa smart sanno solo che "qualcuno ha
suonato". Questo progetto ascolta le **API ufficiali di UniFi Access**, legge
quale voce della rubrica è stata premuta (dal registro di sistema di Access) e
fa squillare **solo quella famiglia**:

- 🍎 **Apple Casa**: campanello con anteprima e video dal vivo, più una
  serratura per ogni porta, tramite il HomeKit Bridge di Home Assistant
  ([pacchetto pronto](examples/packages/intercom_family.yaml)); per parlare
  c'è [homebridge-unifi-protect](https://github.com/hjdhjd/homebridge-unifi-protect)
- 🏠 **Home Assistant**, tramite MQTT discovery (evento campanello, stato
  della chiamata, un pulsante Apri e una serratura per ogni porta:
  *Portone*, *Cancello*, *Garage*…)

![Animazione: con la solita configurazione HomeKit ogni chiamata fa squillare tutte le case; con il Family Router il visitatore chiama la Famiglia A e squillano solo l'Apple Casa e l'Home Assistant della Famiglia A, che poi apre la porta](docs/images/explainer.gif)

*Animazione dimostrativa (in inglese), non una registrazione reale.*

Ogni famiglia ha **la sua copia**: suo token API, suo broker MQTT, suo
Homebridge, suo Home Assistant. In comune ci sono solo il citofono e la
console UniFi nell'armadio delle scale.

> **Stato:** 0.4.4. **Provato su un G3 Intercom vero** con l'add-on
> ([prova di un possessore di G3](https://github.com/imhotep/hass-unifi-access/issues/243)):
> lo smistamento per **nome della voce della rubrica** (letto dal registro di
> sistema di Access) ha fatto squillare solo la famiglia della voce premuta,
> una chiamata normale ha squillato una volta sola, e una chiamata a una voce
> che fa squillare **solo gli Intercom Viewer** (senza avviso) è stata
> trovata nel registro di sistema e ha squillato circa 3 s dopo la
> pressione. Un test sotto stress (120 chiamate a caso, 3 famiglie) ha
> trovato che due chiamate ravvicinate potevano scambiarsi le famiglie:
> corretto nella 0.4.2 (120 su 120 giuste). Il supporto Ubiquiti ha
> confermato che il nome della voce nel registro di sistema non è un'API
> ufficiale e può cambiare: dalla 0.4.4 un sensore **Routing problem** avvisa
> se un aggiornamento di Access lo rompe. Leggi i [limiti da conoscere](#limiti-da-conoscere) e la
> [lista di prova](docs/it/testing-checklist.md).

[![Aggiungi il repository a Home Assistant](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Falfo152%2Funifi-access-family-router)

## 🧪 Cerco tester

Hai un **G3 Intercom** (o Intercom) con **UniFi Access** e almeno due voci
in rubrica? Fai una delle prove qui sotto, premi **due volte la voce A e una
volta la voce B** e
[manda un resoconto](https://github.com/alfo152/unifi-access-family-router/issues/new?template=test_report.yml)
(anche in italiano). Togli token e password da quello che incolli.

Cosa vogliamo ancora sapere:

- il router fa squillare **solo** la famiglia della voce premuta (confermato
  su una G3: altri resoconti sono benvenuti)?
- quanto tempo passa tra la pressione e lo squillo?
- per una voce che fa squillare **solo gli Intercom Viewer** (nessun
  telefono tra i destinatari): cosa ha trovato la chiamata e dopo quanto?
  La riga del log dice, per esempio,
  `[no notification: found in the system log by thumbnail 3.0 s after the press]`.
- **Usi Alexa o Google Home?** Dovrebbe funzionare tramite l'integrazione
  Alexa / Google Assistant di Home Assistant stesso, senza cambiare niente
  nel router: rendi visibili l'evento *Doorbell* e le entità *lock* delle
  porte, attiva gli annunci del campanello nell'app Alexa e imposta il PIN
  per aprire. **Non ancora provato**: facci sapere se l'annuncio suona e la
  porta si apre.

### Add-on del router

Installa l'add-on (0.4.4 o successivo), dagli un token con **view:device** e
**view:system_log**, e metti in `family.name` il nome di una voce della
rubrica. Con `learn_mode: true` (impostazione di partenza) il log mostra
ogni chiamata:

```text
LEARN: ring on … entry='Famiglia Rossi' … -> MATCH
```

L'apertura resta spenta finché non la accendi tu, quindi nessuna porta viene
aperta.

### Verifica in 5 minuti senza Home Assistant

Niente Home Assistant, Homebridge o MQTT? [`tools/watch_calls.py`](tools/watch_calls.py)
mostra la voce premuta in ogni chiamata, con il solo Python 3.8+ su un
computer che raggiunge la console. Legge soltanto.

1. In UniFi Access: *Settings → General → Advanced → API Token*
   (Impostazioni → Generali → Avanzate), crea un token con i soli permessi
   **view:device** e **view:system_log** (non può aprire porte; cancellalo
   dopo la prova).
2. Scarica e avvia lo script:

   ```sh
   curl -O https://raw.githubusercontent.com/alfo152/unifi-access-family-router/main/tools/watch_calls.py
   python3 watch_calls.py IP_DELLA_CONSOLE --lang it
   ```

   Su Windows usa `py` al posto di `python3`. Su un computer in italiano
   i messaggi sono già in italiano anche senza `--lang it`.

3. Incolla il token quando lo chiede, premi due volte la voce A e una volta
   la voce B sul citofono, premi **Ctrl+C** e condividi il riepilogo (non
   contiene il token).
4. Facoltativo, **prova dei webhook**: aggiungi al token **view:webhook** ed
   **edit:webhook** e avvia `python3 watch_calls.py IP_DELLA_CONSOLE --webhook`.
   Lo script registra un webhook di prova sulla console e lo toglie alla
   fine. Premi una voce normale e una voce che fa squillare solo gli
   Intercom Viewer: il riepilogo dice se i webhook arrivano per tutte e due.
   La console deve raggiungere il tuo computer sulla porta 8765 (consentila
   nel firewall, oppure scegli un'altra porta con `--webhook PORTA`).

---

## Come funziona

```text
                 Scale (in comune)                       Famiglia A (privato)
  ┌───────────────────────────────────────┐   ┌──────────────────────────────────────┐
  │ G3 Intercom ── rubrica: A / B / C     │   │ family-router (token A)              │
  │      │                                │   │   voce == "A" ? ──► broker MQTT A    │
  │ Console UniFi (Access + Protect) ─────┼──►│                          │           │
  │   1. WebSocket access.remote_view     │   │   Home Assistant A ◄─────┘           │
  │   2. registro: premuta la voce "A"    │   │   (evento campanello, porte)         │
  │                                       │   │    └─► HomeKit Bridge ─► Apple Casa A│
  │                                       │   │        (squillo, video, serrature)   │
  │                                       │   │   Homebridge A ─► Apple Casa A (voce)│
  └───────────────────────────────────────┘   └──────────────────────────────────────┘
                                   (uguale per la famiglia B e la famiglia C)
```

1. Il visitatore sceglie una famiglia nella rubrica del G3 Intercom.
2. La console manda `access.remote_view` sul WebSocket delle notifiche. Il
   suo `room_id` è un codice di sessione nuovo a ogni chiamata, quindi non
   dice quale voce è stata premuta. (Una chiamata a una voce che fa
   squillare solo gli Intercom Viewer non manda nessun avviso: vedi il
   punto 3.)
3. Il router di ogni famiglia legge il **registro di sistema** di Access (API
   ufficiale, `view:system_log`), dove la chiamata è registrata con il nome
   esatto della voce premuta, e lo confronta con il nome della propria voce.
   Lì trova anche le chiamate senza avviso, quando cambia la foto della porta
   o al controllo regolare successivo. Reagisce solo quello giusto:
   - fa scattare l'evento **Doorbell** (campanello) e accende **Call
     active** (chiamata in corso) nel Home Assistant di quella famiglia; il
     HomeKit Bridge di Home Assistant fa squillare l'Apple Casa di quella
     famiglia (notifica con anteprima, video dal vivo);
   - se vuoi, pubblica `true` su `unifi/protect/<MAC del G3>/doorbell/set`
     per homebridge-unifi-protect (utile quando arriverà
     [HBUP#1363](https://github.com/hjdhjd/homebridge-unifi-protect/issues/1363),
     vedi [limiti da conoscere](#limiti-da-conoscere)).
4. Quando la chiamata finisce (risposta, apertura, annullata, scaduta) Home
   Assistant riceve l'evento **Call result** (esito) e **Call active** si
   spegne.
5. **Apertura**: ogni porta ha un pulsante in Home Assistant e una serratura
   (la serratura è quella che vede Apple Casa, con Face ID). Entrambi usano
   l'endpoint ufficiale di apertura; il registro di Access mostra quale
   famiglia ha aperto.

## Funzioni

- Smistamento per **nome della voce della rubrica** (di base il nome della
  famiglia), letto dal registro di sistema di Access; regola facoltativa
  sugli ID dei citofoni `device_ids`; `ring_all` per i palazzi con una sola
  famiglia.
- **Modalità apprendimento**: il log mostra la voce premuta in ogni chiamata
  e se corrisponde.
- Sensore **Routing problem**: si accende quando la voce premuta non si può
  più leggere dal registro di sistema (per esempio dopo un aggiornamento di
  Access), con una riserva facoltativa, `ring_when_unknown`, che squilla lo
  stesso.
- MQTT discovery per Home Assistant: `event` Doorbell (`device_class:
  doorbell`, usabile come `linked_doorbell_sensor` di HomeKit), `event` Call
  result, `binary_sensor` Call active, `binary_sensor` diagnostico Routing
  problem, sensore diagnostico per l'apprendimento.
- **Più porte per famiglia** (fino a 10): un `button` e una `lock` per
  ognuna. La serratura mostra *aperta* dopo l'apertura, di nuovo *chiusa*
  dopo qualche secondo, *bloccata* se la console ha rifiutato. Le entità
  delle porte tolte vengono cancellate da sole.
- Apertura con il nome della famiglia nel registro di Access, attesa tra due
  pressioni per ogni porta, comandi "retained" ignorati e cancellati
  (altrimenti aprirebbero la porta a ogni ricollegamento).
- **Certificato della console fissato** (impronta SHA-256).
- Ricollegamento automatico del WebSocket di Access (con heartbeat) e di
  MQTT, indipendenti tra loro. Le chiamate rimaste in coda durante un guasto
  MQTT vengono scartate se più vecchie di 15 s: nessuno squilla minuti dopo
  che il visitatore se n'è andato.
- **Add-on** di Home Assistant, immagine **Docker** autonoma, **pacchetto
  docker compose** per famiglia (Mosquitto + router + Homebridge).
- **Nessuna dipendenza esterna** per funzionare (solo la libreria standard
  di Python 3.11+).

## Cosa serve

| Componente | Note |
| --- | --- |
| Console UniFi con **UniFi Access** e **UniFi Protect** | Per esempio UCG-Max (con un disco per Protect) |
| **G3 Intercom** + hub della porta (per esempio Door Hub Mini) | Rubrica con una voce per famiglia |
| Per ogni famiglia: un piccolo computer sempre acceso | Con HA OS (add-on) o Docker (pacchetto) |
| Per ogni famiglia: broker MQTT | Add-on Mosquitto o il Mosquitto del pacchetto |
| Per ogni famiglia: HomeKit Bridge di Home Assistant | Squillo e serrature in Apple Casa ([guida](docs/it/homekit-bridge.md)) |
| Per ogni famiglia: Homebridge + homebridge-unifi-protect ≥ 8.0 | Per parlare da Apple Casa (richiede Homebridge 2.0) |
| Rete | Ogni famiglia raggiunge la console sulla porta TCP 12445 (API di Access) e sulle porte di Protect |

## Avvio rapido

1. **Configurazione UniFi** (rubrica, un token API e un utente locale per
   famiglia, reti separate): [docs/it/unifi-setup.md](docs/it/unifi-setup.md)
2. **Installa il router per ogni famiglia**
   - Home Assistant OS: installa l'add-on **Mosquitto broker** e
     l'integrazione **MQTT**, poi aggiungi questo repository con il pulsante
     **Aggiungi il repository** qui sopra (oppure *Impostazioni → Componenti
     aggiuntivi → Negozio → ⋮ → Repository*) e installa **UniFi Access
     Family Router**. Compila `access.host`, `access.token`,
     `access.tls_fingerprint`, `family.name`; lascia `mqtt.host` vuoto (usa
     il broker di Home Assistant);
   - oppure Docker: copia la cartella [`stack/`](stack/) sul computer della
     famiglia e segui i comandi in cima a
     [`stack/docker-compose.yml`](stack/docker-compose.yml).
3. **Leggi l'impronta del certificato** della console e mettila in
   `access.tls_fingerprint`:

   ```bash
   python -m family_router --fingerprint 192.168.50.1
   # pacchetto Docker: docker compose run --rm router --fingerprint 192.168.50.1
   ```

4. **Nome della voce**: metti in `family.name` il nome della tua voce della
   rubrica (oppure elencalo in `family.match.directory_names`; nell'add-on:
   `family.directory_names`). Con `learn_mode: true` premi la tua voce: il
   log (e il sensore *Last ring entry*) mostra `entry='…' -> MATCH`. Poi
   metti `learn_mode: false` e riavvia. Se il log dice che la voce non è
   stata trovata, controlla il permesso `view:system_log` e segnalalo su
   GitHub.
5. **Porte** (facoltativo): la modalità apprendimento scrive anche una riga
   pronta per ogni porta, per esempio
   `LEARN: door 'Portone' -> door_id … (add-on: unlock.doors "Portone=…")`.
   Metti `unlock.enabled: true` e in `unlock.doors` una riga per porta:

   ```yaml
   doors:
     - Portone=0ed545f8-…
     - Cancello=a8f2c6d1-…
   ```

   Fino a 10 porte; per ognuna Home Assistant crea un pulsante e una
   serratura ([dettagli](docs/it/home-assistant.md#3-porte)).
6. **Apple Casa**: [docs/it/homekit-bridge.md](docs/it/homekit-bridge.md)
   (squillo e serrature, pacchetto pronto da copiare: si inquadrano 2 codici
   QR con l'app Casa) e [docs/it/homekit.md](docs/it/homekit.md) (parlare,
   con il riquadro di homebridge-unifi-protect tenuto silenzioso).
7. **Home Assistant** (schermata, notifica con Apri):
   [docs/it/home-assistant.md](docs/it/home-assistant.md)
8. **Fai la lista di prova**: [docs/it/testing-checklist.md](docs/it/testing-checklist.md):
   ogni famiglia riceve solo le sue chiamate, l'apertura funziona e il
   registro di Access mostra quale famiglia ha aperto.

**Riga di comando.** Da una copia del repository esegui una volta
`pip install .`: da lì `family-router …` equivale a
`python -m family_router …` (oppure, senza installare,
`PYTHONPATH=family_router/app python -m family_router …`). Nel pacchetto
Docker usa `docker compose run --rm router …`.

Controlla in ogni momento la configurazione e il token:

```bash
python -m family_router --config config.yaml --check
python -m family_router --config config.yaml --list-doors
# pacchetto Docker:
docker compose run --rm router --config /config/config.yaml --check
```

## Configurazione

Esempio completo: [`config.example.yaml`](config.example.yaml). L'add-on usa
le stesse opzioni (le regole di riconoscimento stanno direttamente sotto
`family`).

| Opzione | Predefinito | Descrizione |
| --- | --- | --- |
| `access.host` | – | IP o nome della console UniFi (senza `https://`) |
| `access.port` | `12445` | Porta delle API di Access |
| `access.token` | – | Token API di questa famiglia. Variabile d'ambiente alternativa: `FAMILY_ROUTER_ACCESS_TOKEN` |
| `access.tls_fingerprint` | `""` | SHA-256 del certificato della console (ammessi i due punti). **Consigliato** |
| `access.verify_ssl` / `access.ca_file` | `false` / `""` | Verifica con una CA al posto dell'impronta |
| `family.name` / `family.id` | – | Nome / id nei topic (`a-z`, `0-9`, `_`; ricavato dal nome se vuoto). Senza altre regole, `name` è anche il nome della voce della rubrica |
| `family.match.directory_names` | `[]` | Nomi delle voci della rubrica di questa famiglia (maiuscole e spazi in più non contano) |
| `family.match.device_ids` | `[]` | Reagisce solo a questi citofoni |
| `family.match.room_ids` / `door_guard_ids` | `[]` | Regole superate per le vecchie configurazioni (il `room_id` cambia a ogni chiamata) |
| `family.match.ring_all` | `false` | Squilla a ogni chiamata (palazzo con una sola famiglia) |
| `family.match.ring_when_unknown` | `false` | Squilla quando la voce di una chiamata con avviso non si può leggere (per esempio dopo un aggiornamento di Access): squillano tutte le famiglie invece di nessuna. Vedi i [limiti da conoscere](#limiti-da-conoscere) |
| `mqtt.host` / `mqtt.port` | – / `1883` | Il broker della famiglia. Add-on: vuoto = broker di Home Assistant |
| `mqtt.username` / `mqtt.password` | `""` | Credenziali del broker |
| `mqtt.tls` / `mqtt.tls_insecure` | `false` | MQTT su TLS / salta la verifica TLS |
| `mqtt.base_topic` | `access_family_router` | Prefisso dei topic |
| `mqtt.discovery` / `mqtt.discovery_prefix` | `true` / `homeassistant` | Discovery di Home Assistant |
| `homebridge.enabled` | `false` | Fa suonare il campanello di homebridge-unifi-protect |
| `homebridge.topic_prefix` | `unifi/protect` | = `mqttTopic` del plugin |
| `homebridge.camera_mac` | – | MAC del G3 Intercom in Protect (qualsiasi formato) |
| `unlock.enabled` | `false` | Crea un pulsante Apri e una serratura per porta |
| `unlock.doors` | `[]` | Porte da aprire: elementi `{name, door_id}` oppure righe `"Nome=door_id"` (add-on). ID dalla modalità apprendimento o da `--list-doors`; fino a 10 |
| `unlock.door_id` | – | Vecchia opzione a porta singola (usa questa oppure `unlock.doors`) |
| `unlock.actor_name` | `<nome> (family router)` | Nome mostrato nel registro di Access |
| `unlock.cooldown_seconds` | `3` | Ignora le pressioni ripetute (per porta) |
| `unlock.relock_seconds` | `5` | Secondi in cui la serratura risulta *aperta* prima di tornare *chiusa* (1–60) |
| `learn_mode` | `false` | Scrive/pubblica la voce premuta in ogni chiamata (nell'add-on: `true`) |
| `call_timeout_seconds` | `60` | Chiude una chiamata che non ha mai ricevuto l'evento di fine |
| `log_poll_seconds` | `10` | Secondi tra i controlli del registro per le chiamate senza avviso (voci solo con Intercom Viewer); `0` = spento |
| `log_level` | `info` | `debug`, `info`, `warning`, `error`. `debug` elenca tutte le chiamate del palazzo: non pubblicarlo |

## Topic MQTT

`<base>` = `access_family_router/<family.id>`

| Topic | Direzione | Contenuto |
| --- | --- | --- |
| `<base>/status` | uscita, retained | `online` / `offline` (Last Will) |
| `<base>/ring` | uscita | `{"event_type":"ring","request_id","source","directory_name","room_id","door_name","device_name"}` |
| `<base>/call` | uscita, retained | `ON` / `OFF` |
| `<base>/call_result` | uscita | `{"event_type":"answered_elsewhere\|unlocked\|rejected\|canceled\|timeout\|expired\|unknown","reason_code","request_id"}` |
| `<base>/learn` | uscita, retained | Nome della voce e ID dell'ultima chiamata (solo modalità apprendimento) |
| `<base>/routing` | uscita, retained | `{"problem":false,"reason":"","missed_in_a_row":0}`; `reason` = `entries_not_found` oppure `no_system_log_permission` |
| `<base>/unlock/<porta>/set` | entrata | `PRESS` o `UNLOCK` apre; `LOCK` aggiorna solo lo stato; i messaggi retained sono ignorati e cancellati |
| `<base>/unlock/<porta>/state` | uscita, retained | `LOCKED` / `UNLOCKED` / `JAMMED` |
| `<base>/unlock/<porta>/result` | uscita | `{"ok":true,"door":"portone","time":…}` oppure `{"ok":false,"door":…,"error":…}` |
| `<homebridge.topic_prefix>/<MAC>/doorbell/set` | uscita | `true` |

`<porta>` è il nome della porta in minuscolo e senza accenti (`Cancello
carrabile` → `cancello_carrabile`). Con la vecchia opzione `unlock.door_id`
i topic sono `<base>/unlock/set`, `<base>/unlock/state` e
`<base>/unlock/result`.

## Sicurezza

- **Un token API per famiglia**, solo con i permessi necessari:
  `view:device` (notifiche), `view:system_log` (voce premuta) e, solo se vuoi
  aprire le porte, `view:space` + `edit:space`. Mai un account admin.
- Ogni token vede le notifiche e **tutto il registro di sistema** di Access
  (chiamate di tutte le famiglie, aperture, attività degli amministratori).
  Ogni router agisce solo sulle chiamate della sua famiglia, ma dai ogni
  token solo alla sua famiglia.
- **Fissa il certificato della console** (`access.tls_fingerprint`).
- Il comando di apertura passa dal broker della famiglia: **disattiva
  l'accesso anonimo** e usa una password per ogni client (il pacchetto
  Docker lo fa già).
- Separa la rete di ogni famiglia dalle altre; permetti solo le porte della
  console che servono ([docs/it/unifi-setup.md](docs/it/unifi-setup.md)).

## Limiti da conoscere

- **Il nome della voce nel registro di sistema non è un'API ufficiale.** Il
  supporto Ubiquiti ha confermato (dicembre 2026) che il target directory di
  `access.remotecall.request` è un dettaglio interno del registro, che può
  cambiare formato e tempi, e che `access.remote_view` non porta la voce.
  Il supporto ha girato la richiesta al team di Access: **votala sulla
  [UniFi Community](https://community.ui.com/questions/Feature-Request-UniFi-Access-notification-webhook-for-every-intercom-call-with-the-selected-directo/88fe86a9-9441-4f5d-8c42-e7a699e86129)**. Se un aggiornamento di Access
  lo cambia, le chiamate smettono di squillare nella casa giusta. Dalla
  0.4.4:
  - il sensore **Routing problem** si accende (e il log scrive `ROUTING
    PROBLEM`) dopo 3 chiamate di fila di cui non si è potuta leggere la voce;
    la prossima voce trovata lo spegne. In una simulazione di quattro tipi di
    cambiamento del registro (3 e 20 famiglie) si è acceso al massimo 30 s
    dopo la terza chiamata colpita, si è spento entro 4 s col registro di
    nuovo normale, e non si è mai acceso in 12 prove con voci lente, perse e
    illeggibili. Se Access rinominasse l'evento della chiamata stesso, solo
    le chiamate con avviso potrebbero mostrare il problema;
  - con `ring_when_unknown: true`, una chiamata **con avviso** di cui non si
    legge la voce squilla lo stesso: squillano tutte le famiglie che l'hanno
    attivato, invece di nessuna. Le prime squillano dopo i 15 s di ricerca;
    quando il problema è noto squillano subito. Anche la prima chiamata dopo
    la correzione fa squillare tutti, poi lo smistamento torna normale. Le
    chiamate che fanno squillare solo gli Intercom Viewer non possono
    squillare così (non mandano avvisi);
  - disattiva gli aggiornamenti automatici di UniFi Access e aggiorna a mano
    dopo aver letto le note di rilascio e le issue di questo progetto.
- **Ritardo dello squillo**: il router squilla quando la voce premuta si
  può leggere dal registro di sistema. Su una G3 vera ci sono voluti circa
  3 s per quasi tutte le pressioni e circa 10 s per una, quindi il router la
  cerca per circa 15 s.
- **Chiamate che fanno squillare solo gli Intercom Viewer**: non mandano
  nessuna notifica WebSocket (confermato su una G3). Il router le trova nel
  registro di sistema quando cambia la foto della porta (pochi secondi) o al
  controllo regolare successivo (`log_poll_seconds`, ogni 10 s di base). Su
  una G3 vera una chiamata così ha squillato circa 3 s dopo la pressione,
  mentre il Viewer squilla subito. La riga del log dice cosa ha trovato la
  chiamata (`thumbnail`, `access.logs.add` o `poll`) e dopo quanto: se è
  spesso `poll`, abbassa `log_poll_seconds`.
- **I nomi delle voci** devono essere diversi per ogni famiglia sullo stesso
  citofono.
- **Apple Casa, squilli automatici**: homebridge-unifi-protect ≥ 8.0 fa
  squillare HomeKit a *ogni* pressione del citofono, e il suo interruttore
  `Doorbell.Mute` zittisce anche gli squilli comandati via MQTT (verificato
  nel codice della versione 8.4.0). Per questo oggi lo squillo per famiglia
  in Apple Casa passa dal HomeKit Bridge di Home Assistant
  ([docs/it/homekit-bridge.md](docs/it/homekit-bridge.md)), con il riquadro
  HBUP tenuto silenzioso per parlare. All'autore è stata chiesta un'opzione
  per ignorare gli squilli automatici di Access
  ([homebridge-unifi-protect#1363](https://github.com/hjdhjd/homebridge-unifi-protect/issues/1363)).
- **Telecamera del G3 Intercom in Home Assistant**: la strada del HomeKit
  Bridge richiede che il G3 Intercom compaia come telecamera
  nell'integrazione ufficiale UniFi Protect; da confermare su un G3 vero.
- **Audio nei due sensi in Apple Casa**: lo fornisce homebridge-unifi-protect
  e dipende da Protect, che deve offrire il parla/ascolta per il G3 Intercom
  (un proprietario di G3 ha confermato che la sessione nativa di Protect
  funziona). Il plugin non ha la cancellazione dell'eco: nell'app Casa senti
  la tua voce (chi è alla porta sente bene).
- **Parlare da una schermata di Home Assistant** non fa parte di questo
  progetto.
- Il router di ogni famiglia deve raggiungere direttamente la console
  (TCP 12445).

## Sviluppo

```bash
python -m unittest discover -s tests -t .     # 3.11+, nessuna dipendenza
python -m pytest                              # gli stessi test con pytest
python -m mypy --strict family_router/app/family_router
```

I test comprendono: controllo della configurazione, lettura dei messaggi
ufficiali, smistamento per tre famiglie, codifica MQTT verificata con la
specifica MQTT 3.1.1, il client MQTT contro un broker di prova, il client
WebSocket contro la libreria Node.js `ws` su TLS (frammentazione, messaggi
grandi, ping/pong, codici di chiusura, heartbeat, token sbagliato,
certificato fissato), il client REST, il servizio con i ricollegamenti, la
riga di comando, la coerenza di documentazione ed esempi nelle due lingue e
una simulazione completa di un palazzo con 3 famiglie. I test WebSocket e di
simulazione completa vengono saltati se mancano `node` e il modulo `ws`
(`WS_MODULE_PATH`).

## Avvertenze

Non affiliato né approvato da Ubiquiti Inc. UniFi, UniFi Access e UniFi
Protect sono marchi di Ubiquiti Inc. HomeKit e Apple Casa sono marchi di
Apple Inc. Uso a tuo rischio: questo programma può aprire una porta.

## Licenza

[MIT](LICENSE) (testo legale in inglese).
