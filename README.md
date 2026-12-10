# Binance Futures bot sistemi

**Stratejiler** sinyal mantığını ve parametrelerini tanımlar; **botlar** stratejilerden üretilir. Bot iki modda
çalışır:
- **demo**: demo.binance.com hesabında gerçek emirlerle (sanal para). Bir coin aynı anda tek bir çalışan demo bota ait olabilir.
- **paper**: emir göndermez, işlemler sanal. Fiyatlar gerçek Binance'ten (ya da demo borsadan). Coin kilidi yoktur:
  aynı coinde birden fazla paper bot birlikte test edilebilir. API anahtarı gerekmez.

Birden fazla bot aynı anda çalışabilir. Veriler SQLite'ta (`data/sistem.db`). Hepsi tarayıcıdaki kontrol panelinden yönetilir.

## 1. Bilgisayarında çalıştırma (Windows)
1. `.env.example` dosyasını `.env` olarak kopyala ve doldur (demo API anahtarları + `PANEL_SIFRE`).
2. Paneli başlat:
   ```
   venv\Scripts\activate
   python panel.py
   ```
3. Tarayıcıda `http://localhost:8080` adresini aç ve şifreyle gir.

Panel, botları çalıştıran **motoru** (`python runner.py motor`) ayrı bir süreç olarak kendisi başlatır.
Panel kapansa da motor ve botlar çalışmaya devam eder. Motor kapanıp açılırsa (yeniden başlatma, çökme) çalışan botlar
aynı çalıştırma kaydıyla kaldıkları yerden devam eder. Komut satırı: `python runner.py --help`.

## 2. Panel
| Sekme | Ne yapar |
|---|---|
| Botlar | Botun modu (demo / paper), coinleri, bütçesi, kaldıracı ve stratejiden kopyalanan tüm parametreleri (onaysız değişir). Başlat/durdur, stratejiden güncelle, stratejiye aktar, kopyala, JSON, çalıştırma geçmişi ve log |
| Stratejiler | Strateji parametreleri kategori kategori. **Her değişiklik onay ister** ve yeni sürüm olur. Sürüm geçmişi, eski sürüme dönüş, bot üretme |
| Çalıştırmalar | Tüm çalıştırmalar, raporlar ve loglar |
| Hesap | Demo bakiye, açık pozisyonlar ve hangi bota ait oldukları |
| Genel ayarlar | Hesap geneli günlük zarar limiti, motor durumu, sistem logu |

**Kurallar:**
- Botta yapılan değişiklik bot çalışırken kaydedilebilir; bot yeniden başlatılınca geçerli olur.
- Demo bot başlatılırken coinlerinden biri çalışan başka bir demo botta varsa başlatılmaz (paper botlarda bu kontrol yok).
- Paper bot durdurulunca sanal pozisyonları kapatılır. Demo botta pozisyonlar istenirse açık bırakılır (SL/TP borsada).
- Her başlatma bir "çalıştırma" kaydıdır; o anki tüm ayarların kopyası saklanır. Rapordaki her işlemin hangi ayarlarla açıldığı bellidir.

## 3. Risk ve çıkış ayarları (her stratejide)
- **Kademeli stop**: `tetik:SL` çiftleri (ATR), ör. `1:0, 2:1`. Kâr 1 ATR olunca SL başa baş (komisyon ve kayma dahil),
  2 ATR olunca +1 ATR kâra taşınır. Son aşama trailing'dir; tetik trailing başlangıcından büyükse panel uyarır.
  Demo'da önce yeni SL emri konur, sonra eskisi iptal edilir.
- **Zarar freni**: üst üste N zararlı işlemden sonra X saat yeni pozisyon açılmaz.
- **Dinamik coin listesi** (bot ayarı): `top20`, `top30_alt` gibi. Coinler başlatınca ve sonra her gün hacme göre
  yeniden seçilir; listeden çıkan coindeki açık pozisyon kapanana kadar yönetilir.
- Raporda **Ort. MFE (ATR)**: işlemlerin içinde görülen en iyi kâr, kademeli stop ayarını değerlendirmek için.

## 4. Strateji ekleme ve parametreler
Her strateji `stratejiler/` klasöründe tek bir Python dosyasıdır:
- `VARSAYILANLAR`: motor parametrelerinin (risk, stop, TP, zaman dilimi...) bu stratejideki varsayılanları
- `BOT_VARSAYILANLARI`: bot üretilirken önerilen coin listesi (`"top20"` gibi) ve kaldıraç
- `PARAMETRELER`: stratejiye özel parametreler, panelde otomatik form olarak görünür
  ```python
  PARAMETRELER = {"rsi_alt": Param(50, 0, 100, 1, "LONG için RSI alt sınırı")}
  ```
- `sinyaller(df, ust, ayar)`: giriş kuralı. Stratejiye özel değerler `ayar.p["rsi_alt"]` ile okunur.

Dosyadaki varsayılanlar sadece strateji ilk kez görüldüğünde veritabanına yazılır; sonrasında değerler panelden yönetilir.
Yeni strateji: mevcut bir dosyayı kopyala, adını değiştir, `sinyaller` fonksiyonunu yaz. Ortak motor (`core/`) değişmez.

## 5. Sunucuda Docker ile çalıştırma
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

`data/` (veritabanı), `sonuclar/` ve `stratejiler/` sunucunun diskinde kalır. Veritabanı git'e girmez; yedeklemek için `data/sistem.db` dosyasını kopyala.

## 6. Güvenlik (önemli)
Panel, API anahtarlarınla emir gönderebilir. İnternete açarken:
- `PANEL_SIFRE` uzun ve tahmin edilemez olsun. 10 hatalı denemeden sonra o IP 10 dakika engellenir.
- **Düz HTTP'de şifre ağda şifrelenmeden gider.** Sunucuda şunlardan birini yap:
  - Portu sadece kendi IP'ne aç: `sudo ufw allow from SENIN_IP to any port 8085` ve `sudo ufw deny 8085`
  - Ya da portu hiç açma, SSH tüneliyle bağlan: `ssh -L 8085:localhost:8085 kullanici@SUNUCU_IP`, sonra `http://localhost:8085`.
- API anahtarlarında **çekim (withdraw) yetkisi açma**. Mümkünse anahtarı sunucunun IP'siyle sınırla.

## Notlar
- Coinler alanı sabit listedir; paneldeki "Hacme göre doldur" onu bir kez doldurur. Her gün güncellenen liste için
  "Dinamik coin listesi" ayarını kullan.
- Paper sonuçları iyimser olabilir: kayma tahminidir, kısmi dolum ve funding yoktur.
- Geçmiş sonuçlar geleceği garanti etmez.
