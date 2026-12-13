"""Strateji avi, final: tek aday test yilinda (2025-12-01 -> 2026-12-01) BIR KEZ.
Kullanim: python arastirma/avci_final.py

Aday (test yilina bakmadan, 2026-12-13'te sabitlendi): funding kesit stratejisi
  - Her gun 00:00 UTC kapanisinda, 15 coinin son L=21 gunluk toplam funding orani siralanir.
  - En yuksek k=3 coin short, en dusuk k=3 coin long, her biri portfoyun 1/6'si (gross 1, kaldiracsiz).
  - H=3 gunde bir rebalans.
  Secim: izgaranin (L 7-30, H 1-7, k 2-5) ortasinda, iki yilda da tutan bolge; en iyi min(A,B) satiri
  (H=2) degil, komsusu H=3 secildi.
Gelistirme kontrolleri: maliyet x2, ceyrek bazinda Sharpe. Sonra test yili: net Sharpe >= 0.5 -> umut verici."""
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import arastirma.portfoy as pf  # noqa: E402
from arastirma.avci_tur1 import kesit  # noqa: E402

L, H, K = 21, 3, 3


def agirlik(p):
    return kesit(p["fon"].rolling(L).sum(), K, H, True)


def main():
    p = pf.panel("1d")
    gel = pf.kes(p, *pf.GELISTIRME)
    W = agirlik(gel)
    sonuc, _ = pf.calistir(W, gel)
    print("Ceyrek bazinda net Sharpe (gelistirme):")
    q = sonuc["net"].groupby(sonuc.index.to_period("Q")).apply(pf.sharpe)
    print(q.round(2).to_string())
    eski = pf.MALIYET
    pf.MALIYET = 2 * eski
    o2 = pf.degerlendir(W, gel)
    pf.MALIYET = eski
    print(f"\nMaliyet x2: Sharpe A {o2['A']['sharpe']:.2f}, B {o2['B']['sharpe']:.2f}")

    # ---- TEST YILI (bir kez) ----
    # isinma icin test oncesi 60 gun dahil edilir, metrikler sadece test araligindan
    tp = pf.kes(p, "2025-10-01", "2026-12-01")
    Wt = agirlik(tp)
    o = pf.degerlendir(Wt, tp, donemler=("TEST",))["TEST"]
    print("\n===== TEST YILI 2025-12-01 -> 2026-12-01 =====")
    for k, v in o.items():
        print(f"  {k:14s} {v:.2f}" if isinstance(v, float) else f"  {k:14s} {v}")
    s, _ = pf.calistir(Wt, tp)
    s = s[s.index > pd.Timestamp("2025-12-01", tz="UTC")]
    print("\nTest yili ceyrekleri (net Sharpe, net %):")
    g = s["net"].groupby(s.index.to_period("Q"))
    print(pd.DataFrame({"sharpe": g.apply(pf.sharpe), "net%": g.sum() * 100}).round(2).to_string())
    m = pf.piyasa(tp)
    m = m[m.index > pd.Timestamp("2025-12-01", tz="UTC")]
    print(f"\nKarsilastirma: esit agirlikli al-tut test yili Sharpe {pf.sharpe(m):.2f}, getiri {m.sum() * 100:.1f}%")
    print("UMUT VERICI" if o["sharpe"] >= 0.5 else "OLCUTU GECMEDI")


if __name__ == "__main__":
    main()
