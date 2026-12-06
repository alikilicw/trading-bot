# Binance Futures bot sistemi

Tek motor, birden fazla bot. Aynı bot kodu backtest, analiz, parametre tarama, paper ve demo modlarında değiştirilmeden çalışır.
Hepsi tarayıcıdaki kontrol panelinden yönetilir.

## 1. Bilgisayarında çalıştırma (Windows)
1. `.env.example` dosyasını `.env` olarak kopyala ve doldur (demo API anahtarları + `PANEL_SIFRE`).
2. Paneli başlat:
   ```
   venv\Scripts\activate
   python panel.py
   ```
3. Tarayıcıda `http://localhost:8080` adresini aç ve şifreyle gir.

Panel olmadan komut satırı da çalışır: `python runner.py` (menü) ya da `python runner.py --help`.

## 2. Panel
| Sekme | Ne yapar |
|---|---|
| Botlar | Her botun ortak ayarları ve kendine özel parametreleri. Kaydet, varsayılana dön, kopyala, aktif/pasif |
| Çalıştır | Backtest, analiz, paper ya da demo başlatır. İşler arka planda çalışır, tarayıcıyı kapatsan da devam eder |
| İşler | Çalışan ve biten işler, canlı log, durdur, rapor |
| Sonuçlar | Bütün raporlar panelin içinde |
| Parametre tarama | 1–2 parametreyi bir aralıkta dener, ısı haritası + çoklu deneme düzeltmesi + plato kontrolü |
| Demo hesap | Demo bakiyesi, açık pozisyonlar, bekleyen emirler |

Panelden değiştirilen ayarlar `botlar/ayarlar/<bot>.json` dosyasına yazılır; bot dosyasındaki varsayılanların üzerine geçer.

## 3. Bot ekleme ve parametreler
Her bot `botlar/` klasöründe tek bir Python dosyasıdır:
- `AYARLAR`: ortak ayarlar (risk, stop, TP, zaman dilimi, coinler...)
- `PARAMETRELER`: bota özel parametreler, panelde otomatik form olarak görünür ve taramada kullanılabilir
  ```python
  PARAMETRELER = {"rsi_alt": Param(50, 0, 100, 1, "LONG için RSI alt sınırı")}
  ```
- `sinyaller(df, ust, ayar)`: giriş kuralı. Bota özel değerler `ayar.p["rsi_alt"]` ile okunur.

Yeni bot: panelde bir botu **Kopyala**, sonra dosyadaki `sinyaller` fonksiyonunu değiştir. Ortak motor (`core/`) değişmez.

## 4. Sunucuda Docker ile çalıştırma
**Sunucu konumu:** Binance bazı ülkelerden bağlantıyı engeller (örneğin ABD). Sunucuyu Avrupa'da ya da Asya'da seç.

1. Sunucuya Docker kur (Ubuntu): `curl -fsSL https://get.docker.com | sh`
2. Projeyi git'ten çek:
   ```
   git clone <repo-adresin> binance-bot
   cd binance-bot
   ```
3. `.env` dosyasını oluştur (git'te yok, gizli bilgiler içerir): `cp .env.example .env`, sonra `nano .env` ile doldur.
4. Çalıştır:
   ```
   docker compose up -d --build
   ```
5. Tarayıcıdan: `http://SUNUCU_IP:8085` (Docker dışarıya 8085 portunu açar; konteynerin içinde panel 8080'de çalışır)

Faydalı komutlar: `docker compose logs -f` (log), `docker compose down` (durdur).
Güncelleme: `git pull` ve ardından `docker compose up -d --build`.

`data/`, `sonuclar/` ve `botlar/` sunucunun diskinde kalır. Piyasa verisi git'e girmez, sunucuda ilk backtestte yeniden indirilir.
Sabitlenmiş coin listeleri (`data/evren_*.json`) ve panelden kaydedilen ayarlar (`botlar/ayarlar/`) git'e girer.
Sunucuda panelden yapılan değişiklikleri (ayar, yeni bot) bilgisayarına almak istersen sunucuda commit edip `git pull` ile çekebilirsin.

## 5. Güvenlik (önemli)
Panel, API anahtarlarınla emir gönderebilir. İnternete açarken:
- `PANEL_SIFRE` uzun ve tahmin edilemez olsun. 10 hatalı denemeden sonra o IP 10 dakika engellenir.
- **Düz HTTP'de şifre ağda şifrelenmeden gider.** Sunucuda şunlardan birini yap:
  - Portu sadece kendi IP'ne aç: `sudo ufw allow from SENIN_IP to any port 8085` ve `sudo ufw deny 8085`
  - Ya da portu hiç açma, SSH tüneliyle bağlan: `ssh -L 8085:localhost:8085 kullanici@SUNUCU_IP`, sonra `http://localhost:8085`.
- API anahtarlarında **çekim (withdraw) yetkisi açma**. Mümkünse anahtarı sunucunun IP'siyle sınırla.

## Notlar
- Test dönemini sadece son kontrol için kullan; ayar denemelerini eğitim döneminde yap.
- Coin listesi ilk çalıştırmada hacme göre belirlenip `data/evren_<bot>.json`'a sabitlenir. Panelden coin tanımı değişirse yeniden belirlenir.
- Geçmiş sonuçlar geleceği garanti etmez.
