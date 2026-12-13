"""FUNDING KESİT - piyasa-nötr portföy: kalabalık long'ları short, kimsenin istemediği coinleri long.
Her rebalansta (varsayılan 3 günde bir, 00:00 UTC; bot başlatılınca hemen) coinlerin son fon_pencere_gun günde
ödenen funding oranları toplanır. Toplamı en yüksek bacak_coin coin SHORT, en düşük bacak_coin coin LONG açılır;
her pozisyon eşit büyüklükte (toplam = bakiye × kaldıraç). Stop / TP yok: pozisyonlar sadece rebalansta değişir.
Kazanç iki kaynaktan: kalabalık (funding'i yüksek) coinlerin geride kalması + short bacağın topladığı funding.
Araştırma (arastirma/avci_*.py, 15 coin): geliştirme 2023-12 → 2025-12 Sharpe 1.70 / 1.51, test yılı 2025-12 →
2026-12 Sharpe 0.92 (yıllık ~%17, en kötü düşüş ~%14, 1x). Sadece 21 / 3 / 3 test yılında doğrulandı."""
import pandas as pd

from core.parametre import Param

TUR = "portfoy"

VARSAYILANLAR = {"rebalans_gun": 3}

BOT_VARSAYILANLARI = {
    "coinler": ["BTC", "ETH", "SOL", "BNB", "XRP", "DOGE", "ADA", "LINK", "AVAX", "SUI",
                "LTC", "DOT", "TRX", "BCH", "NEAR"],
    "mod": "paper",
    "kaldirac": 1.0,
}

PARAMETRELER = {
    "fon_pencere_gun": Param(21, 14, 30, 1, "Son kaç günün funding'i toplanır (sıralama ölçüsü)",
                             etiket="Funding penceresi (gün)"),
    "bacak_coin": Param(3, 2, 4, 1, "Her tarafta (long / short) kaç coin. Coin sayısı en az bunun 2 katı olmalı",
                        etiket="Bacak başına coin"),
}


def fon_gunu(ayar) -> int:
    """Motor bu kadar günlük funding geçmişi getirir; daha kısa geçmişi olan coin o rebalansta sıralamaya girmez."""
    return int(ayar.p["fon_pencere_gun"])


def agirliklar(fon: pd.Series, ayar) -> dict:
    """fon: coin -> son fon_pencere_gun gündeki funding oranları toplamı (0.0001 = %0.01).
    Doner: coin -> hedef ağırlık (+ long, - short); |ağırlıkların toplamı| = 1 (motor kaldıraçla çarpar)."""
    k = int(ayar.p["bacak_coin"])
    fon = fon.dropna()
    if len(fon) < 2 * k:
        return {}
    sira = fon.sort_values(kind="stable")
    w = {c: 1 / (2 * k) for c in sira.index[:k]}                 # en düşük funding: LONG
    w.update({c: -1 / (2 * k) for c in sira.index[-k:]})         # en yüksek funding: SHORT
    return w


def kontrol(degerler: dict, coinler: list) -> list:
    k = int(degerler.get("bacak_coin", 3))
    if len(coinler) < 2 * k:
        return [f"En az {2 * k} coin gerekli (bacak başına {k} coin × 2), {len(coinler)} var"]
    return []
