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

Usage:
    python3 watch_calls.py CONSOLE_IP[:PORT] [--duration SECONDS] [--raw] [--lang en|it]

The API token is read from the UNIFI_ACCESS_TOKEN environment variable or
asked for (hidden input). From the intercom call entry A twice and entry B
once, then press Ctrl+C to see the summary. Messages are in Italian when the
computer is set to Italian (or with --lang it), otherwise in English.

IT: verifica autonoma che legge soltanto. Mostra ogni chiamata del citofono e
il nome della voce della rubrica premuta (dal registro di sistema di Access).
Il token serve con i permessi view:device e view:system_log. Messaggi in
italiano se il computer è in italiano (oppure con --lang it).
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
import socket
import ssl
import struct
import sys
import time
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

VERSION = "2.1"
NOTIFY_PATH = "/api/v1/developer/devices/notifications"
LOGS_PATH = "/api/v1/developer/system/logs"
CALL_EVENT = "access.remotecall.request"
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
REDACTED_KEYS = {"token", "channel"}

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


class EntryLookup:
    """Finds the pressed directory entry of a call in the Access system log."""

    def __init__(self, host: str, port: int, token: str, expected: Optional[str] = None,
                 waits: Tuple[float, ...] = LOOKUP_WAITS) -> None:
        self.host, self.port, self.token, self.expected = host, port, token, expected
        self.waits = waits
        self.denied = False
        self.used: Set[str] = set()

    def _search(self, since: int, until: int) -> Any:
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        conn = http.client.HTTPSConnection(self.host, self.port, context=context, timeout=10)
        try:
            conn.connect()
            if self.expected:
                der = conn.sock.getpeercert(binary_form=True) or b""  # type: ignore[union-attr]
                if hashlib.sha256(der).hexdigest() != self.expected:
                    raise ssl.SSLError("certificate fingerprint mismatch")
            body = json.dumps({"topic": "all", "since": since, "until": until})
            conn.request("POST", f"{LOGS_PATH}?page_num=1&page_size=50", body=body, headers={
                "Authorization": f"Bearer {self.token}", "Accept": "application/json",
                "Content-Type": "application/json", "User-Agent": f"watch-calls/{VERSION}"})
            response = conn.getresponse()
            payload = response.read(4 * 1024 * 1024)
            status = response.status
        finally:
            conn.close()
        if status in (401, 403):
            raise PermissionError(status)
        data = json.loads(payload.decode("utf-8")) if payload else {}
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
            except (OSError, ssl.SSLError, ValueError):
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
            call = {
                "room_id": room_id,
                "request_id": str(data.get("request_id") or ""),
                "device": str(data.get("device_name") or data.get("device_id") or "?"),
                "door": str(data.get("door_name") or "?"),
                "guards": len(data.get("door_guard_ids") or []),
            }
            self.calls.append(call)
            self._print(
                f"[{stamp}] CALL  room_id={room_id}  device={call['device']}  "
                f"door={call['door']}  receivers={call['guards']}"
            )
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
        elif event == "access.remote_view.change":
            code = data.get("reason_code")
            reason = REASONS.get(code, "unknown") if isinstance(code, int) else "unknown"
            request = str(data.get("remote_call_request_id") or "")
            room = next((c["room_id"] for c in self.calls if c["request_id"] == request), "?")
            self._print(f"[{stamp}] END   room_id={room}  reason={reason} ({code})")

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
        for call in self.calls:
            if call.get("entry"):
                names[call["entry"]] = names.get(call["entry"], 0) + 1
        if names:
            lines.append(msg["entries"].format(
                names=", ".join(f'"{name}" x{n}' for name, n in names.items())))
        if len(self.calls) >= 2 and len(rooms) == len(self.calls):
            lines.append(msg["room_note"])
        if not self.calls:
            verdict = msg["none"]
        elif self.denied():
            verdict = msg["denied"]
        elif self.lookup is not None and not names:
            verdict = msg["no_entry"]
        elif len(self.calls) == 1:
            verdict = msg["one"]
        else:
            verdict = msg["ok"]
        lines += [msg["result"].format(verdict=verdict), msg["share"]]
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
    conn.sock.settimeout(1.0)
    deadline = time.monotonic() + args.duration if args.duration else None
    last_ping = time.monotonic()
    status = 0
    try:
        while deadline is None or time.monotonic() < deadline:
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
    print(recorder.summary(), flush=True)
    return status


if __name__ == "__main__":
    sys.exit(run())
