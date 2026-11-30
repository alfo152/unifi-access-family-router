"""Tests for tools/watch_calls.py, the standalone read-only room_id check."""

from __future__ import annotations

import ast
import asyncio
import importlib.util
import io
import json
import os
import re
import signal
import sys
import time
import unittest
from pathlib import Path

from .support import HAVE_NODE_WS, HAVE_OPENSSL, SelfSignedCert, end_message, ring_message

SCRIPT = Path(__file__).resolve().parent.parent / "tools" / "watch_calls.py"
_spec = importlib.util.spec_from_file_location("watch_calls", SCRIPT)
assert _spec is not None and _spec.loader is not None
watch_calls = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(watch_calls)

TOKEN = "token-view-device"
WS_ONLY = "token-notifications-only"
WEBHOOK_TOKEN = "token-with-webhooks"
ROOM_A = "WR-e4388386be1d-AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
ROOM_B = "WR-e4388386be1d-BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB"


class PureFunctionTests(unittest.TestCase):
    def test_python_38_syntax(self) -> None:
        ast.parse(SCRIPT.read_text(), feature_version=(3, 8))

    def test_parse_target(self) -> None:
        cases = {
            "192.168.1.1": ("192.168.1.1", 12445),
            "192.168.1.1:443": ("192.168.1.1", 443),
            "console.local": ("console.local", 12445),
            "[fd00::1]:12445": ("fd00::1", 12445),
            "[fd00::1]": ("fd00::1", 12445),
            "fd00::1": ("fd00::1", 12445),
        }
        for text, expected in cases.items():
            self.assertEqual(watch_calls.parse_target(text), expected, text)
        for bad in ("", ":12445", "host:0", "host:70000", "[fd00::1", "[fd00::1]x"):
            with self.assertRaises(ValueError, msg=bad):
                watch_calls.parse_target(bad)

    def test_fingerprint(self) -> None:
        value = "ab" * 32
        for text in (value, value.upper(), watch_calls.format_fingerprint(value),
                     "SHA256=" + value, "sha256 Fingerprint=" + watch_calls.format_fingerprint(value)):
            self.assertEqual(watch_calls.normalize_fingerprint(text), value)
        with self.assertRaises(ValueError):
            watch_calls.normalize_fingerprint("abc")

    def test_accept_key_rfc_example(self) -> None:
        self.assertEqual(watch_calls.accept_key("dGhlIHNhbXBsZSBub25jZQ=="),
                         "s3pPLMBiTxaQ9kYGzzhZRbK+xOo=")

    def test_redact(self) -> None:
        message = json.loads(ring_message(ROOM_A, "r1"))
        redacted = watch_calls.redact(message)
        self.assertEqual(redacted["data"]["token"], "<redacted>")
        self.assertEqual(redacted["data"]["channel"], "<redacted>")
        self.assertEqual(redacted["data"]["room_id"], ROOM_A)

    def recorder(self, entries: list[str | None] | None = None, denied: bool = False,
                 lang: str = "en") -> "watch_calls.Recorder":
        """A recorder whose system-log lookup returns ``entries`` in order."""

        if entries is None and not denied:
            return watch_calls.Recorder(out=io.StringIO(), lang=lang)
        names = iter(entries or [])

        def lookup(since: float) -> tuple[str | None, float]:
            return (None, 0.0) if denied else (next(names), 0.4)

        return watch_calls.Recorder(out=io.StringIO(), lang=lang, lookup=lookup,
                                    denied=lambda: denied)

    def test_entries_from_the_system_log(self) -> None:
        rec = self.recorder(["Famiglia Rossi", "Famiglia Rossi", "Famiglia Bianchi"])
        rec.handle(ring_message("WR-x-1", "r1"))
        rec.handle(end_message("r1", 105))
        rec.handle(ring_message("WR-x-2", "r2"))
        rec.handle(ring_message("WR-x-3", "r3"))
        out = rec.out.getvalue()
        self.assertIn('entry="Famiglia Rossi"  (found in the system log after 0.4 s)', out)
        self.assertIn("END   room_id=WR-x-1  reason=timed out (105)", out)
        summary = rec.summary()
        self.assertIn('Entries seen: "Famiglia Rossi" x2, "Famiglia Bianchi" x1', summary)
        self.assertIn("room_id changes on every call", summary)
        self.assertIn("Result: OK", summary)

    def test_entry_not_found_or_denied(self) -> None:
        rec = self.recorder([None, None])
        rec.handle(ring_message("WR-x-1", "r1"))
        rec.handle(ring_message("WR-x-2", "r2"))
        self.assertIn("entry not found in the system log", rec.out.getvalue())
        self.assertIn("please report it", rec.summary())
        rec = self.recorder(denied=True)
        rec.handle(ring_message("WR-x-1", "r1"))
        rec.handle(ring_message("WR-x-2", "r2"))
        self.assertEqual(rec.out.getvalue().count("view:system_log"), 1)  # shown once
        self.assertIn("view:system_log", rec.summary())

    def test_verdict_one_and_none(self) -> None:
        rec = self.recorder()
        self.assertIn("No calls seen", rec.summary())
        rec.handle(ring_message(ROOM_A, "r1"))
        self.assertIn("Only one call seen", rec.summary())

    def test_parse_entries(self) -> None:
        hits = [
            {"_id": "a", "_source": {"event": {"type": "access.remotecall.request", "published": 5000},
                                     "target": [{"type": "UA-G3-Intercom", "id": "x"},
                                                {"type": "directory", "display_name": "Rossi"}]}},
            {"_id": "b", "_source": {"event": {"type": "access.door.unlock", "published": 6000},
                                     "target": [{"type": "directory", "display_name": "No"}]}},
        ]
        self.assertEqual(watch_calls.parse_entries(hits), [("a", 5000, "Rossi")])
        self.assertEqual(watch_calls.parse_entries(None), [])

    def test_italian_summary(self) -> None:
        rec = self.recorder(lang="it")
        self.assertIn("Nessuna chiamata vista", rec.summary())
        rec = self.recorder(["Rossi", "Rossi", "Bianchi"], lang="it")
        rec.handle(ring_message("WR-x-1", "r1"))
        self.assertIn("Vista una sola chiamata", rec.summary())
        rec.handle(ring_message("WR-x-2", "r2"))
        rec.handle(ring_message("WR-x-3", "r3"))
        summary = rec.summary()
        self.assertIn("=== Riepilogo ===", summary)
        self.assertIn('Voci viste: "Rossi" x2, "Bianchi" x1', summary)
        self.assertIn("Risultato: OK", summary)
        self.assertIn("non contiene token", summary)
        # the CALL lines are data: the same in every language
        self.assertIn("CALL  room_id=WR-x-1", rec.out.getvalue())
        self.assertIn('voce="Rossi"', rec.out.getvalue())

    def test_messages_cover_both_languages(self) -> None:
        en, it = watch_calls.MESSAGES["en"], watch_calls.MESSAGES["it"]
        self.assertEqual(set(en), set(it))
        for key in en:
            self.assertEqual(
                sorted(re.findall(r"{(\w+)", en[key])), sorted(re.findall(r"{(\w+)", it[key])), key
            )

    def test_detect_language(self) -> None:
        detect = watch_calls.detect_language
        self.assertEqual(detect({"LANG": "it_IT.UTF-8"}), "it")
        self.assertEqual(detect({"LANG": "en_US.UTF-8"}), "en")
        self.assertEqual(detect({"LC_ALL": "C", "LANG": "it_IT.UTF-8"}), "en")
        self.assertEqual(detect({"LC_ALL": "it_IT.UTF-8", "LANG": "en_US"}), "it")
        self.assertEqual(detect({}), "en")

    def test_ignores_noise(self) -> None:
        rec = self.recorder()
        for text in ("Hello", "[]", "null", '{"event": "access.device.update", "data": {}}',
                     '{"event": "access.remote_view", "data": "oops"}'):
            rec.handle(text)
        self.assertEqual(len(rec.calls), 1)  # the malformed call is still counted
        self.assertEqual(rec.calls[0]["room_id"], "(missing)")

    def webhook_body(self, event: str = "access.doorbell.incoming", **data: object) -> bytes:
        return json.dumps({"event": event, "event_object_id": "o1", "data": data}).encode()

    def test_webhook_url(self) -> None:
        self.assertEqual(watch_calls.webhook_url("192.168.1.5", 8765),
                         "http://192.168.1.5:8765/watch-calls")
        self.assertEqual(watch_calls.webhook_url("fd00::5", 8765), "http://[fd00::5]:8765/watch-calls")

    def test_no_webhook_section_without_the_option(self) -> None:
        rec = self.recorder(["Rossi", "Bianchi"])
        rec.handle(ring_message("WR-x-1", "r1"))
        rec.handle(ring_message("WR-x-2", "r2"))
        self.assertNotIn("Webhook", rec.summary())

    def test_webhook_after_the_notification(self) -> None:
        rec = self.recorder(["Rossi", "Rossi"])
        rec.webhook_state = "ok"
        rec.handle(ring_message("WR-x-1", "r1"))
        rec.handle_webhook(rec.calls[0]["at"] + 0.5, {"signature": "t=1,v1=ab"},
                           self.webhook_body(door_name="Portone", secret="hidden"))
        rec.handle(ring_message("WR-x-2", "r2"))
        out = rec.out.getvalue()
        self.assertIn("WEBHOOK access.doorbell.incoming", out)
        self.assertIn('"secret": "<redacted>"', out)
        self.assertNotIn("hidden", out)
        self.assertIn("doorbell webhook +0.5 s from the notification", out)
        summary = rec.summary()
        self.assertIn("Webhooks received: 1 (doorbell: 1)", summary)
        self.assertIn("Notified calls with a doorbell webhook: 1 of 2 "
                      "(from +0.5 to +0.5 s after the notification)", summary)
        self.assertIn("does not contain the entry name", summary)
        self.assertIn("Webhook result: Webhooks arrive for notified calls", summary)
        self.assertIn("Result: OK", summary)

    def test_webhook_before_the_notification(self) -> None:
        rec = self.recorder(["Rossi"])
        rec.webhook_state = "ok"
        rec.handle_webhook(time.time() - 1.0, {}, self.webhook_body(name="Rossi"))
        rec.handle(ring_message("WR-x-1", "r1"))
        out = rec.out.getvalue()
        self.assertRegex(out, r"doorbell webhook -1\.\d s from the notification")
        self.assertIn("the webhook payload contains the entry name", out)
        rec.poll(time.time() + 60)  # already matched: not a call without notification
        self.assertNotIn("without a notification (an entry", rec.out.getvalue())
        self.assertIn("contains the entry name", rec.summary())

    def test_webhook_without_a_notification(self) -> None:
        rec = self.recorder(["Bianchi"])
        rec.webhook_state = "ok"
        start = time.time()
        rec.handle_webhook(start, {}, self.webhook_body(directory={"name": "Bianchi"}))
        rec.poll(start + 1)
        self.assertNotIn("without a notification", rec.out.getvalue())
        rec.poll(start + watch_calls.WEBHOOK_GRACE)
        out = rec.out.getvalue()
        self.assertIn("doorbell webhook without a notification", out)
        self.assertIn('entry="Bianchi"', out)
        self.assertIn("the webhook payload contains the entry name", out)
        summary = rec.summary()
        self.assertIn('Entries seen: "Bianchi" x1', summary)
        self.assertIn("Only one call seen", summary)
        self.assertIn("Doorbell webhooks without a notification: 1", summary)
        self.assertIn("Webhook result: Webhooks arrive also for calls without a notification", summary)

    def test_webhook_noise_and_other_events(self) -> None:
        rec = self.recorder(["Rossi"])
        rec.webhook_state = "ok"
        rec.handle(ring_message("WR-x-1", "r1"))
        rec.handle_webhook(time.time(), {}, b"not json")
        rec.handle_webhook(time.time(), {}, self.webhook_body("access.door.unlock", door="Portone"))
        out = rec.out.getvalue()
        self.assertIn("WEBHOOK ?", out)
        self.assertIn("payload: b'not json'", out)
        self.assertIn("WEBHOOK access.door.unlock", out)
        self.assertNotIn("Portone", out.split("WEBHOOK access.door.unlock")[1])  # shown with --raw only
        summary = rec.summary()
        self.assertIn("Webhooks received: 2 (doorbell: 0)", summary)
        self.assertIn("No webhook arrived", summary)

    def test_webhook_italian(self) -> None:
        rec = self.recorder(["Rossi"], lang="it")
        rec.webhook_state = "ok"
        rec.handle(ring_message("WR-x-1", "r1"))
        rec.handle_webhook(rec.calls[0]["at"] + 0.2, {}, self.webhook_body())
        self.assertIn("webhook del campanello a +0.2 s dall'avviso", rec.out.getvalue())
        summary = rec.summary()
        self.assertIn("--- Webhook ---", summary)
        self.assertIn("Risultato dei webhook: I webhook arrivano per le chiamate con avviso", summary)

    def test_raw_mode_hides_tokens(self) -> None:
        rec = watch_calls.Recorder(raw=True, out=io.StringIO())
        rec.handle(ring_message(ROOM_A, "r1"))
        output = rec.out.getvalue()
        self.assertIn("<redacted>", output)
        self.assertNotIn("6dff120f-2688-497d-856f-0ca08b383d1d", output)


@unittest.skipUnless(HAVE_NODE_WS and HAVE_OPENSSL, "node 'ws' or openssl not available")
class LiveTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        from .ws_fake import NodeAccessServer

        self.cert = SelfSignedCert()
        self.server = NodeAccessServer(
            self.cert,
            {
                TOKEN: ["view:device", "view:system_log"],
                WS_ONLY: ["view:device"],
                WEBHOOK_TOKEN: ["view:device", "view:system_log", "view:webhook", "edit:webhook"],
            },
        )
        await self.server.start()

    async def asyncTearDown(self) -> None:
        await self.server.stop()
        self.cert.cleanup()

    async def spawn(self, *args: str, token: str = TOKEN) -> asyncio.subprocess.Process:
        env = {**os.environ, "UNIFI_ACCESS_TOKEN": token, "LC_ALL": "C.UTF-8"}
        return await asyncio.create_subprocess_exec(
            sys.executable, "-I", str(SCRIPT), f"127.0.0.1:{self.server.port}", *args,
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE, env=env,
        )

    async def finish(self, proc: asyncio.subprocess.Process) -> tuple[int, str, str]:
        out, err = await asyncio.wait_for(proc.communicate(), 20)
        assert proc.returncode is not None
        return proc.returncode, out.decode(), err.decode()

    async def test_full_session(self) -> None:
        proc = await self.spawn("--duration", "4")
        connected = await self.server.wait_event(lambda e: e["event"] == "connected", timeout=10)
        self.assertEqual(connected["token"], TOKEN)
        self.assertTrue(connected["ua"].startswith("watch-calls/"))
        await self.server.log_call("Famiglia Rossi")
        mark = len(self.server.events)
        await self.server.broadcast(ring_message(ROOM_A, "r1"))
        await self.server.broadcast(end_message("r1", 106))
        await self.server.wait_event(self.log_search, start=mark, timeout=10)
        await asyncio.sleep(0.3)
        await self.server.log_call("Famiglia Bianchi")
        # A notification split into WebSocket fragments, and a server ping.
        text = ring_message(ROOM_B, "r2")
        await self.server.send(cmd="fragmented", parts=[text[:50], text[50:120], text[120:]])
        await self.server.send(cmd="ping", data="keepalive")
        await self.server.wait_event(lambda e: e["event"] == "pong" and e["data"] == "keepalive")
        code, out, err = await self.finish(proc)
        self.assertEqual(code, 0, err)
        self.assertIn("Certificate SHA-256: ", out)
        self.assertIn(f"CALL  room_id={ROOM_A}", out)
        self.assertIn(f"END   room_id={ROOM_A}  reason=rejected (106)", out)
        self.assertIn(f"CALL  room_id={ROOM_B}", out)
        self.assertIn("Calls seen: 2, different room_id: 2", out)
        self.assertIn('entry="Famiglia Rossi"', out)
        self.assertIn('Entries seen: "Famiglia Rossi" x1, "Famiglia Bianchi" x1', out)
        self.assertIn("Result: OK", out)
        self.assertNotIn(TOKEN, out + err)
        closed = await self.server.wait_event(lambda e: e["event"] == "closed")
        self.assertEqual(closed["code"], 1000)

    @staticmethod
    def log_search(event: dict[str, object]) -> bool:
        return event["event"] == "http" and str(event.get("path", "")).startswith(
            "/api/v1/developer/system/logs")

    @staticmethod
    def webhook_post(event: dict[str, object]) -> bool:
        return event["event"] == "http" and event["method"] == "POST" and event["path"] == \
            watch_calls.WEBHOOK_PATH

    async def test_webhook_session(self) -> None:
        proc = await self.spawn("--duration", "10", "--webhook", "0", token=WEBHOOK_TOKEN)
        posted = await self.server.wait_event(self.webhook_post, timeout=10)
        body = posted["body"]
        assert isinstance(body, dict)
        self.assertEqual(body["name"], "watch-calls test")
        self.assertIn("access.doorbell.incoming", body["events"])
        self.assertTrue(str(body["endpoint"]).startswith("http://127.0.0.1:"))
        await asyncio.sleep(0.5)
        # a notified call with its webhook
        await self.server.log_call("Famiglia Rossi")
        mark = len(self.server.events)
        await self.server.broadcast(ring_message(ROOM_A, "r1"))
        await self.server.fire_webhook("access.doorbell.incoming", {"door_name": "Portone"})
        sent = await self.server.wait_event(lambda e: e["event"] == "webhook_sent", start=mark, timeout=10)
        self.assertEqual(sent["status"], 200)
        await asyncio.sleep(1.5)
        # an entry that rings only Intercom Viewers: no notification, only the webhook
        await self.server.log_call("Famiglia Bianchi")
        mark = len(self.server.events)
        await self.server.fire_webhook("access.doorbell.incoming", {"directory_name": "Famiglia Bianchi"})
        await self.server.wait_event(lambda e: e["event"] == "webhook_sent", start=mark, timeout=10)
        code, out, err = await self.finish(proc)
        self.assertEqual(code, 0, err)
        self.assertIn("Temporary webhook registered on the console", out)
        self.assertEqual(out.count("WEBHOOK access.doorbell.incoming"), 2)
        self.assertIn("doorbell webhook +", out)
        self.assertIn('entry="Famiglia Rossi"', out)
        self.assertIn("doorbell webhook without a notification", out)
        self.assertIn('entry="Famiglia Bianchi"', out)
        self.assertIn("the webhook payload contains the entry name", out)
        self.assertIn("Notified calls with a doorbell webhook: 1 of 1", out)
        self.assertIn("Webhook result: Webhooks arrive also for calls without a notification", out)
        self.assertIn("Temporary webhook removed from the console", out)
        self.assertNotIn(WEBHOOK_TOKEN, out + err)
        await self.server.wait_event(
            lambda e: e["event"] == "http" and e["method"] == "DELETE"
            and e["path"] == watch_calls.WEBHOOK_PATH + "/hook-1")

    async def test_webhook_without_permission(self) -> None:
        proc = await self.spawn("--duration", "2", "--webhook", "0")
        code, out, err = await self.finish(proc)
        self.assertEqual(code, 0, err)
        self.assertIn("view:webhook and edit:webhook", err)
        self.assertNotIn("--- Webhooks ---", out)

    async def test_ctrl_c_prints_summary(self) -> None:
        proc = await self.spawn()
        await self.server.wait_event(lambda e: e["event"] == "connected", timeout=10)
        await self.server.log_call("Famiglia Rossi")
        await self.server.broadcast(ring_message(ROOM_A, "r1"))
        await self.server.wait_event(self.log_search, timeout=10)
        await asyncio.sleep(0.5)
        proc.send_signal(signal.SIGINT)
        code, out, err = await self.finish(proc)
        self.assertEqual(code, 0, err)
        self.assertIn("Only one call seen", out)
        self.assertIn('entry="Famiglia Rossi"', out)

    async def test_token_without_system_log(self) -> None:
        proc = await self.spawn("--duration", "3", token=WS_ONLY)
        await self.server.wait_event(lambda e: e["event"] == "connected", timeout=10)
        await self.server.log_call("Famiglia Rossi")
        await self.server.broadcast(ring_message(ROOM_A, "r1"))
        code, out, err = await self.finish(proc)
        self.assertEqual(code, 0, err)
        self.assertIn("add the view:system_log permission", out)
        self.assertNotIn('entry="', out)

    async def test_italian_session(self) -> None:
        proc = await self.spawn("--duration", "3", "--lang", "it")
        await self.server.wait_event(lambda e: e["event"] == "connected", timeout=10)
        await self.server.log_call("Rossi")
        mark = len(self.server.events)
        await self.server.broadcast(ring_message(ROOM_A, "r1"))
        await self.server.wait_event(self.log_search, start=mark, timeout=10)
        await asyncio.sleep(0.3)
        await self.server.log_call("Bianchi")
        await self.server.broadcast(ring_message(ROOM_B, "r2"))
        code, out, err = await self.finish(proc)
        self.assertEqual(code, 0, err)
        self.assertIn('Voci viste: "Rossi" x1, "Bianchi" x1', out)
        self.assertIn("Certificato SHA-256: ", out)
        self.assertIn("Collegato.", out)
        self.assertIn("Si ferma da solo tra 3 s.", out)
        self.assertIn("Chiamate viste: 2, room_id diversi: 2", out)
        # an Italian computer gets Italian without --lang
        env = {**os.environ, "UNIFI_ACCESS_TOKEN": "wrong", "LC_ALL": "it_IT.UTF-8"}
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-I", str(SCRIPT), f"127.0.0.1:{self.server.port}",
            "--duration", "1", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        code, _, err = await self.finish(proc)
        self.assertEqual(code, 2)
        self.assertIn("il token è sbagliato", err)

    async def test_wrong_token(self) -> None:
        proc = await self.spawn("--duration", "2", token="wrong")
        code, out, err = await self.finish(proc)
        self.assertEqual(code, 2)
        self.assertIn("view:device", err)
        self.assertNotIn("wrong", out)

    async def test_fingerprint_enforced(self) -> None:
        proc = await self.spawn("--duration", "2", "--fingerprint", "00" * 32)
        code, _, err = await self.finish(proc)
        self.assertEqual(code, 1)
        self.assertIn("does not match", err)
        proc = await self.spawn("--duration", "1", "--fingerprint", self.cert.fingerprint)
        code, out, err = await self.finish(proc)
        self.assertEqual(code, 0, err)
        self.assertIn("No calls seen", out)

    async def test_server_closes(self) -> None:
        proc = await self.spawn()
        await self.server.wait_event(lambda e: e["event"] == "connected", timeout=10)
        await self.server.send(cmd="close", code=1001, reason="going away")
        code, out, err = await self.finish(proc)
        self.assertEqual(code, 1)
        self.assertIn("1001", err)
        self.assertIn("=== Summary ===", out)

    async def test_unreachable(self) -> None:
        port = self.server.port
        await self.server.stop()
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-I", str(SCRIPT), f"127.0.0.1:{port}", "--duration", "1",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            env={**os.environ, "UNIFI_ACCESS_TOKEN": TOKEN, "LC_ALL": "C.UTF-8"},
        )
        code, _, err = await self.finish(proc)
        self.assertEqual(code, 1)
        self.assertIn("Cannot connect", err)


if __name__ == "__main__":
    unittest.main()
