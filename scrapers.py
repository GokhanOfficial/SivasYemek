"""Sivas yemekhane kaynaklarından menü toplayan kazıyıcılar.

Yalnızca Python standart kütüphanesi kullanılır. Her kazıyıcı şu biçimde
kayıtlardan oluşan bir liste döndürür:

    {"date": "2026-11-23", "meal": "kahvalti" | "ogle" | "aksam",
     "items": ["Mercimek Çorbası", ...], "notes": [...], "calories": "650-850 kcal" | None}
"""

from __future__ import annotations

import html
import io
import logging
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser

log = logging.getLogger("sivas-yemek")

TR_TZ = timezone(timedelta(hours=3), "Europe/Istanbul")  # Türkiye 2016'dan beri sabit UTC+3
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0 Safari/537.36 SivasYemek/1.0"
)
TIMEOUT = 30
MAX_BYTES = 20 * 1024 * 1024
MAX_DOCX_XML_BYTES = 10 * 1024 * 1024
MAX_HASTANE_FILES = 5

KYK_URL = "https://kykyemek.com/"
CU_URL = "https://www.cumhuriyet.edu.tr/yemeklistesi/index.php"
HASTANE_URL = "https://hastaneler.cumhuriyet.edu.tr/index.php?cubid=194"

TR_MONTHS = {
    "ocak": 1, "şubat": 2, "mart": 3, "nisan": 4, "mayıs": 5, "haziran": 6,
    "temmuz": 7, "ağustos": 8, "eylül": 9, "ekim": 10, "kasım": 11, "aralık": 12,
}


class ScrapeError(Exception):
    """Kaynak sayfa beklenen biçimde değilse fırlatılır."""


class PartialResult(list):
    """Kaynağın yalnız bir bölümü alınabildiğinde dönen kayıt listesi.

    `error` başarısız bölümün hatasıdır. `meals` o bölümün öğünleridir; None,
    hangi kayıtların eksik kaldığının bilinemediği anlamına gelir.
    """

    def __init__(self, entries: list[dict], error: Exception, meals: frozenset[str] | None = None) -> None:
        super().__init__(entries)
        self.error = error
        self.meals = meals


# --------------------------------------------------------------------------- yardımcılar

def today_tr() -> date:
    return datetime.now(TR_TZ).date()


def _safe_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _validate_url(url: str, allowed_hosts: tuple[str, ...] | None = None) -> None:
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ScrapeError(f"Desteklenmeyen URL şeması veya adres: {url}")
    if allowed_hosts:
        host = parsed.hostname.lower().rstrip(".")
        if not any(host == d or host.endswith("." + d) for d in allowed_hosts):
            raise ScrapeError(f"İzin verilmeyen hedef alan adı: {host}")


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def __init__(self, allowed_hosts: tuple[str, ...] | None = None) -> None:
        self.allowed_hosts = allowed_hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _validate_url(newurl, self.allowed_hosts)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(
    url: str,
    cookies: dict[str, str] | None = None,
    allowed_hosts: tuple[str, ...] | None = None,
) -> bytes:
    _validate_url(url, allowed_hosts)
    req = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept-Language": "tr-TR,tr;q=0.9",
    })
    if cookies:
        req.add_header("Cookie", "; ".join(f"{k}={v}" for k, v in cookies.items()))
    opener = urllib.request.build_opener(_SafeRedirectHandler(allowed_hosts))
    with opener.open(req, timeout=TIMEOUT) as resp:  # HTTP hatalarında HTTPError fırlatır
        data = resp.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ScrapeError(f"Yanıt çok büyük: {url}")
    return data


def tr_lower(s: str) -> str:
    return s.replace("I", "ı").replace("İ", "i").lower()


def tr_upper(s: str) -> str:
    return s.replace("i", "İ").replace("ı", "I").upper()


def tr_title(s: str) -> str:
    return re.sub(r"[^\W\d_]+", lambda m: tr_upper(m.group()[0]) + m.group()[1:], tr_lower(s))


def strip_tags(s: str) -> str:
    s = re.sub(r"<[^>]+>", "", s)
    return html.unescape(s)


def norm_item(s: str) -> str:
    """Boşlukları toparlar, '/' ile ayrılmış alternatifleri düzenler, TAMAMI BÜYÜK harfse başlık biçimine çevirir."""
    s = re.sub(r"\s+", " ", s.replace("\xa0", " ")).strip()
    parts = [p.strip() for p in s.split("/")]
    s = " / ".join(p for p in parts if p)
    if s and any(c.isalpha() for c in s) and s == tr_upper(s):
        s = tr_title(s)
    return s


# --------------------------------------------------------------------------- KYK

def _kyk_date(text: str) -> date | None:
    m = re.search(r"(\d{1,2})\s+([^\s\d]+)\s+(\d{4})", text)
    if not m:
        return None
    month = TR_MONTHS.get(tr_lower(m.group(2)))
    if not month:
        return None
    return _safe_date(int(m.group(3)), month, int(m.group(1)))


def _kyk_main_text(inner: str) -> str:
    inner = re.sub(r"<span[^>]*slash-separator[^>]*>.*?</span>", " / ", inner, flags=re.S | re.I)
    inner = re.sub(r"<span[^>]*food-detail-text[^>]*>(.*?)</span>", r" \1", inner, flags=re.S | re.I)
    return norm_item(strip_tags(inner))


def parse_kyk(page: str, meal: str) -> list[dict]:
    title = re.search(r"""id=['"]menuTitle['"][^>]*>(.*?)</h[1-6]>""", page, re.S | re.I)
    if not title or "sivas" not in tr_lower(strip_tags(title.group(1))):
        raise ScrapeError("KYK sayfası Sivas menüsünü göstermedi (şehir çerezi yok sayılmış olabilir)")

    entries = []
    cards = re.split(r"""<div\b[^>]*\bclass=['"][^'"]*\bcardStyle\b[^'"]*['"][^>]*>""", page, flags=re.I)[1:]
    for card in cards:
        dm = re.search(r"""class=['"][^'"]*\bcardDate\b[^'"]*['"][^>]*>(.*?)</p>""", card, re.S | re.I)
        if not dm:
            continue
        day = _kyk_date(strip_tags(dm.group(1)))
        if not day:
            continue
        body = card.split("cardFooter", 1)[0]
        kcal = re.search(r"(\d[\d\s\-–]*kcal)", strip_tags(body), re.I)
        body = body.split("<!--Kalori", 1)[0]

        items, notes = [], []
        for pm in re.finditer(r"""<p\b[^>]*\bclass=['"]([^'"]*)['"][^>]*>(.*?)</p>""", body, re.S | re.I):
            cls, inner = pm.group(1).split(), pm.group(2)
            if "underline" in cls or "cardDate" in cls:  # "Al Götür Menü" bağlantısı / tarih
                continue
            if "food-detail-text" in cls:
                text = norm_item(strip_tags(inner))
                if text and "kcal" not in tr_lower(text):
                    notes.append(text)
            elif "food-main-text" in cls:
                text = _kyk_main_text(inner)
                if text and "kcal" not in tr_lower(text):
                    items.append(text)
        if items:
            entries.append({
                "date": day.isoformat(), "meal": meal, "items": items, "notes": notes,
                "calories": re.sub(r"\s+", " ", kcal.group(1)).strip() if kcal else None,
            })
    return entries


def scrape_kyk() -> list[dict]:
    entries = []
    failed: dict[str, Exception] = {}
    for meal, meal_flag in (("kahvalti", "false"), ("aksam", "true")):
        try:
            page = fetch(
                KYK_URL,
                cookies={"city": "Sivas", "mealType": meal_flag},
                allowed_hosts=("kykyemek.com",),
            ).decode("utf-8", "replace")
            found = parse_kyk(page, meal)
            if not found:
                raise ScrapeError(f"KYK {meal} listesinde hiç gün bulunamadı")
        except Exception as e:  # ağ, HTTP, ayrıştırma… diğer öğün yine alınır
            log.warning("KYK %s listesi alınamadı: %s", meal, e)
            failed[meal] = e
            continue
        entries += found
    if failed:
        error = next(iter(failed.values()))
        if not entries:
            raise error
        return PartialResult(entries, error, frozenset(failed))
    return entries


# --------------------------------------------------------------------------- CÜ Öğrenci Yemekhanesi

_VOID_TAGS = frozenset({
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "param", "source", "track", "wbr",
})
_BLOCK_TAGS = frozenset({"div", "p", "li", "tr", "td", "th", "section", "article"})


class _CUParser(HTMLParser):
    """#ylistTable içindeki <h4> kartlarını iç içe etiketlerden etkilenmeden ayrıştırır."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.found_table = False
        self.depth = 0
        self.table_depth: int | None = None
        self.card_depth: int | None = None
        self.in_h4 = False
        self.in_small = False
        self.label_buf: list[str] = []
        self.item_buf: list[str] = []
        self.note_buf: list[str] = []
        self.cur_items: list[str] = []
        self.cur_notes: list[str] = []
        self.cards: list[tuple[str, list[str], list[str]]] = []

    def _flush_item(self) -> None:
        text = norm_item("".join(self.item_buf))
        self.item_buf.clear()
        if text:
            self.cur_items.append(text)

    def _flush_note(self) -> None:
        text = norm_item("".join(self.note_buf))
        self.note_buf.clear()
        if text:
            self.cur_notes.append(text)

    def _finish_card(self) -> None:
        if self.card_depth is None:
            return
        self._flush_item()
        self._flush_note()
        label = norm_item("".join(self.label_buf))
        self.cards.append((label, list(self.cur_items), list(self.cur_notes)))
        self.card_depth = None
        self.in_h4 = False
        self.in_small = False
        self.label_buf.clear()
        self.cur_items.clear()
        self.cur_notes.clear()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        attr_map = dict(attrs)
        is_void = tag in _VOID_TAGS
        if not is_void:
            self.depth += 1

        if self.table_depth is None and attr_map.get("id") == "ylistTable":
            self.found_table = True
            self.table_depth = self.depth
            return

        if self.table_depth is None:
            return

        if tag == "h4":
            self._finish_card()
            self.card_depth = self.depth - 1
            self.in_h4 = True
        elif self.card_depth is not None:
            if tag == "small":
                self._flush_item()
                self.in_small = True
            elif tag == "br":
                if self.in_small:
                    self.note_buf.append(" ")
                else:
                    self._flush_item()
            elif tag in _BLOCK_TAGS and not self.in_h4 and not self.in_small:
                self._flush_item()

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in _VOID_TAGS:
            return

        if self.table_depth is not None:
            if tag == "h4" and self.in_h4:
                self.in_h4 = False
            elif tag == "small" and self.in_small:
                self._flush_note()
                self.in_small = False
            elif self.card_depth is not None:
                if self.depth == self.card_depth:
                    self._finish_card()
                elif tag in _BLOCK_TAGS and not self.in_h4 and not self.in_small:
                    self._flush_item()

            if self.depth == self.table_depth:
                self._finish_card()
                self.table_depth = None

        self.depth = max(0, self.depth - 1)

    def handle_data(self, data: str) -> None:
        if self.card_depth is None:
            return
        if self.in_h4:
            self.label_buf.append(data)
        elif self.in_small:
            self.note_buf.append(data)
        else:
            self.item_buf.append(data)

    def close(self) -> None:
        super().close()
        self._finish_card()


def parse_cu(page: str) -> list[dict]:
    parser = _CUParser()
    parser.feed(page)
    parser.close()
    if not parser.found_table:
        raise ScrapeError("CÜ sayfasında yemek tablosu (ylistTable) bulunamadı")

    entries = []
    for label, items, notes in parser.cards:
        dm = re.match(r"(\d{1,2})[-./](\d{1,2})[-./](\d{4})", label)
        if dm:
            day = _safe_date(int(dm.group(3)), int(dm.group(2)), int(dm.group(1)))
            if not day:
                continue
        elif tr_upper(label) == "BUGÜN":
            day = today_tr()
        else:
            continue
        if items:
            entries.append({
                "date": day.isoformat(), "meal": "ogle", "items": items,
                "notes": notes, "calories": None,
            })
    return entries


def scrape_cu() -> list[dict]:
    page = fetch(CU_URL, allowed_hosts=("cumhuriyet.edu.tr",)).decode("utf-8", "replace")
    return parse_cu(page)


# --------------------------------------------------------------------------- CÜTF Hastane Yemekhanesi

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _cell_lines(tc: ET.Element) -> list[str]:
    lines = []
    for p in tc.iter(W + "p"):
        buf = []
        for el in p.iter():
            if el.tag == W + "t" and el.text:
                buf.append(el.text)
            elif el.tag in (W + "br", W + "cr"):
                buf.append("\n")
            elif el.tag == W + "tab":
                buf.append(" ")
        lines += "".join(buf).split("\n")
    return [x for x in (norm_item(line) for line in lines) if x]


def _is_filled_menu(root: ET.Element) -> bool:
    """Öğle/akşam başlıklı ve başlık dışında dolu satırı olan bir tablo var mı?

    Boş şablonu ve menü olmayan belgeyi, biçimi değiştiği için okunamayan
    listeden ayırır.
    """
    for tbl in root.iter(W + "tbl"):
        headed = filled = False
        for tr in tbl.findall(W + "tr"):
            cells = [tr_upper(" ".join(_cell_lines(tc))) for tc in tr.findall(W + "tc")]
            if any("ÖĞLE" in t or "AKŞAM" in t for t in cells):
                headed = True
            elif any(cells[1:]):
                filled = True
        if headed and filled:
            return True
    return False


def parse_hastane_docx(data: bytes) -> list[dict]:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            info = z.getinfo("word/document.xml")
            if info.file_size > MAX_DOCX_XML_BYTES:
                raise ScrapeError("Hastane menü XML boyutu sınırı aşıyor")
            with z.open(info) as f:
                xml_bytes = f.read(MAX_DOCX_XML_BYTES + 1)
            if len(xml_bytes) > MAX_DOCX_XML_BYTES:
                raise ScrapeError("Hastane menü XML açılmış boyutu sınırı aşıyor")
            root = ET.fromstring(xml_bytes)
    except (zipfile.BadZipFile, KeyError, ET.ParseError) as e:
        raise ScrapeError(f"Hastane menü dosyası okunamadı: {e}") from e

    entries = {}
    for tbl in root.iter(W + "tbl"):
        col_map: dict[int, str] | None = None
        for tr in tbl.findall(W + "tr"):
            cells = [_cell_lines(tc) for tc in tr.findall(W + "tc")]
            if not cells:
                continue
            joined = [tr_upper(" ".join(c)) for c in cells]
            if col_map is None and any("ÖĞLE" in t or "AKŞAM" in t for t in joined):
                col_map = {}
                for i, t in enumerate(joined):
                    if "ÖĞLE" in t:
                        col_map[i] = "ogle"
                    elif "AKŞAM" in t:
                        col_map[i] = "aksam"
                continue
            dm = re.search(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", " ".join(cells[0]))
            if not dm:
                continue
            day = _safe_date(int(dm.group(3)), int(dm.group(2)), int(dm.group(1)))
            if not day:
                continue
            for i, meal in (col_map or {1: "ogle", 2: "aksam"}).items():
                if i < len(cells) and cells[i]:
                    entries[(day, meal)] = {
                        "date": day.isoformat(), "meal": meal, "items": cells[i],
                        "notes": [], "calories": None,
                    }
    if not entries and _is_filled_menu(root):
        raise ScrapeError("Hastane menü dosyasından gün çıkarılamadı (biçim değişmiş olabilir)")
    return list(entries.values())


def scrape_hastane() -> list[dict]:
    page = fetch(HASTANE_URL, allowed_hosts=("cumhuriyet.edu.tr",)).decode("utf-8", "replace")
    links = re.findall(r"""href=['"]([^'"]+\.docx(?:\?[^'"]*)?)['"]""", page, re.I)
    if not links:
        raise ScrapeError("Hastane sayfasında .docx yemek listesi bağlantısı bulunamadı")
    merged: dict[tuple, dict] = {}
    last_err: Exception | None = None
    for link in list(dict.fromkeys(links))[:MAX_HASTANE_FILES]:  # sırayı koru, üst sınır uygula
        url = urllib.parse.urljoin(HASTANE_URL, html.unescape(link))
        try:
            for e in parse_hastane_docx(fetch(url, allowed_hosts=("cumhuriyet.edu.tr",))):
                merged[(e["date"], e["meal"])] = e
        except Exception as e:
            last_err = e
            log.warning("Hastane dosyası atlandı (%s): %s", url, e)
    if not merged:
        raise ScrapeError(f"Hastane .docx dosyalarından menü çıkarılamadı: {last_err}") from last_err
    entries = sorted(merged.values(), key=lambda e: (e["date"], e["meal"]))
    return PartialResult(entries, last_err) if last_err else entries


# --------------------------------------------------------------------------- kaynak listesi

SOURCES = {
    "kyk": {
        "name": "KYK Sivas yurtları",
        "url": "https://kykyemek.com",
        "meal_labels": {},
        "scrape": scrape_kyk,
    },
    "cu": {
        "name": "CÜ öğrenci yemekhanesi",
        "url": CU_URL,
        "meal_labels": {},
        "scrape": scrape_cu,
    },
    "hastane": {
        "name": "CÜTF hastane yemekhanesi",
        "url": HASTANE_URL,
        "meal_labels": {"ogle": "Hasta ve personel", "aksam": "Personel"},
        "scrape": scrape_hastane,
    },
}
