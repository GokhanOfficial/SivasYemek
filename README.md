# <img src="public/favicon.svg" width="32" height="32" alt=""> Sivas Yemek

Sivas'taki KYK yurtları, Cumhuriyet Üniversitesi (CÜ) öğrenci yemekhanesi ve CÜTF hastane yemekhanesinin günlük menüsünü tek sayfada gösteren web uygulaması.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/daily-dark.webp">
  <img src="docs/images/daily-light.webp" alt="Günlük görünüm: 12 Ocak Salı günü öğle ve akşam menüleri, her yemekhane için ayrı kartta">
</picture>

- Günlük görünüm: kahvaltı, öğle ve akşam menüleri, gün şeridi, sıradaki ya da güncel öğün işareti
- Haftalık görünüm: haftanın yedi günü tek sayfada
- Arama: bir yemeğin hangi gün ve hangi yemekhanede çıktığını bulma
- Yemekhaneye göre filtreleme, günün ya da tek bir menünün metnini kopyalama
- Açık ve koyu tema, telefona uyumlu düzen
- Her kaynağın son güncelleme zamanını ve durumunu gösteren panel

## Ekran görüntüleri

Görüntülerdeki menüler örnek veridir, yemekhanelerin gerçek listeleri değildir.

| Haftalık görünüm | Arama |
|---|---|
| <img src="docs/images/weekly.webp" alt="Haftalık görünüm: 11–17 Ocak haftasının pazartesi, salı ve çarşamba sütunları, bugünün sütunu çerçeveli"> | <img src="docs/images/search.webp" alt="Arama görünümü: köfte araması, eşleşen sözcükler vurgulanmış sonuç listesi"> |

Kaynak durumu paneli; hastane listesinin bir bölümü alınamadığında "Kısmi" rozeti görünür:

<picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/status-dark.webp"><img src="docs/images/status-light.webp" alt="Veri kaynakları paneli: KYK ve CÜ öğrenci yemekhanesi Güncel, hastane yemekhanesi Kısmi rozetli"></picture>

Telefon görünümü:

<p><img src="docs/images/phone.webp" width="320" alt="Telefon görünümü: tarih başlığı, gün şeridi ve KYK kahvaltı kartı"></p>

## Kaynaklar

| Kaynak | Öğünler | Nasıl alınıyor |
|---|---|---|
| [kykyemek.com](https://kykyemek.com) (KYK Sivas) | Kahvaltı, akşam | Ana sayfa `city=Sivas` ve `mealType` çerezleriyle istenir, kartlar ayrıştırılır |
| [CÜ Öğrenci Yemekhanesi](https://www.cumhuriyet.edu.tr/yemeklistesi/index.php) | Öğle | Aylık liste HTML'den ayrıştırılır |
| [CÜTF Hastane Yemekhanesi](https://hastaneler.cumhuriyet.edu.tr/index.php?cubid=194) | Öğle (hasta-personel), akşam (personel) | Sayfadaki `.docx` aylık liste indirilip tablosu okunur |

## Güncelleme mantığı

- Her kaynak **24 saatte bir** güncellenir.
- Bir kaynak hata verirse (site kapalı, yapı değişmiş, boş liste…) **o kaynak 1 saat sonra** yeniden denenir. Bu, başarılı olana kadar saatte bir tekrarlanır.
- Bir kaynağın yalnız bir bölümü alınamazsa (bir hastane dosyası bozuksa ya da dolu olduğu halde hiçbir günü okunamıyorsa; KYK'da bir öğünün isteği başarısızsa ya da listesi boşsa) alınanlar güncellenir, eksik bölümün bilinen kayıtları (en çok 62 gün geriye) korunur ve kaynak "kısmi" işaretlenir. Deneme aralığı 1, 2, 4… saat diye artar, güncelleme aralığını geçmez.
- Hata sırasında o kaynağın **son başarılı verisi gösterilmeye devam eder**. Sayfanın altında hangi kaynağın ne zaman güncellendiği ve sıradaki denemenin ne zaman yapılacağı yazar.
- Durum `DATA_DIR/state.json` dosyasında saklanır. Sunucu yeniden başlatıldığında gereksiz yere kazıma yapılmaz, plan kaldığı yerden devam eder.

## Çalıştırma

Python standart kütüphanesi dışında hiçbir bağımlılık yoktur (Python 3.10+).

### Docker (önerilen)

```bash
docker network create traefik-proxy   # yoksa; docker-compose.yml bu dış ağı bekler
docker compose up -d --build
docker compose logs -f
```

Site yalnız makinenin kendisinden, `http://127.0.0.1:58080` adresinde açılır; dışarıya açmak için ters vekil kullanın. Veriler proje klasöründeki `./data` klasöründe (`state.json`) tutulur. Klasör yoksa otomatik oluşturulur. Konteyner başlarken klasörün sahipliğini kendi kullanıcısına (UID 10001) verir; bu yüzden sunucuda klasörün kime ait olduğu önemli değildir.

### Docker'sız (systemd)

`deploy/sivas-yemek.service` dosyasının başındaki kurulum adımlarını izleyin.

### Elle

```bash
python3 server.py            # sunucu + zamanlayıcı
python3 server.py --once     # tüm kaynakları bir kez çek ve çık (test için)
```

## Ayarlar

| Ortam değişkeni | Varsayılan | Açıklama |
|---|---|---|
| `PORT` | `8080` | Dinlenecek port |
| `HOST` | `0.0.0.0` | Dinlenecek adres (ters vekil arkasında `127.0.0.1`) |
| `DATA_DIR` | `./data` | Durum dosyasının klasörü |
| `UPDATE_INTERVAL_HOURS` | `24` | Başarılı güncellemeler arası süre |
| `RETRY_INTERVAL_HOURS` | `1` | Hatadan sonra yeniden deneme süresi |

## Alan adı ve HTTPS

Uygulamayı bir ters vekilin arkasına koyun. Docker Compose kurulumunda port `58080`, systemd ve elle çalıştırmada `8080`'dir. Docker için Caddy örneği (`/etc/caddy/Caddyfile`):

```
yemek.ornek.com {
    reverse_proxy 127.0.0.1:58080
}
```

Nginx için `proxy_pass http://127.0.0.1:58080;` yeterlidir.

## Uç noktalar

- `/` — site
- `/api/menus.json` — tüm kaynakların verisi ve durumu
- `/healthz` — canlılık: süreç çalıştıkça 200 (konteyner sağlık kontrolü bunu kullanır)
- `/readyz` — izleme: her kaynağın son başarısı, son hata sınıfı, `partial` ve `stale` durumu. Tüm kaynaklar bayatsa (son başarı `UPDATE_INTERVAL_HOURS` + 2 × `RETRY_INTERVAL_HOURS` süresinden eskiyse, varsayılan 26 saat) **503** döner. İlk başarılı güncellemeye kadar da 503'tür.

## Bilinen sınırlar

- KYK ana sayfası yalnızca içinde bulunulan ayı gösterir. Bu yüzden ayın son günü ertesi günün KYK menüsü görünmeyebilir.
- Hastane listesi Word dosyası olarak yayınlanıyor. Dosya biçimi PDF'e ya da resme dönerse ayrıştırıcı hata verir. Bu durumda son veri gösterilmeye devam eder ve saatte bir yeniden denenir.
- Kaynak sitelerin yapısı değişirse ilgili fonksiyonun (`scrapers.py`) güncellenmesi gerekir. Loglarda `başarısız` satırını arayın.

<!-- image-dagitim -->
## Sunucuda çalıştırma: hazır image, sunucuda derleme yok

Bu proje sunucuda **derlenmez**. GitHub Actions (`.github/workflows/image.yml`) `main`'e her push'ta image'ı
test edip derler (yalnız `.md`, `docs/` ya da `dependabot.yml` değiştiyse çalışmaz), ayda bir önbelleksiz yeniden derler
(taban image ve işletim sistemi paketleri tazelenir) ve GHCR'a basar:

- `ghcr.io/gokhanofficial/sivasyemek:latest`

Sunucu bunu git dışı bir `docker-compose.override.yml` ile çeker; bu dosya `build`'i kapatır:

```yaml
services:
  sivas-yemek:
    build: !reset null
    image: ghcr.io/gokhanofficial/sivasyemek:latest
```

Sistem genelindeki Watchtower (`/root/projects/watchtower`) her gün 05:00'te yeni image'ı çekip container'ı
yeniler. Hemen yayına almak için: `main`'e birleştir, `image` workflow'unun bitmesini bekle, sonra
`docker compose pull && docker compose up -d --no-build`. Sunucuda `docker compose up --build` çalıştırma.
Dependabot ayda bir minor/patch PR'ları açar. Yalnız patch güncellemesi içeren PR, bütün kontroller geçerse otomatik
birleştirilir; minor içerenler elle incelenir.
