#!/usr/bin/env python3
"""
Tests für GenLogs/source/vl_logging.py (VictoriaLogsHandler).

Nur Standardbibliothek. Startet einen lokalen HTTP-Server als Fake-VictoriaLogs.

Ausführen:
    python3 tests/test_vl_logging.py -v
    python3 -m unittest discover -s tests -v
"""

import json
import logging
import os
import sys
import threading
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "source"))
from vl_logging import VictoriaLogsHandler  # noqa: E402


class _FakeVL(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self.server.requests.append({
            "path": self.path,
            "content_type": self.headers.get("Content-Type"),
            "lines": [json.loads(l) for l in body.decode("utf-8").splitlines() if l],
        })
        self.server.got.set()
        self.send_response(200)
        self.end_headers()

    def log_message(self, *args):
        pass


class VictoriaLogsHandlerTest(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeVL)
        self.server.requests = []
        self.server.got = threading.Event()
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.handlers = []

        self.logger = logging.getLogger(f"test.{self.id()}")
        self.logger.setLevel(logging.DEBUG)
        self.logger.propagate = False

    def tearDown(self):
        for h in self.handlers:
            self.logger.removeHandler(h)
            h.close()
        self.server.shutdown()
        self.server.server_close()

    def _handler(self, url=None, **kw):
        kw.setdefault("flush_interval", 60)   # Versand nur explizit per flush()
        h = VictoriaLogsHandler(url or self.url, **kw)
        self.logger.addHandler(h)
        self.handlers.append(h)
        return h

    def _all_lines(self):
        return [l for r in self.server.requests for l in r["lines"]]

    # -- Tests ---------------------------------------------------------------
    def test_endpoint_and_content_type(self):
        h = self._handler(stream_fields=("app", "host"))
        self.logger.info("hallo")
        h.flush()
        req = self.server.requests[0]
        parsed = urllib.parse.urlparse(req["path"])
        self.assertEqual(parsed.path, "/insert/jsonline")
        self.assertEqual(urllib.parse.parse_qs(parsed.query)["_stream_fields"], ["app,host"])
        self.assertEqual(req["content_type"], "application/stream+json")

    def test_record_fields_and_extra(self):
        h = self._handler(extra_fields={"app": "test-app"})
        self.logger.warning("Bestellung %s", 4711, extra={"order_id": 4711, "kunde": "K-17"})
        h.flush()
        (d,) = self._all_lines()
        self.assertEqual(d["_msg"], "Bestellung 4711")
        self.assertEqual(d["level"], "warning")
        self.assertEqual(d["logger"], self.logger.name)
        self.assertEqual(d["app"], "test-app")
        self.assertIn("host", d)
        self.assertEqual(d["order_id"], 4711)
        self.assertEqual(d["kunde"], "K-17")
        self.assertTrue(d["_time"].endswith("+00:00"))
        # Standard-Attribute des LogRecord dürfen nicht durchsickern
        for k in ("args", "msg", "levelno", "exc_text", "created"):
            self.assertNotIn(k, d)

    def test_exception_is_included(self):
        h = self._handler()
        try:
            1 / 0
        except ZeroDivisionError:
            self.logger.exception("Rechenfehler")
        h.flush()
        (d,) = self._all_lines()
        self.assertEqual(d["level"], "error")
        self.assertIn("ZeroDivisionError", d["exception"])

    def test_non_json_values_are_stringified(self):
        h = self._handler()
        self.logger.info("obj", extra={"obj": object()})
        h.flush()
        (d,) = self._all_lines()
        self.assertIsInstance(d["obj"], str)

    def test_batch_size_triggers_background_send(self):
        self._handler(batch_size=3)
        for i in range(3):
            self.logger.info("msg %d", i)
        self.assertTrue(self.server.got.wait(5), "Hintergrund-Thread hat nicht gesendet")
        self.assertEqual([d["_msg"] for d in self._all_lines()], ["msg 0", "msg 1", "msg 2"])

    def test_max_buffer_drops_oldest(self):
        h = self._handler(max_buffer=3, batch_size=1000)
        for i in range(5):
            self.logger.info("msg %d", i)
        h.flush()
        self.assertEqual([d["_msg"] for d in self._all_lines()], ["msg 2", "msg 3", "msg 4"])

    def test_unreachable_server_keeps_buffer(self):
        # Port eines geschlossenen Servers -> Verbindungsfehler
        dead = ThreadingHTTPServer(("127.0.0.1", 0), _FakeVL)
        dead_url = f"http://127.0.0.1:{dead.server_port}"
        dead.server_close()

        h = self._handler(url=dead_url, timeout=1)
        self.logger.info("gepuffert")
        h.flush()
        self.assertEqual(len(h._buf), 1)

        # Nach Umstellen auf erreichbaren Server wird der Puffer zugestellt
        h.endpoint = h.endpoint.replace(dead_url, self.url)
        h.flush()
        self.assertEqual(h._buf, [])
        self.assertEqual([d["_msg"] for d in self._all_lines()], ["gepuffert"])

    def test_close_flushes_remaining(self):
        h = self._handler()
        self.logger.info("letzte Nachricht")
        self.logger.removeHandler(h)
        self.handlers.remove(h)
        h.close()
        self.assertFalse(h._thread.is_alive())
        self.assertEqual([d["_msg"] for d in self._all_lines()], ["letzte Nachricht"])


if __name__ == "__main__":
    unittest.main()
