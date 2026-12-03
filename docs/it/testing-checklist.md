# Lista di prova sull'impianto vero

🇬🇧 [Read in English](../testing-checklist.md)

Falla una volta dopo l'installazione, con qualcuno al citofono. Spunta ogni
riga per **ciascuna** famiglia.

## Preparazione

- [ ] `python -m family_router --config config.yaml --check` (o il log
      dell'add-on all'avvio) mostra `OK notifications WebSocket` e
      `OK system log` per ogni famiglia.
- [ ] `access.tls_fingerprint` è impostato (nel log nessun avviso
      "NOT verified").
- [ ] Il broker MQTT rifiuta un client senza password.

## Modalità apprendimento

- [ ] Ogni voce della rubrica, quando viene premuta, scrive il suo nome
      (`entry='Famiglia Rossi'`) e `MATCH` solo nel router della sua famiglia.
- [ ] La riga compare entro pochi secondi dalla pressione (di solito fino
      a 3 s, a volte circa 10 s). Il log dice dopo quanti secondi la voce è
      stata trovata: scrivilo nel resoconto.
- [ ] Una voce che fa squillare **solo gli Intercom Viewer** (nessun
      telefono) fa squillare lo stesso la sua famiglia, con
      `[no notification: found in the system log by …]` nella riga del
      log. La riga dice cosa ha trovato la chiamata (`thumbnail`,
      `access.logs.add` o `poll`) e dopo quanto dalla pressione: scrivilo
      nel resoconto, e segnalalo se non squilla.
- [ ] Una chiamata normale non squilla mai due volte (una dall'avviso, una
      dal registro di sistema).

Se il registro dice che la voce non è stata trovata nel registro di sistema,
controlla il permesso `view:system_log` del token e segnalalo in una issue.

## Chiamate

| # | Azione al citofono | Risultato atteso |
| --- | --- | --- |
| 1 | Chiama la famiglia A | Solo A: Apple Casa squilla con video dal vivo, in HA scatta *Doorbell*, *Call active* acceso. B e C: niente. App UniFi/schermi: solo i destinatari di A. |
| 2 | Ripeti per B e C | Uguale, ogni famiglia da sola |
| 3 | Rispondi e apri dall'app UniFi | In HA *Call result* = `unlocked`, *Call active* spento |
| 4 | Lascia squillare senza rispondere | *Call result* = `timeout` (o `expired` dopo `call_timeout_seconds`) |
| 5 | Il visitatore annulla | *Call result* = `canceled` |
| 6 | Chiama A con il Viewer di A e un telefono nella stessa voce, che squillano insieme | Viewer, app UniFi, HA e Apple Casa squillano più o meno insieme; il log del router mostra una chiamata normale (non *without a notification*) |

## Apple Casa

- [ ] Solo le chiamate della tua famiglia fanno squillare la telecamera del
      HomeKit Bridge ([homekit-bridge.md](homekit-bridge.md)); il riquadro
      HBUP silenzioso non squilla mai.
- [ ] Parlare: chi è alla porta ti sente (tu senti l'eco della tua voce).
- [ ] Ogni serratura chiede Face ID / Touch ID e apre la sua porta; mostra
      *aperta*, poi *chiusa* dopo `relock_seconds`.

## Home Assistant

- [ ] Ogni pulsante *Unlock* apre la sua porta (e solo quella); il registro
      di Access mostra il nome della famiglia.
- [ ] Con un `door_id` sbagliato la serratura risulta *bloccata* e il log del
      router spiega l'errore.
- [ ] La notifica sul telefono con *Apri* funziona anche fuori casa (app
      Companion).
- [ ] *Routing problem* resta *spento* dopo le chiamate di prova.

## Resistenza ai guasti

- [ ] Spegni il computer della famiglia A: B e C funzionano lo stesso.
- [ ] Riavvia la console: ogni router si ricollega da solo (log
      `Connected to UniFi Access notifications`) entro circa un minuto.
- [ ] Riavvia il broker di una famiglia: il router si ricollega e le entità
      di HA tornano disponibili.
