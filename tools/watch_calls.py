#!/usr/bin/env python3
"""Show which directory entry each UniFi Access intercom call was for.

A standalone, read-only check: no Home Assistant, no Homebridge, no MQTT and
nothing to install besides Python 3.8 or newer. It connects to the official
UniFi Access notifications WebSocket, prints every intercom call and looks up
the pressed directory entry in the Access system log, which is what
per-family routing relies on (room_id changes on every call, so it cannot
tell entries apart).

It only reads: the API token needs "view:device" (calls) and
"view:system_log" (entry names), which cannot unlock doors.

With --webhook it also tests the Access webhooks: it listens on a local port,
registers a temporary webhook on the console (token permissions
"view:webhook" and "edit:webhook", still no door access), shows every event
the console sends and removes the webhook at the end. This checks whether
calls to entries that ring only Intercom Viewers, which send no
notification, at least send a webhook.

Usage:
    python3 watch_calls.py CONSOLE_IP[:PORT] [--duration SECONDS] [--raw] [--lang en|it]
                           [--webhook [PORT]] [--webhook-url URL]

The API token is read from the UNIFI_ACCESS_TOKEN environment variable or
asked for (hidden input). From the intercom call entry A twice and entry B
once, then press Ctrl+C to see the summary. Messages are in Italian when the
computer is set to Italian (or with --lang it), otherwise in English.

IT: verifica autonoma che legge soltanto. Mostra ogni chiamata del citofono e
il nome della voce della rubrica premuta (dal registro di sistema di Access).
Il token serve con i permessi view:device e view:system_log. Con --webhook
prova anche i webhook di Access (permessi view:webhook ed edit:webhook): il
webhook di prova viene tolto alla fine. Messaggi in italiano se il computer
è in italiano (oppure con --lang it).
"""

from __future__ import annotations

import argparse
import base64
import getpass
import hashlib
import http.client
import ipaddress
import json
import locale
import os
import queue
import socket
import ssl
import struct
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

VERSION = "2.2"
NOTIFY_PATH = "/api/v1/developer/devices/notifications"
LOGS_PATH = "/api/v1/developer/system/logs"
CALL_EVENT = "access.remotecall.request"
WEBHOOK_PATH = "/api/v1/developer/webhooks/endpoints"
WEBHOOK_NAME = "watch-calls test"
WEBHOOK_EVENTS = [
    "access.doorbell.incoming",
    "access.doorbell.incoming.REN",
    "access.doorbell.completed",
    "access.door.unlock",
]
DOORBELL_EVENTS = {"access.doorbell.incoming", "access.doorbell.incoming.REN"}
DEFAULT_WEBHOOK_PORT = 8765
# A doorbell webhook and a notification at most this far apart are one press.
MATCH_WINDOW = 10.0
# Wait this long for the notification before calling a webhook "log-only".
WEBHOOK_GRACE = 5.0
MAX_WEBHOOK_BODY = 1 << 20
# The entry is sometimes searchable only ~10 s after the press: read the log
# again at about +0, 1, 2, 3, 4.5, 6, 8, 10, 12.5 and 15.5 s.
LOOKUP_WAITS = (1.0, 1.0, 1.0, 1.5, 1.5, 2.0, 2.0, 2.5, 3.0)
DEFAULT_PORT = 12445
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_MESSAGE = 1 << 20
MAX_HEADER = 16 * 1024
PING_INTERVAL = 20.0
REASONS = {
    105: "timed out",
    106: "rejected",
    107: "door unlocked",
    108: "cancelled",
    400: "answered elsewhere",
}
REDACTED_KEYS = {"token", "channel", "secret"}

# Messages shown to the person running the check (English / Italian).
# The CALL/END lines are data and stay the same in every language.
MESSAGES: Dict[str, Dict[str, str]] = {
    "en": {
        "prompt": "UniFi Access API token (hidden): ",
        "no_token": "No token given.",
        "connecting": "Connecting to {target} ...",
        "refused": ("Refused by the console ({err}): the token is wrong or lacks the "
                    "view:device permission."),
        "handshake": "WebSocket handshake failed: {err}",
        "unreachable": "Cannot connect to {target}: {err}",
        "certificate": "Certificate SHA-256: {fp}",
        "mismatch": "The certificate does not match --fingerprint: stopping.",
        "connected": "Connected. From the intercom, call entry A twice and entry B once.",
        "ctrl_c": "Press Ctrl+C when done.",
        "duration": "Stopping by itself in {seconds:g} s.",
        "closed": "The console closed the connection: {err}",
        "error": "Connection error: {err}",
        "summary": "=== Summary ===",
        "counts": "Calls seen: {calls}, different room_id: {rooms}",
        "room": "  {room}: {n} call(s) (device {device}, door {door}, receivers {guards})",
        "none": ("No calls seen. Check that the token has the view:device permission "
                 "and call a directory entry from the intercom."),
        "one": "Only one call seen: call entry A twice and entry B once.",
        "entry": "        entry=\"{name}\"  (found in the system log after {secs:.1f} s)",
        "entry_missing": "        entry not found in the system log",
        "denied": ("The token cannot read the system log: add the view:system_log "
                   "permission to see which entry was pressed."),
        "entries": "Entries seen: {names}",
        "room_note": "room_id changes on every call (expected): routing uses the entry name.",
        "ok": ("OK: the system log names the pressed entry, so each family can ring "
               "only for its own entry here. Check that entry A appears twice."),
        "no_entry": ("Calls arrived but the pressed entry was never found in the system "
                     "log: please report it."),
        "result": "Result: {verdict}",
        "share": "You can share this summary: it contains no token or password.",
        "wh_listening": "Webhook test: listening on port {port}, the console will send events to {url}",
        "wh_port": ("Webhook test skipped: cannot listen on port {port} ({err}). Choose another "
                    "port with --webhook PORT."),
        "wh_registered": "Temporary webhook registered on the console (removed at the end).",
        "wh_denied": ("Webhook test skipped: the token needs the view:webhook and edit:webhook "
                      "permissions."),
        "wh_failed": "Webhook test skipped: the console refused the webhook ({err}).",
        "wh_removed": "Temporary webhook removed from the console.",
        "wh_not_removed": ("Could not remove the temporary webhook ({err}): it is harmless, and "
                           "the next run with --webhook removes it."),
        "wh_match": "        doorbell webhook {secs:+.1f} s from the notification",
        "wh_alone": ("        doorbell webhook without a notification (an entry that rings only "
                     "Intercom Viewers?)"),
        "wh_entry_in_payload": "        the webhook payload contains the entry name",
        "wh_summary": "--- Webhooks ---",
        "wh_counts": "Webhooks received: {total} (doorbell: {bell})",
        "wh_calls": "Notified calls with a doorbell webhook: {n} of {calls}{delay}",
        "wh_delay": " (from {lo:+.1f} to {hi:+.1f} s after the notification)",
        "wh_alone_count": "Doorbell webhooks without a notification: {n}",
        "wh_entry_yes": ("The webhook payload contains the entry name: please share one "
                         "\"payload:\" line from above."),
        "wh_entry_no": "The webhook payload does not contain the entry name.",
        "wh_none": ("No webhook arrived: check that the console can reach this computer "
                    "(firewall) and please report it."),
        "wh_viewer": ("Webhooks arrive also for calls without a notification: the router can "
                      "use them to ring sooner."),
        "wh_ok": ("Webhooks arrive for notified calls. Also call an entry that rings only "
                  "Intercom Viewers, to check that case."),
        "wh_result": "Webhook result: {verdict}",
    },
    "it": {
        "prompt": "Token API di UniFi Access (non si vede mentre lo scrivi): ",
        "no_token": "Nessun token inserito.",
        "connecting": "Connessione a {target} ...",
        "refused": ("Rifiutato dalla console ({err}): il token è sbagliato o non ha il "
                    "permesso view:device."),
        "handshake": "Handshake WebSocket non riuscito: {err}",
        "unreachable": "Impossibile collegarsi a {target}: {err}",
        "certificate": "Certificato SHA-256: {fp}",
        "mismatch": "Il certificato non corrisponde a --fingerprint: mi fermo.",
        "connected": "Collegato. Dal citofono chiama due volte la voce A e una volta la voce B.",
        "ctrl_c": "Quando hai finito premi Ctrl+C.",
        "duration": "Si ferma da solo tra {seconds:g} s.",
        "closed": "La console ha chiuso la connessione: {err}",
        "error": "Errore di connessione: {err}",
        "summary": "=== Riepilogo ===",
        "counts": "Chiamate viste: {calls}, room_id diversi: {rooms}",
        "room": ("  {room}: {n} chiamata/e (dispositivo {device}, porta {door}, "
                 "destinatari {guards})"),
        "none": ("Nessuna chiamata vista. Controlla che il token abbia il permesso "
                 "view:device e chiama una voce della rubrica dal citofono."),
        "one": "Vista una sola chiamata: chiama due volte la voce A e una volta la voce B.",
        "entry": "        voce=\"{name}\"  (trovata nel registro di sistema dopo {secs:.1f} s)",
        "entry_missing": "        voce non trovata nel registro di sistema",
        "denied": ("Il token non può leggere il registro di sistema: aggiungi il permesso "
                   "view:system_log per vedere quale voce è stata premuta."),
        "entries": "Voci viste: {names}",
        "room_note": "Il room_id cambia a ogni chiamata (normale): lo smistamento usa il nome della voce.",
        "ok": ("OK: il registro di sistema riporta la voce premuta, quindi qui ogni famiglia "
               "può squillare solo per la sua voce. Controlla che la voce A compaia due volte."),
        "no_entry": ("Le chiamate arrivano ma la voce premuta non compare mai nel registro "
                     "di sistema: segnalalo, per favore."),
        "result": "Risultato: {verdict}",
        "share": "Puoi condividere questo riepilogo: non contiene token né password.",
        "wh_listening": ("Prova dei webhook: in ascolto sulla porta {port}, la console manderà "
                         "gli eventi a {url}"),
        "wh_port": ("Prova dei webhook saltata: non posso usare la porta {port} ({err}). "
                    "Scegline un'altra con --webhook PORTA."),
        "wh_registered": "Webhook di prova registrato sulla console (viene tolto alla fine).",
        "wh_denied": ("Prova dei webhook saltata: il token deve avere i permessi view:webhook "
                      "ed edit:webhook."),
        "wh_failed": "Prova dei webhook saltata: la console ha rifiutato il webhook ({err}).",
        "wh_removed": "Webhook di prova tolto dalla console.",
        "wh_not_removed": ("Non sono riuscito a togliere il webhook di prova ({err}): non fa "
                           "danni, e la prossima prova con --webhook lo toglie."),
        "wh_match": "        webhook del campanello a {secs:+.1f} s dall'avviso",
        "wh_alone": ("        webhook del campanello senza avviso (una voce che fa squillare "
                     "solo gli Intercom Viewer?)"),
        "wh_entry_in_payload": "        il contenuto del webhook riporta il nome della voce",
        "wh_summary": "--- Webhook ---",
        "wh_counts": "Webhook ricevuti: {total} (campanello: {bell})",
        "wh_calls": "Chiamate con avviso e con webhook del campanello: {n} su {calls}{delay}",
        "wh_delay": " (da {lo:+.1f} a {hi:+.1f} s dopo l'avviso)",
        "wh_alone_count": "Webhook del campanello senza avviso: {n}",
        "wh_entry_yes": ("Il contenuto del webhook riporta il nome della voce: condividi una "
                         "riga \"payload:\" qui sopra, per favore."),
        "wh_entry_no": "Il contenuto del webhook non riporta il nome della voce.",
        "wh_none": ("Non è arrivato nessun webhook: controlla che la console raggiunga questo "
                    "computer (firewall) e segnalalo, per favore."),
        "wh_viewer": ("I webhook arrivano anche per le chiamate senza avviso: il router può "
                      "usarli per squillare prima."),
        "wh_ok": ("I webhook arrivano per le chiamate con avviso. Chiama anche una voce che fa "
                  "squillare solo gli Intercom Viewer, per provare quel caso."),
        "wh_result": "Risultato dei webhook: {verdict}",
    },
}


def detect_language(environ: Optional[Dict[str, str]] = None) -> str:
    """'it' when the computer is set to Italian, otherwise 'en'."""

    env = os.environ if environ is None else environ
    for key in ("LC_ALL", "LC_MESSAGES", "LANG", "LANGUAGE"):
        value = env.get(key, "")
        if value:
            return "it" if value.lower().startswith("it") else "en"
    if environ is not None:
        return "en"
    try:  # Windows and macOS apps often set no variable
        name = locale.getlocale()[0] or ""
    except (ValueError, TypeError):
        name = ""
    return "it" if name.lower().startswith("it") else "en"

OP_CONT, OP_TEXT, OP_BINARY, OP_CLOSE, OP_PING, OP_PONG = 0x0, 0x1, 0x2, 0x8, 0x9, 0xA


class HandshakeError(Exception):
    def __init__(self, status: int, text: str) -> None:
        super().__init__(f"HTTP {status}: {text}")
        self.status = status


class Closed(Exception):
    def __init__(self, code: int, reason: str = "") -> None:
        super().__init__(f"connection closed ({code}{': ' + reason if reason else ''})")
        self.code = code
        self.reason = reason


def parse_target(text: str) -> Tuple[str, int]:
    """Split "host", "host:port", "[ipv6]:port" or a bare IPv6 address."""
    text = text.strip()
    if not text:
        raise ValueError("empty console address")
    if text.startswith("["):
        end = text.find("]")
        if end < 0:
            raise ValueError(f"invalid address: {text}")
        host, rest = text[1:end], text[end + 1:]
        if rest and not rest.startswith(":"):
            raise ValueError(f"invalid address: {text}")
        port_text = rest[1:]
    elif text.count(":") == 1:
        host, port_text = text.split(":")
    else:
        host, port_text = text, ""
    if not host:
        raise ValueError(f"invalid address: {text}")
    port = int(port_text) if port_text else DEFAULT_PORT
    if not 0 < port < 65536:
        raise ValueError(f"invalid port: {port}")
    return host, port


def normalize_fingerprint(text: str) -> str:
    value = text.strip()
    if "=" in value:
        value = value.rsplit("=", 1)[1]
    value = value.replace(":", "").replace(" ", "").lower()
    if len(value) != 64 or any(c not in "0123456789abcdef" for c in value):
        raise ValueError("the fingerprint must be a SHA-256 value (64 hex digits)")
    return value


def format_fingerprint(hex_value: str) -> str:
    return ":".join(hex_value[i:i + 2] for i in range(0, len(hex_value), 2)).upper()


def redact(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: ("<redacted>" if k in REDACTED_KEYS else redact(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    return value


def accept_key(key: str) -> str:
    return base64.b64encode(hashlib.sha1((key + WS_GUID).encode()).digest()).decode()


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


class Connection:
    """Minimal RFC 6455 client: enough to read the Access notifications."""

    def __init__(self, sock: ssl.SSLSocket, leftover: bytes) -> None:
        self.sock = sock
        self.buf = bytearray(leftover)
        self._frag_op: Optional[int] = None
        self._frag = bytearray()

    def send_frame(self, opcode: int, payload: bytes = b"") -> None:
        header = bytearray([0x80 | opcode])
        size = len(payload)
        if size < 126:
            header.append(0x80 | size)
        elif size < 1 << 16:
            header.append(0x80 | 126)
            header += struct.pack("!H", size)
        else:
            header.append(0x80 | 127)
            header += struct.pack("!Q", size)
        mask = os.urandom(4)
        header += mask
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(bytes(header) + masked)

    def _parse_frame(self) -> Optional[Tuple[bool, int, bytes]]:
        buf = self.buf
        if len(buf) < 2:
            return None
        fin = bool(buf[0] & 0x80)
        opcode = buf[0] & 0x0F
        masked = bool(buf[1] & 0x80)
        size = buf[1] & 0x7F
        pos = 2
        if size == 126:
            if len(buf) < 4:
                return None
            size = struct.unpack("!H", bytes(buf[2:4]))[0]
            pos = 4
        elif size == 127:
            if len(buf) < 10:
                return None
            size = struct.unpack("!Q", bytes(buf[2:10]))[0]
            pos = 10
        if size > MAX_MESSAGE:
            raise Closed(1009, "message too big")
        mask = b""
        if masked:
            if len(buf) < pos + 4:
                return None
            mask = bytes(buf[pos:pos + 4])
            pos += 4
        if len(buf) < pos + size:
            return None
        payload = bytes(buf[pos:pos + size])
        del buf[:pos + size]
        if masked:
            payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        return fin, opcode, payload

    def recv_message(self) -> Tuple[int, bytes]:
        """Return the next data message; raises socket.timeout with no data."""
        while True:
            frame = self._parse_frame()
            if frame is None:
                chunk = self.sock.recv(65536)
                if not chunk:
                    raise Closed(1006, "connection lost")
                self.buf += chunk
                continue
            fin, opcode, payload = frame
            if opcode == OP_PING:
                self.send_frame(OP_PONG, payload)
            elif opcode == OP_PONG:
                pass
            elif opcode == OP_CLOSE:
                code = struct.unpack("!H", payload[:2])[0] if len(payload) >= 2 else 1005
                reason = payload[2:].decode("utf-8", "replace")
                try:
                    self.send_frame(OP_CLOSE, payload[:2])
                except OSError:
                    pass
                raise Closed(code, reason)
            elif opcode in (OP_TEXT, OP_BINARY):
                if self._frag_op is not None:
                    raise Closed(1002, "new message inside a fragmented one")
                if fin:
                    return opcode, payload
                self._frag_op, self._frag = opcode, bytearray(payload)
            elif opcode == OP_CONT:
                if self._frag_op is None:
                    raise Closed(1002, "unexpected continuation frame")
                self._frag += payload
                if len(self._frag) > MAX_MESSAGE:
                    raise Closed(1009, "message too big")
                if fin:
                    opcode, data = self._frag_op, bytes(self._frag)
                    self._frag_op, self._frag = None, bytearray()
                    return opcode, data
            else:
                raise Closed(1002, f"unknown opcode {opcode}")

    def close(self) -> None:
        try:
            self.send_frame(OP_CLOSE, struct.pack("!H", 1000))
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass


def connect(host: str, port: int, token: str, timeout: float = 10.0) -> Tuple[Connection, str]:
    raw = socket.create_connection((host, port), timeout=timeout)
    context = ssl.create_default_context()
    # UniFi consoles use a self-signed certificate: the fingerprint is printed
    # so it can be compared, and --fingerprint enforces it.
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    try:
        sock = context.wrap_socket(raw, server_hostname=None if _is_ip(host) else host)
    except Exception:
        raw.close()
        raise
    der = sock.getpeercert(binary_form=True) or b""
    fingerprint = hashlib.sha256(der).hexdigest()
    key = base64.b64encode(os.urandom(16)).decode()
    host_header = f"[{host}]" if ":" in host else host
    request = (
        f"GET {NOTIFY_PATH} HTTP/1.1\r\n"
        f"Host: {host_header}:{port}\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {key}\r\n"
        "Sec-WebSocket-Version: 13\r\n"
        f"Authorization: Bearer {token}\r\n"
        f"User-Agent: watch-calls/{VERSION}\r\n"
        "\r\n"
    )
    try:
        sock.sendall(request.encode())
        data = bytearray()
        while b"\r\n\r\n" not in data:
            chunk = sock.recv(4096)
            if not chunk:
                raise HandshakeError(0, "the console closed the connection")
            data += chunk
            if len(data) > MAX_HEADER:
                raise HandshakeError(0, "response header too large")
        head, _, leftover = bytes(data).partition(b"\r\n\r\n")
        lines = head.decode("iso-8859-1").split("\r\n")
        parts = lines[0].split(" ", 2)
        status = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
        if status != 101:
            raise HandshakeError(status, parts[2] if len(parts) > 2 else "")
        headers = {}
        for line in lines[1:]:
            name, _, value = line.partition(":")
            headers[name.strip().lower()] = value.strip()
        if headers.get("sec-websocket-accept") != accept_key(key):
            raise HandshakeError(status, "invalid Sec-WebSocket-Accept")
    except Exception:
        sock.close()
        raise
    return Connection(sock, leftover), fingerprint


def parse_entries(hits: Any) -> List[Tuple[str, int, str]]:
    """``(log id, published ms, entry name)`` of the call entries in a log page."""

    found: List[Tuple[str, int, str]] = []
    for hit in hits if isinstance(hits, list) else []:
        if not isinstance(hit, dict):
            continue
        source = hit.get("_source") if isinstance(hit.get("_source"), dict) else hit
        event = source.get("event") if isinstance(source.get("event"), dict) else {}
        if event.get("type") != CALL_EVENT and not str(event.get("log_key") or "").startswith(CALL_EVENT):
            continue
        published = event.get("published")
        if isinstance(published, bool) or not isinstance(published, (int, float)):
            continue
        targets = source.get("target") if isinstance(source.get("target"), list) else []
        for target in targets:
            if isinstance(target, dict) and str(target.get("type") or "").lower() == "directory":
                name = str(target.get("display_name") or "").strip()
                if name:
                    found.append((str(hit.get("_id") or f"{published}|{name}"), int(published), name))
    return found


def api_request(host: str, port: int, token: str, expected: Optional[str], method: str,
                path: str, body: Any = None, timeout: float = 10.0) -> Tuple[int, Any]:
    """One HTTPS call to the Access API: ``(HTTP status, parsed JSON or None)``."""

    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    conn = http.client.HTTPSConnection(host, port, context=context, timeout=timeout)
    try:
        conn.connect()
        if expected:
            der = conn.sock.getpeercert(binary_form=True) or b""  # type: ignore[union-attr]
            if hashlib.sha256(der).hexdigest() != expected:
                raise ssl.SSLError("certificate fingerprint mismatch")
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json",
                   "User-Agent": f"watch-calls/{VERSION}"}
        payload = None
        if body is not None:
            payload = json.dumps(body)
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body=payload, headers=headers)
        response = conn.getresponse()
        raw = response.read(4 * 1024 * 1024)
        status = response.status
    finally:
        conn.close()
    try:
        return status, json.loads(raw.decode("utf-8")) if raw else None
    except ValueError:
        return status, None


def describe_error(status: int, data: Any) -> str:
    code = data.get("code") if isinstance(data, dict) else None
    text = data.get("msg") if isinstance(data, dict) else None
    return " ".join(str(part) for part in (f"HTTP {status}", code, text) if part)


def local_address(host: str, port: int) -> str:
    """The address of this computer on the network that leads to the console."""

    family, _, _, _, address = socket.getaddrinfo(host, port, type=socket.SOCK_DGRAM)[0]
    probe = socket.socket(family, socket.SOCK_DGRAM)
    try:
        probe.connect(address)  # UDP: sends nothing, only picks the route
        return str(probe.getsockname()[0])
    finally:
        probe.close()


def webhook_url(ip: str, port: int) -> str:
    host = f"[{ip}]" if ":" in ip else ip
    return f"http://{host}:{port}/watch-calls"


class WebhookReceiver:
    """A small HTTP server that queues every webhook the console sends."""

    def __init__(self, port: int, bind: str = "") -> None:
        self.events: "queue.Queue[Tuple[float, Dict[str, str], bytes]]" = queue.Queue()
        events = self.events

        class Handler(BaseHTTPRequestHandler):
            server_version = f"watch-calls/{VERSION}"

            def _reply(self, status: int, text: str) -> None:
                data = text.encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self) -> None:  # noqa: N802 (http.server naming)
                received = time.time()
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    length = -1
                if not 0 <= length <= MAX_WEBHOOK_BODY:
                    self._reply(413, '{"code":"TOO_LARGE"}')
                    return
                body = self.rfile.read(length)
                headers = {"signature": self.headers.get("Signature") or ""}
                events.put((received, headers, body))
                self._reply(200, '{"code":"SUCCESS"}')

            def do_GET(self) -> None:  # noqa: N802
                self._reply(200, '{"code":"SUCCESS","msg":"watch-calls"}')

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                pass

        self.server = ThreadingHTTPServer((bind, port), Handler)
        self.server.daemon_threads = True
        self.port = int(self.server.server_address[1])
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class Webhook:
    """Registers and removes the temporary webhook endpoint on the console."""

    def __init__(self, host: str, port: int, token: str, expected: Optional[str]) -> None:
        self.host, self.port, self.token, self.expected = host, port, token, expected
        self.id = ""

    def _call(self, method: str, path: str, body: Any = None) -> Tuple[int, Any]:
        return api_request(self.host, self.port, self.token, self.expected, method, path, body)

    def _remove_stale(self) -> None:
        """Remove endpoints left by an earlier run that could not clean up."""

        try:
            status, data = self._call("GET", WEBHOOK_PATH)
        except (OSError, ssl.SSLError, http.client.HTTPException):
            return
        endpoints = data.get("data") if isinstance(data, dict) else None
        if status != 200 or not isinstance(endpoints, list):
            return
        for endpoint in endpoints:
            if isinstance(endpoint, dict) and endpoint.get("name") == WEBHOOK_NAME and endpoint.get("id"):
                try:
                    self._call("DELETE", f"{WEBHOOK_PATH}/{endpoint['id']}")
                except (OSError, ssl.SSLError, http.client.HTTPException):
                    pass

    def register(self, url: str) -> Tuple[str, str]:
        """``("ok", "")``, ``("denied", "")`` or ``("failed", reason)``."""

        self._remove_stale()
        try:
            status, data = self._call("POST", WEBHOOK_PATH, {
                "name": WEBHOOK_NAME, "endpoint": url, "events": WEBHOOK_EVENTS})
        except (OSError, ssl.SSLError, http.client.HTTPException) as err:
            return "failed", str(err)
        if status in (401, 403):
            return "denied", ""
        info = data.get("data") if isinstance(data, dict) else None
        if status == 200 and isinstance(data, dict) and data.get("code") == "SUCCESS" and isinstance(
                info, dict) and info.get("id"):
            self.id = str(info["id"])
            return "ok", ""
        if isinstance(data, dict) and str(data.get("code") or "").endswith(("UNAUTHORIZED", "FORBIDDEN")):
            return "denied", ""
        return "failed", describe_error(status, data)

    def unregister(self) -> Tuple[bool, str]:
        if not self.id:
            return True, ""
        try:
            status, data = self._call("DELETE", f"{WEBHOOK_PATH}/{self.id}")
        except (OSError, ssl.SSLError, http.client.HTTPException) as err:
            return False, str(err)
        if status == 200 and (not isinstance(data, dict) or data.get("code") in (None, "SUCCESS")):
            self.id = ""
            return True, ""
        return False, describe_error(status, data)


class EntryLookup:
    """Finds the pressed directory entry of a call in the Access system log."""

    def __init__(self, host: str, port: int, token: str, expected: Optional[str] = None,
                 waits: Tuple[float, ...] = LOOKUP_WAITS) -> None:
        self.host, self.port, self.token, self.expected = host, port, token, expected
        self.waits = waits
        self.denied = False
        self.used: Set[str] = set()

    def _search(self, since: int, until: int) -> Any:
        status, data = api_request(self.host, self.port, self.token, self.expected, "POST",
                                   f"{LOGS_PATH}?page_num=1&page_size=50",
                                   {"topic": "all", "since": since, "until": until})
        if status in (401, 403):
            raise PermissionError(status)
        if data is None:
            raise ValueError("invalid JSON from the console")
        data = data.get("data") if isinstance(data, dict) else None
        return data.get("hits") if isinstance(data, dict) else data

    def find(self, since: float) -> Tuple[Optional[str], float]:
        """Return ``(entry name or None, seconds waited)``."""

        started = time.monotonic()
        if self.denied:
            return None, 0.0
        for attempt in range(len(self.waits) + 1):
            try:
                hits = self._search(int(since - 30), int(time.time() + 30))
            except PermissionError:
                self.denied = True
                return None, 0.0
            except (OSError, ssl.SSLError, ValueError, http.client.HTTPException):
                hits = []
            fresh = [e for e in parse_entries(hits)
                     if e[0] not in self.used and e[1] >= (since - 15) * 1000]
            if fresh:
                best = min(fresh, key=lambda e: abs(e[1] - since * 1000))
                self.used.add(best[0])
                return best[2], time.monotonic() - started
            if attempt < len(self.waits):
                time.sleep(self.waits[attempt])
        return None, time.monotonic() - started


class Recorder:
    """Keeps the calls seen and prints them as they arrive."""

    def __init__(self, raw: bool = False, out: Any = None, lang: str = "en",
                 lookup: Optional[Callable[[float], Tuple[Optional[str], float]]] = None,
                 denied: Optional[Callable[[], bool]] = None) -> None:
        self.raw = raw
        self.out = out or sys.stdout
        self.msg = MESSAGES.get(lang, MESSAGES["en"])
        self.calls: List[Dict[str, Any]] = []
        self.lookup = lookup
        self.denied = denied or (lambda: False)
        self._denied_shown = False
        # Webhook test: None = not requested, otherwise "ok", "denied" or "failed".
        self.webhook_state: Optional[str] = None
        self.webhooks: List[Dict[str, Any]] = []
        self._pending: List[Dict[str, Any]] = []  # doorbell webhooks waiting for a notification

    def _print(self, text: str) -> None:
        print(text, file=self.out, flush=True)

    def handle(self, text: str) -> None:
        try:
            message = json.loads(text)
        except ValueError:
            if self.raw:
                self._print(f"[raw] {text}")
            return
        if not isinstance(message, dict):
            return
        if self.raw:
            self._print("[raw] " + json.dumps(redact(message), ensure_ascii=False))
        event = message.get("event")
        data = message.get("data") if isinstance(message.get("data"), dict) else {}
        stamp = time.strftime("%H:%M:%S")
        if event == "access.remote_view":
            room_id = str(data.get("room_id") or "(missing)")
            call: Dict[str, Any] = {
                "room_id": room_id,
                "request_id": str(data.get("request_id") or ""),
                "device": str(data.get("device_name") or data.get("device_id") or "?"),
                "door": str(data.get("door_name") or "?"),
                "guards": len(data.get("door_guard_ids") or []),
                "at": time.time(),
            }
            self.calls.append(call)
            self._print(
                f"[{stamp}] CALL  room_id={room_id}  device={call['device']}  "
                f"door={call['door']}  receivers={call['guards']}"
            )
            waiting = [w for w in self._pending if abs(w["at"] - call["at"]) <= MATCH_WINDOW]
            if waiting:
                hook = min(waiting, key=lambda w: abs(w["at"] - call["at"]))
                self._pending.remove(hook)
                self._match(call, hook)
            if self.lookup is not None:
                created = data.get("create_time")
                since = float(created) if isinstance(created, (int, float)) and not isinstance(
                    created, bool) and abs(float(created) - time.time()) < 300 else time.time()
                name, secs = self.lookup(since)
                call["entry"] = name or ""
                if name:
                    self._print(self.msg["entry"].format(name=name, secs=secs))
                elif self.denied():
                    if not self._denied_shown:
                        self._print("        " + self.msg["denied"])
                        self._denied_shown = True
                else:
                    self._print(self.msg["entry_missing"])
            if call.get("hook") is not None:
                self._check_entry(call.get("entry", ""), call["hook"], call)
        elif event == "access.remote_view.change":
            code = data.get("reason_code")
            reason = REASONS.get(code, "unknown") if isinstance(code, int) else "unknown"
            request = str(data.get("remote_call_request_id") or "")
            room = next((c["room_id"] for c in self.calls if c["request_id"] == request), "?")
            self._print(f"[{stamp}] END   room_id={room}  reason={reason} ({code})")

    def _match(self, call: Dict[str, Any], hook: Dict[str, Any]) -> None:
        call["hook"] = hook
        call["webhook_delay"] = hook["at"] - call["at"]
        hook["call"] = call
        self._print(self.msg["wh_match"].format(secs=call["webhook_delay"]))

    def _check_entry(self, name: str, hook: Dict[str, Any], owner: Dict[str, Any]) -> None:
        if name and hook.get("payload") is not None and name in json.dumps(
                hook["payload"], ensure_ascii=False):
            owner["entry_in_webhook"] = True
            self._print(self.msg["wh_entry_in_payload"])

    def handle_webhook(self, received: float, headers: Dict[str, str], body: bytes) -> None:
        """One webhook from the console (``received``: arrival time, epoch seconds)."""

        try:
            payload: Any = json.loads(body.decode("utf-8"))
        except ValueError:
            payload = None
        event = "?"
        if isinstance(payload, dict):
            event = str(payload.get("event") or payload.get("type") or payload.get("event_type") or "?")
        hook: Dict[str, Any] = {"at": received, "event": event, "payload": payload,
                                "signed": bool(headers.get("signature"))}
        self.webhooks.append(hook)
        stamp = time.strftime("%H:%M:%S", time.localtime(received))
        self._print(f"[{stamp}] WEBHOOK {event}")
        if self.raw or event in DOORBELL_EVENTS or event == "?":
            shown = json.dumps(redact(payload), ensure_ascii=False) if payload is not None else repr(
                body[:300])
            self._print("        payload: " + (shown if len(shown) <= 2000 else shown[:2000] + " ..."))
        if event not in DOORBELL_EVENTS:
            return
        free = [c for c in self.calls if c.get("hook") is None and abs(c["at"] - received) <= MATCH_WINDOW]
        if free:
            call = min(free, key=lambda c: abs(c["at"] - received))
            self._match(call, hook)
            self._check_entry(call.get("entry", ""), hook, call)
        else:
            self._pending.append(hook)

    def poll(self, now: Optional[float] = None) -> None:
        """Doorbell webhooks still without a notification after the grace time are
        calls that sent no notification: look up their entry in the system log."""

        now = time.time() if now is None else now
        for hook in [w for w in self._pending if now - w["at"] >= WEBHOOK_GRACE]:
            self._pending.remove(hook)
            hook["alone"] = True
            self._print(self.msg["wh_alone"])
            if self.lookup is None:
                continue
            name, secs = self.lookup(hook["at"])
            hook["entry"] = name or ""
            if name:
                self._print(self.msg["entry"].format(name=name, secs=secs))
                self._check_entry(name, hook, hook)
            elif self.denied():
                if not self._denied_shown:
                    self._print("        " + self.msg["denied"])
                    self._denied_shown = True
            else:
                self._print(self.msg["entry_missing"])

    def _webhook_lines(self) -> List[str]:
        msg = self.msg
        bell = [w for w in self.webhooks if w["event"] in DOORBELL_EVENTS]
        alone = [w for w in self.webhooks if w.get("alone")]
        matched = [c for c in self.calls if "webhook_delay" in c]
        lines = ["", msg["wh_summary"], msg["wh_counts"].format(total=len(self.webhooks), bell=len(bell))]
        delays = [c["webhook_delay"] for c in matched]
        delay = msg["wh_delay"].format(lo=min(delays), hi=max(delays)) if delays else ""
        lines.append(msg["wh_calls"].format(n=len(matched), calls=len(self.calls), delay=delay))
        lines.append(msg["wh_alone_count"].format(n=len(alone)))
        if bell:
            found = any(c.get("entry_in_webhook") for c in self.calls) or any(
                w.get("entry_in_webhook") for w in self.webhooks)
            lines.append(msg["wh_entry_yes"] if found else msg["wh_entry_no"])
        if alone:
            verdict = msg["wh_viewer"]
        elif matched:
            verdict = msg["wh_ok"]
        elif self.calls or self.webhooks:
            verdict = msg["wh_none"] if not bell else msg["wh_ok"]
        else:
            verdict = msg["none"]
        lines.append(msg["wh_result"].format(verdict=verdict))
        return lines

    def summary(self) -> str:
        rooms: Dict[str, List[Dict[str, Any]]] = {}
        for call in self.calls:
            rooms.setdefault(call["room_id"], []).append(call)
        msg = self.msg
        lines = ["", msg["summary"], msg["counts"].format(calls=len(self.calls), rooms=len(rooms))]
        for room_id, calls in rooms.items():
            first = calls[0]
            lines.append(msg["room"].format(room=room_id, n=len(calls), device=first["device"],
                                            door=first["door"], guards=first["guards"]))
        names: Dict[str, int] = {}
        alone = [w for w in self.webhooks if w.get("alone")]
        for call in self.calls + alone:
            if call.get("entry"):
                names[call["entry"]] = names.get(call["entry"], 0) + 1
        if names:
            lines.append(msg["entries"].format(
                names=", ".join(f'"{name}" x{n}' for name, n in names.items())))
        if len(self.calls) >= 2 and len(rooms) == len(self.calls):
            lines.append(msg["room_note"])
        total = len(self.calls) + len(alone)
        if not total:
            verdict = msg["none"]
        elif self.denied():
            verdict = msg["denied"]
        elif self.lookup is not None and not names:
            verdict = msg["no_entry"]
        elif total == 1:
            verdict = msg["one"]
        else:
            verdict = msg["ok"]
        lines.append(msg["result"].format(verdict=verdict))
        if self.webhook_state == "ok":
            lines += self._webhook_lines()
        lines.append(msg["share"])
        return "\n".join(lines)


def run(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Show which directory entry each UniFi Access intercom call was for "
                    "(read-only). / Mostra quale voce della rubrica ha chiamato ogni "
                    "chiamata del citofono UniFi Access (solo lettura).")
    parser.add_argument("console", help="IP or name of the UniFi console, optionally :PORT "
                        f"(default {DEFAULT_PORT})")
    parser.add_argument("--duration", type=float, default=0,
                        help="stop by itself after this many seconds (default: until Ctrl+C)")
    parser.add_argument("--fingerprint", help="SHA-256 fingerprint the console certificate "
                        "must have (printed at the first run)")
    parser.add_argument("--raw", action="store_true",
                        help="also print every notification (call tokens redacted)")
    parser.add_argument("--lang", choices=sorted(MESSAGES),
                        help="language of the messages / lingua dei messaggi "
                             "(default: from the computer / dal computer)")
    parser.add_argument("--webhook", nargs="?", type=int, const=DEFAULT_WEBHOOK_PORT,
                        metavar="PORT",
                        help="also test the Access webhooks: listen on PORT (default "
                             f"{DEFAULT_WEBHOOK_PORT}) and register a temporary webhook on the "
                             "console, removed at the end (token: view:webhook, edit:webhook)")
    parser.add_argument("--webhook-url",
                        help="address the console sends webhooks to (default: "
                             "http://THIS_COMPUTER:PORT/watch-calls)")
    parser.add_argument("--version", action="version", version=f"%(prog)s {VERSION}")
    args = parser.parse_args(argv)
    msg = MESSAGES[args.lang or detect_language()]

    try:
        host, port = parse_target(args.console)
        expected = normalize_fingerprint(args.fingerprint) if args.fingerprint else None
    except ValueError as err:
        parser.error(str(err))
    if args.duration < 0:
        parser.error("--duration must be positive")
    if args.webhook is not None and not 0 <= args.webhook < 65536:
        parser.error("--webhook: invalid port")
    if args.webhook_url and args.webhook is None:
        args.webhook = DEFAULT_WEBHOOK_PORT

    token = os.environ.get("UNIFI_ACCESS_TOKEN", "").strip()
    if not token:
        try:
            token = getpass.getpass(msg["prompt"]).strip()
        except (EOFError, KeyboardInterrupt):
            print("\n" + msg["no_token"], file=sys.stderr)
            return 2
    if not token:
        print(msg["no_token"], file=sys.stderr)
        return 2

    target = f"{host}:{port}"
    print(msg["connecting"].format(target=target), flush=True)
    try:
        conn, fingerprint = connect(host, port, token)
    except HandshakeError as err:
        if err.status in (401, 403):
            print(msg["refused"].format(err=err), file=sys.stderr)
            return 2
        print(msg["handshake"].format(err=err), file=sys.stderr)
        return 1
    except (OSError, ssl.SSLError) as err:
        print(msg["unreachable"].format(target=target, err=err), file=sys.stderr)
        return 1

    print(msg["certificate"].format(fp=format_fingerprint(fingerprint)), flush=True)
    if expected and fingerprint != expected:
        print(msg["mismatch"], file=sys.stderr)
        conn.close()
        return 1
    print(msg["connected"], flush=True)
    print(msg["duration"].format(seconds=args.duration) if args.duration else msg["ctrl_c"],
          flush=True)

    lookup = EntryLookup(host, port, token, expected)
    recorder = Recorder(raw=args.raw, lang=args.lang or detect_language(),
                        lookup=lookup.find, denied=lambda: lookup.denied)
    receiver: Optional[WebhookReceiver] = None
    webhook: Optional[Webhook] = None
    if args.webhook is not None:
        receiver, webhook = start_webhook(args, host, port, token, expected, msg, recorder)
    conn.sock.settimeout(1.0)
    deadline = time.monotonic() + args.duration if args.duration else None
    last_ping = time.monotonic()
    status = 0
    try:
        while deadline is None or time.monotonic() < deadline:
            if receiver is not None:
                drain_webhooks(receiver, recorder)
            if time.monotonic() - last_ping >= PING_INTERVAL:
                conn.send_frame(OP_PING, b"watch-calls")
                last_ping = time.monotonic()
            try:
                opcode, payload = conn.recv_message()
            except socket.timeout:
                continue
            if opcode == OP_TEXT:
                recorder.handle(payload.decode("utf-8", "replace"))
    except KeyboardInterrupt:
        pass
    except Closed as err:
        print(msg["closed"].format(err=err), file=sys.stderr)
        status = 1
    except (OSError, ssl.SSLError) as err:
        print(msg["error"].format(err=err), file=sys.stderr)
        status = 1
    finally:
        conn.close()
        if receiver is not None:
            try:
                drain_webhooks(receiver, recorder, final=True)
            except KeyboardInterrupt:
                pass
            stop_webhook(receiver, webhook, msg)
    print(recorder.summary(), flush=True)
    return status


def start_webhook(args: argparse.Namespace, host: str, port: int, token: str,
                  expected: Optional[str], msg: Dict[str, str],
                  recorder: Recorder) -> Tuple[Optional[WebhookReceiver], Optional[Webhook]]:
    """Listen for webhooks and register the temporary endpoint on the console."""

    try:
        receiver = WebhookReceiver(args.webhook)
    except OSError as err:
        print(msg["wh_port"].format(port=args.webhook, err=err), file=sys.stderr)
        return None, None
    try:
        url = args.webhook_url or webhook_url(local_address(host, port), receiver.port)
    except OSError as err:
        receiver.stop()
        print(msg["wh_failed"].format(err=err), file=sys.stderr)
        return None, None
    receiver.start()
    print(msg["wh_listening"].format(port=receiver.port, url=url), flush=True)
    webhook = Webhook(host, port, token, expected)
    state, reason = webhook.register(url)
    recorder.webhook_state = state
    if state == "ok":
        print(msg["wh_registered"], flush=True)
        return receiver, webhook
    receiver.stop()
    print(msg["wh_denied"] if state == "denied" else msg["wh_failed"].format(err=reason),
          file=sys.stderr)
    return None, None


def drain_webhooks(receiver: WebhookReceiver, recorder: Recorder, final: bool = False) -> None:
    while True:
        try:
            received, headers, body = receiver.events.get_nowait()
        except queue.Empty:
            break
        recorder.handle_webhook(received, headers, body)
    # at the end, waiting webhooks no longer wait for a notification
    recorder.poll(time.time() + WEBHOOK_GRACE if final else None)


def stop_webhook(receiver: WebhookReceiver, webhook: Optional[Webhook], msg: Dict[str, str]) -> None:
    if webhook is not None:
        removed, reason = webhook.unregister()
        print(msg["wh_removed"] if removed else msg["wh_not_removed"].format(err=reason),
              file=sys.stdout if removed else sys.stderr, flush=True)
    receiver.stop()


if __name__ == "__main__":
    sys.exit(run())
