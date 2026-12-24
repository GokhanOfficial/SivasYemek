# Sivas Yemek

Sivas'taki üç yemekhanenin günlük menüsünü tek sayfada gösterir:

| Kaynak | Öğünler | Nasıl alınıyor |
|---|---|---|
| [kykyemek.com](https://kykyemek.com) (KYK Sivas) | Kahvaltı, akşam | Ana sayfa `city=Sivas` ve `mealType` çerezleriyle istenir, kartlar ayrıştırılır |
| [CÜ Öğrenci Yemekhanesi](https://www.cumhuriyet.edu.tr/yemeklistesi/index.php) | Öğle | Aylık liste HTML'den ayrıştırılır |
| [CÜTF Hastane Yemekhanesi](https://hastaneler.cumhuriyet.edu.tr/index.php?cubid=194) | Öğle (hasta-personel), akşam (personel) | Sayfadaki `.docx` aylık liste indirilip tablosu okunur |

## Güncelleme mantığı

- Her kaynak **24 saatte bir** güncellenir.
- Bir kaynak hata verirse (site kapalı, yapı değişmiş, boş liste…) **o kaynak 1 saat sonra** yeniden denenir. Bu, başarılı olana kadar saatte bir tekrarlanır.
- Bir kaynağın yalnız bir bölümü alınamazsa (bir hastane dosyası bozuksa ya da KYK'da bir öğün boşsa) alınanlar güncellenir, eksik bölümün bilinen kayıtları (en çok 62 gün geriye) korunur ve kaynak "kısmi" işaretlenir. Deneme aralığı 1, 2, 4… saat diye artar, güncelleme aralığını geçmez.
- Hata sırasında o kaynağın **son başarılı verisi gösterilmeye devam eder**. Sayfanın altında hangi kaynağın ne zaman güncellendiği ve sıradaki denemenin ne zaman yapılacağı yazar.
- Durum `DATA_DIR/state.json` dosyasında saklanır. Sunucu yeniden başlatıldığında gereksiz yere kazıma yapılmaz, plan kaldığı yerden devam eder.

Python standart kütüphanesi dışında hiçbir bağımlılık yoktur (Python 3.10+).

## Çalıştırma

### Docker (önerilen)

```bash
docker compose up -d --build
docker compose logs -f
```

Site `http://SUNUCU:8080` adresinde açılır. Veriler proje klasöründeki `./data` klasöründe (`state.json`) tutulur. Klasör yoksa otomatik oluşturulur. Konteyner başlarken klasörün sahipliğini kendi kullanıcısına (UID 10001) verir; bu yüzden sunucuda klasörün kime ait olduğu önemli değildir.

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

Uygulamayı bir ters vekilin arkasına koyun. Caddy örneği (`/etc/caddy/Caddyfile`):

```
yemek.ornek.com {
    reverse_proxy 127.0.0.1:8080
}
```

Nginx için `proxy_pass http://127.0.0.1:8080;` yeterlidir.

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
derler, haftada bir önbelleksiz yeniden derler (taban image ve işletim sistemi paketleri tazelenir) ve GHCR'a basar:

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
Dependabot haftalık minor/patch PR'ları açar; bütün kontroller geçerse otomatik birleştirilir.
