from __future__ import annotations

import http.client
import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import server


class ServerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name)
        self.state_file = self.data_dir / "state.json"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_updater_hides_raw_error_and_preserves_cache(self) -> None:
        sample = [{"date": "2026-11-23", "meal": "ogle", "items": ["Mercimek Çorbası"], "notes": [], "calories": None}]
        fake_sources = {
            "cu": {"name": "CÜ", "url": "https://www.cumhuriyet.edu.tr", "meal_labels": {}, "scrape": lambda: sample},
        }
        with (
            mock.patch.object(server, "DATA_DIR", self.data_dir),
            mock.patch.object(server, "STATE_FILE", self.state_file),
            mock.patch.object(server, "SOURCES", fake_sources),
        ):
            up = server.Updater()
            self.assertTrue(up.run_source("cu"))
            self.assertTrue(self.state_file.exists())

            fake_sources["cu"]["scrape"] = mock.Mock(side_effect=RuntimeError("internal secret path /etc/foo"))
            self.assertFalse(up.run_source("cu"))

            payload = json.loads(up.api_bytes.decode("utf-8"))
            src = payload["sources"][0]
            self.assertFalse(src["ok"])
            self.assertEqual(src["entries"], sample)
            self.assertNotIn("error", src)

    def test_http_endpoints_headers_and_head(self) -> None:
        with (
            mock.patch.object(server, "DATA_DIR", self.data_dir),
            mock.patch.object(server, "STATE_FILE", self.state_file),
        ):
            up = server.Updater()
            httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(up))
            port = httpd.server_address[1]
            t = threading.Thread(target=httpd.serve_forever, daemon=True)
            t.start()
            try:
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)

                conn.request("GET", "/healthz")
                r = conn.getresponse()
                body = r.read()
                self.assertEqual(r.status, 200)
                self.assertEqual(json.loads(body), {"ok": True})
                self.assertEqual(r.getheader("X-Content-Type-Options"), "nosniff")
                self.assertEqual(r.getheader("X-Frame-Options"), "DENY")
                self.assertEqual(r.getheader("Referrer-Policy"), "strict-origin-when-cross-origin")

                conn.request("HEAD", "/healthz")
                r = conn.getresponse()
                self.assertEqual(r.read(), b"")
                self.assertEqual(r.status, 200)
                self.assertEqual(r.getheader("Content-Type"), "application/json")
                self.assertEqual(r.getheader("Content-Length"), str(len(b'{"ok":true}')))
                self.assertEqual(r.getheader("Cache-Control"), "no-store")

                conn.request("HEAD", "/api/menus.json")
                r = conn.getresponse()
                self.assertEqual(r.read(), b"")
                self.assertEqual(r.status, 200)
                self.assertEqual(r.getheader("Content-Type"), "application/json; charset=utf-8")
                self.assertEqual(r.getheader("Content-Length"), str(len(up.api_bytes)))
                self.assertEqual(r.getheader("Cache-Control"), "no-cache")

                conn.request("GET", "/api/menus.json")
                r = conn.getresponse()
                data = json.loads(r.read().decode("utf-8"))
                self.assertEqual(r.status, 200)
                self.assertIn("sources", data)
                for src in data["sources"]:
                    self.assertNotIn("error", src)

                conn.close()
            finally:
                httpd.shutdown()
                httpd.server_close()
                t.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
