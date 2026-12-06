"""Kontrol panelini baslatir.
  python panel.py              -> http://localhost:8080
Ayarlar (.env dosyasi ya da ortam degiskeni):
  PANEL_SIFRE=en-az-10-karakterlik-bir-sifre   (zorunlu)
  PANEL_HOST=127.0.0.1   (sadece bu bilgisayar; sunucuda/Docker'da 0.0.0.0)
  PANEL_PORT=8080"""
import os
import sys

KOK = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, KOK)

try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(KOK, ".env"))
except ImportError:
    pass

if __name__ == "__main__":
    sifre = os.environ.get("PANEL_SIFRE", "")
    if len(sifre) < 10:
        raise SystemExit("PANEL_SIFRE en az 10 karakter olmali. .env dosyasina 'PANEL_SIFRE=...' satiri ekle.")
    from arayuz.sunucu import calistir
    calistir(os.environ.get("PANEL_HOST", "127.0.0.1"), int(os.environ.get("PANEL_PORT", "8080")), sifre)
