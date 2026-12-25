from __future__ import annotations

import http.client
import json
import tempfile
import threading
import time
import unittest
from datetime import timedelta
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import scrapers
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


def _entry(offset: int, meal: str = "ogle", item: str = "Mercimek Çorbası") -> dict:
    day = (scrapers.today_tr() + timedelta(days=offset)).isoformat()
    return {"date": day, "meal": meal, "items": [item], "notes": [], "calories": None}


class SourceHealthTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        data_dir = Path(self.tmp.name)
        self.state_file = data_dir / "state.json"
        self.sources = {
            sid: {"name": sid, "url": "https://example.invalid", "meal_labels": {}, "scrape": mock.Mock()}
            for sid in ("kyk", "hastane")
        }
        for patcher in (
            mock.patch.object(server, "DATA_DIR", data_dir),
            mock.patch.object(server, "STATE_FILE", self.state_file),
            mock.patch.object(server, "SOURCES", self.sources),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(self.tmp.cleanup)

    def _request(self, up, method: str, path: str):
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(up))
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=5)
            conn.request(method, path)
            r = conn.getresponse()
            result = r.status, r.read(), r.headers
            conn.close()
            return result
        finally:
            httpd.shutdown()
            httpd.server_close()
            t.join(timeout=2)

    def test_readyz_exposes_source_state_and_fails_only_when_all_stale(self) -> None:
        up = server.Updater()
        status, _, _ = self._request(up, "GET", "/readyz")
        self.assertEqual(status, 503)

        self.sources["kyk"]["scrape"].return_value = [_entry(0)]
        self.sources["hastane"]["scrape"].side_effect = RuntimeError("secret /etc/foo http://10.0.0.1")
        up.run_source("kyk")
        up.run_source("hastane")

        status, body, headers = self._request(up, "GET", "/readyz")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get_all("Cache-Control"), ["no-store"])
        for leak in (b"secret", b"/etc", b"10.0.0.1"):
            self.assertNotIn(leak, body)
        data = json.loads(body)
        self.assertTrue(data["ok"])
        self.assertFalse(data["sources"]["kyk"]["stale"])
        self.assertIsNone(data["sources"]["kyk"]["last_error"])
        self.assertIsNotNone(data["sources"]["kyk"]["last_success"])
        self.assertTrue(data["sources"]["hastane"]["stale"])
        self.assertEqual(data["sources"]["hastane"]["last_error"], "RuntimeError")

        later = time.time() + server.STALE_AFTER + 60
        with mock.patch.object(server.time, "time", return_value=later):
            status, body, _ = self._request(up, "GET", "/readyz")
            self.assertEqual(status, 503)
            self.assertFalse(json.loads(body)["ok"])
            status, body, _ = self._request(up, "HEAD", "/readyz")
            self.assertEqual((status, body), (503, b""))
            # Canlılık yanıtı değişmez: kaynak hatası konteyneri yeniden başlatmamalı.
            status, body, _ = self._request(up, "GET", "/healthz")
            self.assertEqual((status, json.loads(body)), (200, {"ok": True}))

    def test_failed_hospital_file_keeps_known_days_and_backs_off(self) -> None:
        self.sources["hastane"]["scrape"] = scrapers.scrape_hastane
        index = b'<a href="/a.docx">a</a><a href="/b.docx">b</a>'
        files = {"a.docx": [_entry(1)], "b.docx": [_entry(2)]}

        def fake_fetch(url: str, cookies=None, allowed_hosts=None) -> bytes:
            return index if url == scrapers.HASTANE_URL else url.rsplit("/", 1)[1].encode()

        def fake_parse(data: bytes) -> list[dict]:
            found = files[data.decode()]
            if found is None:
                raise scrapers.ScrapeError("bozuk dosya")
            return found

        with (
            mock.patch.object(scrapers, "fetch", side_effect=fake_fetch),
            mock.patch.object(scrapers, "parse_hastane_docx", side_effect=fake_parse),
            mock.patch.object(server, "RETRY_INTERVAL", 3600.0),
            mock.patch.object(server, "UPDATE_INTERVAL", 3 * 3600.0),
        ):
            up = server.Updater()
            self.assertTrue(up.run_source("hastane"))
            st = up.state["hastane"]
            self.assertFalse(st["partial"])

            files["a.docx"] = [_entry(1, item="Yayla Çorbası")]
            files["b.docx"] = None
            delays = []
            for _ in range(3):
                self.assertTrue(up.run_source("hastane"))
                delays.append(round(st["next_run"] - st["last_attempt"]))
            self.assertEqual(delays, [3600, 7200, 3 * 3600])
            self.assertTrue(st["partial"])
            self.assertEqual(st["entries"], [_entry(1, item="Yayla Çorbası"), _entry(2)])
            self.assertTrue(json.loads(up.api_bytes)["sources"][1]["partial"])

            files["b.docx"] = [_entry(3)]
            up.run_source("hastane")
            self.assertFalse(st["partial"])
            self.assertIsNone(st["last_error"])
            self.assertEqual(st["entries"], [_entry(1, item="Yayla Çorbası"), _entry(3)])

            files["b.docx"] = None
            up.run_source("hastane")
            self.assertEqual(round(st["next_run"] - st["last_attempt"]), 3600)

    def test_empty_kyk_meal_keeps_cache_written_by_old_version(self) -> None:
        # Önceki sürümün state.json biçimi: "partial" alanları yok. Çok eski günler birikmemeli.
        breakfast, ancient = _entry(1, "kahvalti"), _entry(-200, "kahvalti")
        old_dinner = _entry(1, "aksam", "Eski Çorba")
        self.state_file.write_text(json.dumps({"kyk": {
            "entries": [ancient, breakfast, old_dinner], "next_run": 0, "ok": True,
            "last_attempt": time.time(), "last_success": time.time(), "last_error": None,
        }}), encoding="utf-8")
        self.sources["kyk"]["scrape"] = scrapers.scrape_kyk
        dinner = _entry(2, "aksam", "Yeni Çorba")

        with (
            mock.patch.object(scrapers, "fetch", return_value=b""),
            mock.patch.object(scrapers, "parse_kyk", side_effect=lambda page, meal: [dinner] if meal == "aksam" else []),
        ):
            up = server.Updater()
            self.assertTrue(up.run_source("kyk"))

        st = up.state["kyk"]
        self.assertTrue(st["partial"])
        self.assertEqual(st["entries"], [breakfast, dinner])


if __name__ == "__main__":
    unittest.main()
