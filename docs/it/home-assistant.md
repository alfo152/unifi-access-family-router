# Home Assistant

🇬🇧 [Read in English](../home-assistant.md)

## 1. Collegamento al broker della famiglia

- **Add-on**: lascia vuoto `mqtt.host` per usare il broker di Home Assistant
  (add-on Mosquitto). L'add-on chiede le credenziali al Supervisor.
- **Pacchetto Docker**: aggiungi in Home Assistant l'integrazione MQTT che
  punta al Mosquitto della famiglia (utente `homeassistant`).

## 2. Entità create (MQTT discovery)

Dispositivo **Intercom - *nome famiglia***. Gli ID dipendono dai nomi; con la
famiglia "Famiglia Rossi" e le porte `Portone` e `Cancello` di solito sono:

| Entità | Significato |
| --- | --- |
| `event.intercom_famiglia_rossi_doorbell` | Scatta `ring` quando chiamano **questa famiglia** |
| `event.intercom_famiglia_rossi_call_result` | Esito: `answered_elsewhere` (risposto altrove), `unlocked` (aperto), `rejected` (rifiutata), `canceled` (annullata), `timeout`, `expired` (scaduta), `unknown` |
| `binary_sensor.intercom_famiglia_rossi_call_active` | Acceso mentre la chiamata squilla |
| `button.intercom_famiglia_rossi_unlock_portone` | Apre il *Portone* (un pulsante per porta, solo con `unlock.enabled`) |
| `lock.intercom_famiglia_rossi_portone` | La stessa porta come serratura: *chiusa*, *aperta* per `relock_seconds` dopo l'apertura, *bloccata* se la console ha rifiutato. Per Apple Casa |
| `sensor.intercom_famiglia_rossi_last_ring_entry` | Solo in modalità apprendimento: l'ultima voce della rubrica premuta |
| `binary_sensor.intercom_famiglia_rossi_routing_problem` | Acceso quando la voce premuta non si può più leggere dal registro di sistema (3 chiamate di fila), per esempio dopo un aggiornamento di Access. Attributi: `reason`, `missed_in_a_row` |

Con la vecchia opzione a porta singola `unlock.door_id` le entità sono
`button.intercom_famiglia_rossi_unlock` e `lock.intercom_famiglia_rossi_door`.
Le entità delle porte tolte dalla configurazione spariscono al successivo
avvio del router.

Controlla gli ID veri in *Impostazioni → Dispositivi e servizi → MQTT*.

Ricevi una notifica sul telefono se lo smistamento smette di funzionare (il
nome della voce nel registro di sistema non è un'API ufficiale di Ubiquiti,
quindi un aggiornamento di Access può cambiarlo):

```yaml
automation:
  - alias: "Citofono: problema di smistamento"
    triggers:
      - trigger: state
        entity_id: binary_sensor.intercom_famiglia_rossi_routing_problem
        to: "on"
    actions:
      - action: notify.mobile_app_il_mio_iphone
        data:
          title: "Citofono"
          message: "Le chiamate potrebbero non squillare qui: controlla il log dell'add-on."
```

## 3. Porte

La modalità apprendimento scrive una riga pronta per ogni porta della
console:

```text
LEARN: door 'UCG-Max - GF - Portone' -> door_id 0ed545f8-… (add-on: unlock.doors "Portone=0ed545f8-…")
```

Add-on (sezione `unlock`):

```yaml
enabled: true
doors:
  - Portone=0ed545f8-…
  - Cancello=a8f2c6d1-…
```

Docker / riga di comando (`config.yaml`):

```yaml
unlock:
  enabled: true
  doors:
    - name: Portone
      door_id: 0ed545f8-…
    - name: Cancello
      door_id: a8f2c6d1-…
```

Fino a 10 porte. Il nome entra negli ID delle entità (senza accenti:
*Città* → `citta`).

## 4. Video

Aggiungi l'integrazione ufficiale **UniFi Protect** con l'utente locale di
questa famiglia: il G3 Intercom compare come telecamera (per esempio
`camera.g3_intercom_high`).

## 5. Esempi

- **Apple Casa** (squillo solo per la famiglia, serrature): pacchetto
  [`examples/packages/intercom_family.yaml`](../../examples/packages/intercom_family.yaml),
  guida [homekit-bridge.md](homekit-bridge.md)
- Schermata (video durante la chiamata + un pulsante per porta):
  [`examples/ha-dashboard.yaml`](../../examples/ha-dashboard.yaml)
- Notifica sul telefono con il tasto **Apri**:
  [`examples/ha-automations.yaml`](../../examples/ha-automations.yaml)

## 6. Modalità apprendimento nell'add-on

Con `learn_mode` acceso, il **Registro** dell'add-on mostra la voce della
rubrica premuta in ogni chiamata e se è di questa famiglia:

```text
LEARN: ring on Door 236b (e4388386be1d) entry='Famiglia Rossi' door_guard_ids=… -> MATCH
LEARN: ring on Door 236b (e4388386be1d) entry='Interno 3' door_guard_ids=… -> no match (add-on: family.directory_names "Interno 3")
LEARN: door 'UCG-Max - GF - Portone' -> door_id 0ed545f8-… (add-on: unlock.doors "Portone=0ed545f8-…")
```

Di base il router squilla per la voce che si chiama come `family.name`. Se
la tua voce ha un altro nome, copialo in `family.directory_names`. Copia le
porte in `unlock.doors` se vuoi aprirle, poi spegni `learn_mode` e riavvia
l'add-on.
