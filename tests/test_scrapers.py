from __future__ import annotations

import io
import unittest
import zipfile
from datetime import date
from unittest import mock

import scrapers


def _make_docx(document_xml: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", document_xml.encode("utf-8"))
    return buf.getvalue()


def _menu_docx(*rows: tuple[str, ...]) -> bytes:
    cell = "<w:tc><w:p><w:r><w:t>{}</w:t></w:r></w:p></w:tc>"
    body = "".join("<w:tr>" + "".join(cell.format(c) for c in row) + "</w:tr>" for row in rows)
    ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    return _make_docx(f'<w:document xmlns:w="{ns}"><w:body><w:tbl>{body}</w:tbl></w:body></w:document>')


_HEADER = ("TARİH", "HASTA - PERSONEL ÖĞLE YEMEĞİ", "PERSONEL AKŞAM YEMEĞİ")


class HelpersTest(unittest.TestCase):
    def test_turkish_case_and_norm_item(self) -> None:
        self.assertEqual(scrapers.tr_lower("IĞDIR İSTANBUL"), "ığdır istanbul")
        self.assertEqual(scrapers.tr_upper("ığdır istanbul"), "IĞDIR İSTANBUL")
        self.assertEqual(scrapers.norm_item("  MERCİMEK   ÇORBASI /  YAYLA  "), "Mercimek Çorbası / Yayla")
        self.assertEqual(scrapers.norm_item("Sivas\xa0Köfte"), "Sivas Köfte")

    def test_validate_url_security(self) -> None:
        scrapers._validate_url("https://hastaneler.cumhuriyet.edu.tr/a.docx", ("cumhuriyet.edu.tr",))
        scrapers._validate_url("https://cumhuriyet.edu.tr/a.docx", ("cumhuriyet.edu.tr",))

        for bad in (
            "file:///etc/passwd",
            "ftp://cumhuriyet.edu.tr/menu.docx",
            "javascript:alert(1)",
            "https://evil-cumhuriyet.edu.tr/menu.docx",
            "http://127.0.0.1:8080/menu.docx",
            "http://169.254.169.254/latest/meta-data/",
        ):
            with self.assertRaises(scrapers.ScrapeError, msg=f"Reddedilmeliydi: {bad}"):
                scrapers._validate_url(bad, ("cumhuriyet.edu.tr",))


class ParseKykTest(unittest.TestCase):
    def test_parse_kyk_standard_and_resilient(self) -> None:
        html_page = """
        <html><body>
          <h3 id="menuTitle">SİVAS KYK YURTLARI MENÜSÜ</h3>
          <div class="card cardStyle">
            <p class="cardDate">23 Kasım 2026 Pazartesi</p>
            <p class="food-main-text">MERCİMEK ÇORBASI <span class="slash-separator">/</span> YAYLA ÇORBASI</p>
            <p class="food-main-text">TAVUK SOTE <span class="food-detail-text">(180 gr)</span></p>
            <p class="food-detail-text">500 ml Su</p>
            <p class="underline">Al Götür Menü</p>
            <!--Kalori-->
            <p class="food-main-text">850-1050 kcal</p>
            <div class="cardFooter">Footer</div>
          </div>
          <div class='shadow cardStyle card'>
            <p class='foo cardDate'>24 Kasım 2026 Salı</p>
            <p data-x="1" class='food-main-text'>SİVAS KÖFTE</p>
            <p class='food-main-text'>900 Kcal</p>
            <p class='food-detail-text'>750 KCAL</p>
            <div class="cardFooter">Footer</div>
          </div>
          <div class="card cardStyle">
            <p class="cardDate">31 Şubat 2026</p>
            <p class="food-main-text">GEÇERSİZ TARİH</p>
          </div>
        </body></html>
        """
        entries = scrapers.parse_kyk(html_page, "aksam")
        self.assertEqual(len(entries), 2)

        self.assertEqual(entries[0]["date"], "2026-11-23")
        self.assertEqual(entries[0]["meal"], "aksam")
        self.assertEqual(entries[0]["items"], ["Mercimek Çorbası / Yayla Çorbası", "TAVUK SOTE (180 gr)"])
        self.assertEqual(entries[0]["notes"], ["500 ml Su"])
        self.assertEqual(entries[0]["calories"], "850-1050 kcal")

        self.assertEqual(entries[1]["date"], "2026-11-24")
        self.assertEqual(entries[1]["items"], ["Sivas Köfte"])
        self.assertEqual(entries[1]["notes"], [])
        self.assertEqual(entries[1]["calories"], "900 Kcal")

    def test_parse_kyk_wrong_city_raises(self) -> None:
        with self.assertRaises(scrapers.ScrapeError):
            scrapers.parse_kyk('<h3 id="menuTitle">Ankara Menüsü</h3>', "kahvalti")


class ScrapeKykTest(unittest.TestCase):
    @staticmethod
    def _page(item: str) -> bytes:
        card = f'<div class="cardStyle"><p class="cardDate">23 Kasım 2026</p><p class="food-main-text">{item}</p></div>'
        return f'<h3 id="menuTitle">SİVAS</h3>{card}'.encode("utf-8")

    def _scrape(self, breakfast: str, dinner: str) -> list[dict]:
        pages = {"false": self._page(breakfast), "true": self._page(dinner)}
        with mock.patch.object(scrapers, "fetch", side_effect=lambda url, cookies=None, **kw: pages[cookies["mealType"]]):
            return scrapers.scrape_kyk()

    def test_one_empty_meal_keeps_the_other(self) -> None:
        entries = self._scrape("", "Tas Kebabı")
        self.assertEqual([(e["meal"], e["items"]) for e in entries], [("aksam", ["Tas Kebabı"])])

    def test_all_meals_empty_is_a_failure(self) -> None:
        with self.assertRaises(scrapers.ScrapeError):
            self._scrape("", "")

    def test_one_failed_request_keeps_the_other_meal(self) -> None:
        for failed, kept in (("kahvalti", "aksam"), ("aksam", "kahvalti")):
            flag = "false" if failed == "kahvalti" else "true"
            error = TimeoutError("zaman aşımı")

            def fake_fetch(url, cookies=None, **kw):
                if cookies["mealType"] == flag:
                    raise error
                return self._page("Tas Kebabı")

            with self.subTest(failed=failed), mock.patch.object(scrapers, "fetch", side_effect=fake_fetch):
                entries = scrapers.scrape_kyk()
                self.assertEqual([e["meal"] for e in entries], [kept])
                self.assertIs(entries.error, error)
                self.assertEqual(entries.meals, frozenset({failed}))

    def test_all_requests_failing_is_a_failure(self) -> None:
        with mock.patch.object(scrapers, "fetch", side_effect=TimeoutError("zaman aşımı")):
            with self.assertRaises(TimeoutError):
                scrapers.scrape_kyk()


class ParseCuTest(unittest.TestCase):
    def test_parse_cu_nested_divs_and_bugun(self) -> None:
        html_page = """
        <div id='ylistTable'>
          <div class="day-card">
            <h4>23.11.2026 Pazartesi</h4>
            <div class="inner-wrap">
              EZOGELİN ÇORBASI<br/>
              <div class="badge">ORMAN KEBABI</div>
              PİRİNÇ PİLAVI<br>
              <small>Alerjen: Gluten</small>
            </div>
          </div>
          <div class="day-card">
            <h4>BUGÜN</h4>
            MERCİMEK ÇORBASI<br>KURU FASULYE
          </div>
          <div class="day-card">
            <h4>31.02.2026</h4>
            BOZUK TARİH
          </div>
        </div>
        """
        with mock.patch.object(scrapers, "today_tr", return_value=date(2026, 11, 24)):
            entries = scrapers.parse_cu(html_page)

        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0]["date"], "2026-11-23")
        self.assertEqual(entries[0]["meal"], "ogle")
        self.assertEqual(entries[0]["items"], ["Ezogelin Çorbası", "Orman Kebabı", "Pirinç Pilavı"])
        self.assertEqual(entries[0]["notes"], ["Alerjen: Gluten"])

        self.assertEqual(entries[1]["date"], "2026-11-24")
        self.assertEqual(entries[1]["items"], ["Mercimek Çorbası", "Kuru Fasulye"])

    def test_parse_cu_missing_table_raises(self) -> None:
        with self.assertRaises(scrapers.ScrapeError):
            scrapers.parse_cu("<html><body>boş</body></html>")


class ParseHastaneTest(unittest.TestCase):
    def test_parse_hastane_docx_valid_and_invalid_date(self) -> None:
        xml = """<?xml version="1.0" encoding="UTF-8"?>
        <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
          <w:body>
            <w:tbl>
              <w:tr>
                <w:tc><w:p><w:r><w:t>TARİH</w:t></w:r></w:p></w:tc>
                <w:tc><w:p><w:r><w:t>ÖĞLE YEMEĞİ</w:t></w:r></w:p></w:tc>
                <w:tc><w:p><w:r><w:t>AKŞAM YEMEĞİ</w:t></w:r></w:p></w:tc>
              </w:tr>
              <w:tr>
                <w:tc><w:p><w:r><w:t>23.11.2026</w:t></w:r></w:p></w:tc>
                <w:tc>
                  <w:p><w:r><w:t>MERCİMEK ÇORBASI</w:t><w:br/><w:t>TAS KEBABI</w:t></w:r></w:p>
                </w:tc>
                <w:tc>
                  <w:p><w:r><w:t>TARHANA</w:t><w:tab/><w:t>ÇORBASI</w:t></w:r></w:p>
                </w:tc>
              </w:tr>
              <w:tr>
                <w:tc><w:p><w:r><w:t>31.02.2026</w:t></w:r></w:p></w:tc>
                <w:tc><w:p><w:r><w:t>GEÇERSİZ</w:t></w:r></w:p></w:tc>
                <w:tc><w:p><w:r><w:t>GEÇERSİZ</w:t></w:r></w:p></w:tc>
              </w:tr>
            </w:tbl>
          </w:body>
        </w:document>
        """
        entries = scrapers.parse_hastane_docx(_make_docx(xml))
        self.assertEqual(len(entries), 2)
        by_meal = {e["meal"]: e for e in entries}
        self.assertEqual(by_meal["ogle"]["date"], "2026-11-23")
        self.assertEqual(by_meal["ogle"]["items"], ["Mercimek Çorbası", "Tas Kebabı"])
        self.assertEqual(by_meal["aksam"]["items"], ["Tarhana Çorbası"])

    def test_parse_hastane_docx_zip_bomb_guard(self) -> None:
        xml = "<w:document xmlns:w='http://schemas.openxmlformats.org/wordprocessingml/2006/main'>" + ("A" * 2048) + "</w:document>"
        docx = _make_docx(xml)
        with mock.patch.object(scrapers, "MAX_DOCX_XML_BYTES", 512):
            with self.assertRaises(scrapers.ScrapeError):
                scrapers.parse_hastane_docx(docx)

    def test_parse_hastane_docx_bad_zip_raises(self) -> None:
        with self.assertRaises(scrapers.ScrapeError):
            scrapers.parse_hastane_docx(b"not a zip")

    def test_scrape_hastane_partial_failure_and_query_string(self) -> None:
        valid_xml = """<?xml version="1.0" encoding="UTF-8"?>
        <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
          <w:body><w:tbl>
            <w:tr>
              <w:tc><w:p><w:r><w:t>TARİH</w:t></w:r></w:p></w:tc>
              <w:tc><w:p><w:r><w:t>ÖĞLE</w:t></w:r></w:p></w:tc>
            </w:tr>
            <w:tr>
              <w:tc><w:p><w:r><w:t>25.11.2026</w:t></w:r></w:p></w:tc>
              <w:tc><w:p><w:r><w:t>YAYLA ÇORBASI</w:t></w:r></w:p></w:tc>
            </w:tr>
          </w:tbl></w:body>
        </w:document>
        """
        index_html = (
            '<a href="https://evil.example.com/bad.docx">dış</a>'
            "<a href='/dosyalar/bozuk.docx'>bozuk</a>"
            '<a href="/dosyalar/kasim.docx?v=2">geçerli</a>'
        ).encode("utf-8")
        good_docx = _make_docx(valid_xml)

        def fake_fetch(url: str, cookies=None, allowed_hosts=None) -> bytes:
            scrapers._validate_url(url, allowed_hosts)
            if url == scrapers.HASTANE_URL:
                return index_html
            if "bozuk.docx" in url:
                return b"corrupt"
            if "kasim.docx?v=2" in url:
                return good_docx
            raise AssertionError(f"Beklenmeyen URL: {url}")

        with mock.patch.object(scrapers, "fetch", side_effect=fake_fetch):
            entries = scrapers.scrape_hastane()

        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["date"], "2026-11-25")
        self.assertEqual(entries[0]["items"], ["Yayla Çorbası"])

    def test_menu_without_readable_days_is_an_error(self) -> None:
        for name, docx in (
            ("tarih biçimi değişmiş", _menu_docx(_HEADER, ("1 Aralık 2026 Salı", "Çorba", "Çorba"))),
            ("sütun eklenmiş", _menu_docx(("GÜN",) + _HEADER, ("Salı", "01.12.2026", "Çorba", "Çorba"))),
        ):
            with self.subTest(name), self.assertRaises(scrapers.ScrapeError):
                scrapers.parse_hastane_docx(docx)

    def test_blank_or_unrelated_document_is_not_an_error(self) -> None:
        for name, docx in (
            ("boş şablon", _menu_docx(_HEADER, ("", "", ""))),
            ("tarihleri yazılı boş liste", _menu_docx(_HEADER, ("01.12.2026", "", ""))),
            ("menü olmayan belge", _menu_docx(("Birim", "Telefon"), ("Mutfak", "Dahili"))),
        ):
            with self.subTest(name):
                self.assertEqual(scrapers.parse_hastane_docx(docx), [])

    def test_scrape_hastane_is_partial_when_a_menu_yields_no_days(self) -> None:
        files = {
            "a.docx": _menu_docx(_HEADER, ("01.12.2026", "Çorba", "Çorba")),
            "b.docx": _menu_docx(_HEADER, ("1 Ocak 2027", "Çorba", "Çorba")),
        }
        index = b'<a href="/a.docx">a</a><a href="/b.docx">b</a>'
        fetch = lambda url, **kw: index if url == scrapers.HASTANE_URL else files[url.rsplit("/", 1)[1]]
        with mock.patch.object(scrapers, "fetch", side_effect=fetch):
            entries = scrapers.scrape_hastane()
            self.assertIsInstance(entries, scrapers.PartialResult)
            self.assertEqual(len(entries), 2)

            files["b.docx"] = _menu_docx(_HEADER)
            self.assertNotIsInstance(scrapers.scrape_hastane(), scrapers.PartialResult)


if __name__ == "__main__":
    unittest.main()
