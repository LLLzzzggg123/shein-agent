import json
import os
import unittest
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Lock, Thread
from time import monotonic, sleep
from unittest.mock import patch

from audit_agent.io.usage_report import UsageMeter
from audit_agent.tools.key_pool import KeyPool, configured_pool
from audit_agent.tools.qwen_client import QwenClient
from scripts.verify_live import main as verify_live
from audit_product.tests.support import enter


KEYS = ("one-test-key", "two-test-key", "three-test-key")
REPLY = {"choices": [{"message": {"content": "OK"}}], "usage": {"total_tokens": 2}}


class MockGateway:
    def __init__(self, respond):
        self.respond = respond
        self.active, self.peak, self.calls = Counter(), Counter(), Counter()
        self.lock = Lock()
        self.six_active = Event()

    @contextmanager
    def serve(self):
        with ThreadingHTTPServer(("127.0.0.1", 0), self.handler()) as server:
            thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
            thread.start()
            try:
                yield f"http://127.0.0.1:{server.server_port}"
            finally:
                server.shutdown()
                thread.join()

    def handler(self):
        gateway = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                key = self.headers["Authorization"].removeprefix("Bearer ")
                with gateway.lock:
                    gateway.calls[key] += 1
                    gateway.active[key] += 1
                    gateway.peak[key] = max(gateway.peak[key], gateway.active[key])
                    if sum(gateway.active.values()) == 6:
                        gateway.six_active.set()
                try:
                    status, reply = gateway.respond(key)
                finally:
                    with gateway.lock:
                        gateway.active[key] -= 1
                body = json.dumps(reply).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        return Handler


class KeyPoolTest(unittest.TestCase):
    def setUp(self):
        home = Path(enter(self, TemporaryDirectory()))
        enter(self, patch.multiple("audit_agent.tools.key_pool", _pool=KeyPool(), _source=None))
        enter(self, patch.dict(os.environ, {
            "HOME": str(home), "O2_KEY_CONCURRENCY": "2", "O2_KEY_QUEUE_TIMEOUT": "3",
        }, clear=True))
        self.path = home / ".o2_keypool.env"
        self.events = []

    def write_keys(self, *keys):
        self.path.write_text("".join(f"OPENAI_API_KEY_{i}='{key}'\n" for i, key in enumerate(keys, 1))
                             + "# OPENAI_API_KEY_8=待填写\n", encoding="utf-8")

    def client(self, gateway):
        base = enter(self, gateway.serve())
        os.environ["OPENAI_BASE_URL"] = base
        return QwenClient("", self.events, key_pool=configured_pool())

    def chat(self, client):
        return client.chat("ping", model="mock", uid="unit", stage="audit", timeout=5)

    def test_ten_calls_share_three_keys_and_queue_when_all_are_busy(self):
        release = Event()

        def respond(_):
            release.wait(5)
            return 200, REPLY

        self.write_keys(*KEYS)
        gateway = MockGateway(respond)
        client = self.client(gateway)
        with ThreadPoolExecutor(max_workers=10) as executor:
            calls = [executor.submit(self.chat, client) for _ in range(10)]
            try:
                self.assertTrue(gateway.six_active.wait(3))
                deadline = monotonic() + 1
                while client.key_pool.snapshot().waiting < 4 and monotonic() < deadline:
                    sleep(0.005)
                self.assertEqual(client.key_pool.snapshot().waiting, 4)
                self.assertEqual([slot.in_flight for slot in client.key_pool.snapshot().slots[:3]], [2, 2, 2])
            finally:
                release.set()
            self.assertEqual([call.result() for call in calls], ["OK"] * 10)
        self.assertEqual(gateway.peak, dict.fromkeys(KEYS, 2))
        self.assertEqual(sum(gateway.calls.values()), 10)
        self.assertEqual(client.key_pool.snapshot().waiting, 0)

    def test_429_cools_only_that_key_and_preserves_attempt_usage(self):
        self.write_keys(*KEYS)
        gateway = MockGateway(lambda key: (429, {"message": key}) if key == KEYS[0] else (200, REPLY))
        client = self.client(gateway)
        for _ in range(5):
            self.assertEqual(self.chat(client), "OK")
        slots = client.key_pool.snapshot().slots
        self.assertEqual(gateway.calls, {KEYS[0]: 1, KEYS[1]: 3, KEYS[2]: 2})
        self.assertEqual(slots[0].http_429s, 1)
        self.assertGreater(slots[0].cooldown_seconds, 0)
        usage = UsageMeter()
        usage.record_events(self.events)
        self.assertEqual(usage.records[0]["key_slot"], {"number": 1, "mask": "one…"})
        self.assertEqual(usage.summary()["error_calls"][0]["error"], "http_429")
        for key in KEYS:
            self.assertNotIn(key, json.dumps(self.events))

    def test_structured_rate_limit_error_retries_and_cooldown_expires(self):
        self.write_keys(*KEYS[:2])

        def respond(key):
            if key == KEYS[0]:
                return 200, {"code": "Throttling.RateQuota", "message": key}
            return 200, REPLY

        client = self.client(MockGateway(respond))
        now = monotonic()
        with patch("audit_agent.tools.key_pool.monotonic", return_value=now) as clock:
            self.assertEqual(self.chat(client), "OK")
            self.assertEqual(client.key_pool.snapshot().slots[0].cooldown_seconds, 2)
            self.assertEqual(self.events[0]["error"], "rate_limited")
            clock.return_value += 2
            self.assertEqual(self.chat(client), "OK")
            self.assertEqual(client.key_pool.snapshot().slots[0].cooldown_seconds, 4)

    def test_invalid_keys_fail_with_a_plain_message(self):
        self.write_keys(*KEYS)
        client = self.client(MockGateway(lambda key: (401, {"message": "PRIVATE: " + key})))
        with self.assertRaisesRegex(RuntimeError, "密钥均未通过验证") as raised:
            self.chat(client)
        self.assertEqual([event["key_slot"]["number"] for event in self.events], [1, 2, 3])
        self.assertNotIn("PRIVATE", str(raised.exception) + json.dumps(self.events))
        for key in KEYS:
            self.assertNotIn(key, str(raised.exception) + json.dumps(self.events))

    def test_auth_failure_quarantines_slot_until_reload(self):
        self.write_keys(*KEYS)
        gateway = MockGateway(lambda key: (401, {"message": key}) if key == KEYS[0] else (200, REPLY))
        client = self.client(gateway)
        self.assertEqual(self.chat(client), "OK")
        self.assertEqual(gateway.calls[KEYS[0]], 1)
        self.assertIsNone(client.key_pool.snapshot().slots[0].mask)
        self.assertEqual(self.chat(client), "OK")
        self.assertEqual(gateway.calls[KEYS[0]], 1)
        self.assertGreaterEqual(gateway.calls[KEYS[1]] + gateway.calls[KEYS[2]], 2)

    def test_model_permission_error_keeps_slot_available_for_other_calls(self):
        self.write_keys(*KEYS[:2])
        deny_first = True

        def respond(key):
            if deny_first and key == KEYS[0]:
                return 403, {"message": "fixture model permission"}
            return 200, REPLY

        gateway = MockGateway(respond)
        client = self.client(gateway)
        self.assertEqual(client.chat("ping", model="mock-ocr", uid="ocr", stage="audit"), "OK")
        self.assertEqual([event["key_slot"]["number"] for event in self.events], [1, 2])
        self.assertIsNotNone(client.key_pool.snapshot().slots[0].mask)

        deny_first = False
        self.assertEqual(client.chat("ping", model="mock-flash", uid="flash", stage="audit"), "OK")
        self.assertEqual(self.events[-1]["key_slot"]["number"], 1)

    def test_missing_pool_uses_legacy_key_without_rotation_or_cooldown(self):
        os.environ.update(OPENAI_API_KEY=KEYS[0], O2_KEYPOOL_ENABLED="1")
        gateway = MockGateway(lambda _: (429, {"message": "private"}))
        client = self.client(gateway)
        for _ in range(2):
            with self.assertRaisesRegex(RuntimeError, "^http_429$"):
                self.chat(client)
        status = client.key_pool.snapshot()
        self.assertEqual(status.mode, "legacy")
        self.assertEqual(status.slots[0].cooldown_seconds, 0)
        self.assertEqual(gateway.calls, {KEYS[0]: 2})

    def test_reload_after_removing_pool_uses_the_legacy_file(self):
        os.environ["O2_KEYPOOL_ENABLED"] = "1"
        self.path.with_name(".o2_live.env").write_text(f"OPENAI_API_KEY={KEYS[1]}\n", encoding="utf-8")
        self.write_keys(KEYS[0])
        gateway = MockGateway(lambda _: (200, REPLY))
        client = self.client(gateway)
        self.assertEqual(self.chat(client), "OK")
        self.path.unlink()
        configured_pool(reload=True)
        self.assertEqual(self.chat(client), "OK")
        self.assertEqual(client.key_pool.snapshot().mode, "legacy")
        self.assertEqual(gateway.calls, {KEYS[0]: 1, KEYS[1]: 1})

    def test_custom_credential_paths_refresh_single_key_and_pool(self):
        folder = self.path.parent / "config with spaces"
        folder.mkdir()
        first = folder / "first.env"
        second = folder / "second.env"
        pool_path = folder / "pool.env"
        first.write_text(f"OPENAI_API_KEY={KEYS[0]}\n", encoding="utf-8")
        second.write_text(f"OPENAI_API_KEY={KEYS[1]}\n", encoding="utf-8")
        os.environ.update(O2_KEYPOOL_ENABLED="1", O2_KEYPOOL_FILE=str(pool_path), O2_LIVE_ENV=str(first))
        pool = configured_pool()
        self.assertEqual(pool.snapshot().mode, "legacy")
        self.assertEqual(pool.snapshot().slots[0].mask, "one…")

        os.environ["O2_LIVE_ENV"] = str(second)
        self.assertIs(configured_pool(), pool)
        self.assertEqual(pool.snapshot().slots[0].mask, "two…")

        pool_path.write_text(f"OPENAI_API_KEY_1={KEYS[2]}\n", encoding="utf-8")
        self.assertIs(configured_pool(reload=True), pool)
        self.assertEqual(pool.snapshot().mode, "pool")
        self.assertEqual(pool.snapshot().slots[0].mask, "thr…")

    def test_wait_timeout_has_no_http_attempt_and_reload_keeps_counters(self):
        self.write_keys(KEYS[0])
        os.environ["O2_KEY_QUEUE_TIMEOUT"] = "0.02"
        client = self.client(MockGateway(lambda _: (429, {})))
        with self.assertRaisesRegex(RuntimeError, "请求限制"):
            self.chat(client)
        with self.assertRaisesRegex(RuntimeError, "等待空闲名额超时"):
            self.chat(client)
        self.assertEqual(self.events[-1].get("kind"), None)
        self.assertEqual(client.key_pool.snapshot().waiting, 0)
        self.write_keys(*KEYS[:2])
        self.assertIs(configured_pool(reload=True), client.key_pool)
        slots = client.key_pool.snapshot().slots
        self.assertEqual((slots[0].calls, slots[0].http_429s, slots[1].calls), (1, 1, 0))
        self.assertGreater(slots[0].cooldown_seconds, 0)
        self.assertEqual(slots[-1].number, 8)
        self.assertIsNone(slots[-1].mask)

    def test_new_slot_unblocks_a_queued_call_on_reload(self):
        self.write_keys(KEYS[0])
        os.environ["O2_KEY_CONCURRENCY"] = "1"
        running, release = Event(), Event()

        def respond(key):
            if key == KEYS[0]:
                running.set()
                release.wait(5)
            return 200, REPLY

        client = self.client(MockGateway(respond))
        with ThreadPoolExecutor(max_workers=2) as executor:
            first = executor.submit(self.chat, client)
            try:
                self.assertTrue(running.wait(2))
                second = executor.submit(self.chat, client)
                deadline = monotonic() + 1
                while not client.key_pool.snapshot().waiting and monotonic() < deadline:
                    sleep(0.005)
                self.assertEqual(client.key_pool.snapshot().waiting, 1)
                self.write_keys(*KEYS[:2])
                configured_pool(reload=True)
                self.assertEqual(second.result(timeout=1), "OK")
                self.assertFalse(first.done())
            finally:
                release.set()
            self.assertEqual(first.result(), "OK")

    def test_invalid_reload_preserves_previous_slots(self):
        self.write_keys(*KEYS[:2])
        pool = configured_pool()
        self.write_keys(KEYS[2], KEYS[2])
        configured_pool(reload=True)
        status = pool.snapshot()
        self.assertIsNotNone(status.config_error)
        self.assertEqual([slot.mask for slot in status.slots[:3]], ["one…", "two…", None])

    def test_pool_check_keeps_probing_after_failed_slot(self):
        self.write_keys(*KEYS[:2])
        gateway = MockGateway(lambda key: (403, {"message": key}) if key == KEYS[0] else (200, REPLY))
        self.client(gateway)
        with redirect_stdout(StringIO()) as output:
            self.assertEqual(verify_live(["--pool-check"]), 1)
        lines = output.getvalue().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertIn("权限拒绝", lines[0])
        self.assertIn("权限通过", lines[1])
        self.assertEqual(gateway.calls, {KEYS[0]: 1, KEYS[1]: 1})
        self.assertTrue(all(key not in output.getvalue() for key in KEYS))

    def test_explicit_empty_legacy_key_keeps_demo_mode_with_pool_file(self):
        self.write_keys(*KEYS)
        os.environ.update(OPENAI_API_KEY="", O2_KEYPOOL_ENABLED="1")
        self.assertFalse(configured_pool().available())
        self.assertEqual(configured_pool().snapshot().mode, "demo")
