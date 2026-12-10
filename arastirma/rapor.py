"""Tarama sonucundan tek dosya HTML rapor: etkilesimli 15m grafik (secilen kosullarin islemleri) + tablolar.
Kullanim: python arastirma/rapor.py [COIN]  ->  sonuclar/arastirma/<COIN>_rapor.html
Istege bagli yorum: sonuclar/arastirma/<COIN>_yorum.json {"baslik": "...", "ozet": ["...", ...]}"""
import json
import os
import sys

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from arastirma.veri import KOK, VERI_DIZIN  # noqa: E402

DIZIN = os.path.join(KOK, "sonuclar", "arastirma")


def olustur(coin="SOL"):
    with open(os.path.join(DIZIN, f"{coin}_sonuc.json"), encoding="utf-8") as f:
        s = json.load(f)
    yorum_yol = os.path.join(DIZIN, f"{coin}_yorum.json")
    yorum = json.load(open(yorum_yol, encoding="utf-8")) if os.path.exists(yorum_yol) else {}
    df = pd.read_csv(os.path.join(VERI_DIZIN, f"{coin}_15m.csv.gz"))
    df = df[df["t"] >= df["t"].max() - 366 * 86_400_000]
    mum = {"t": (df["t"] // 1000).tolist(), "o": df["o"].tolist(), "h": df["h"].tolist(),
           "l": df["l"].tolist(), "c": df["c"].tolist()}
    s["mum"], s["yorum"] = mum, yorum
    js = json.dumps(s, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    html = SABLON.replace("__VERI__", js).replace("__COIN__", coin)
    yol = os.path.join(DIZIN, f"{coin}_rapor.html")
    with open(yol, "w", encoding="utf-8") as f:
        f.write(html)
    print("Yazildi:", yol, f"({os.path.getsize(yol) / 1e6:.1f} MB)")
    return yol


SABLON = r"""<!DOCTYPE html>
<html lang="tr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>__COIN__ sinyal taraması</title>
<meta name="claude:search" content="Bir kripto paranın 15 dakikalık grafiğinde yüzde 1-1.5'lik hareketlerden önce gelen teknik sinyallerin geçmişe dönük taraması. Mum grafiği üzerinde seçilen koşulların işlemleri işaretlenir; eğitim ve test dönemi sonuçları, çıkış ayarlarına göre tablolarda karşılaştırılır. Koyu renkli bir alım satım terminali raporu görünümündedir.">
<link rel="preconnect" href="https://fonts.googleapis.com"><link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;650;750&display=swap" rel="stylesheet">
<style>
/* VOICE work: research report for one trader, dense and exact, conclusion first
   IDEA the exchange terminal the bot already lives in (the panel's own dark tokens)
   PICTURE the 15m candle chart, trades of the chosen condition marked on it, set picker above
   COLOUR panel night ground, ink, blue lead, green hit, red stop, gold for the test period
   TYPE Inter 750 titles + Inter text, tabular figures in tables
   LAYOUT finding + four figures, chart full width; tables in two columns, stacked under 860px */
:root{color-scheme:light dark;--bg:light-dark(#f6f7f9,#0a0d13);--kart:light-dark(#ffffff,#11161f);--fg:light-dark(#121722,#e7ebf3);--mut:light-dark(#5d6677,#8b95a8);--cizgi:light-dark(#dde1e8,#222a38);--ana:light-dark(#2f6bff,#5b8cff);--ana2:light-dark(rgba(47,107,255,.1),rgba(91,140,255,.14));--yesil:light-dark(#0f9d63,#2fd28a);--kirmizi:light-dark(#d93a4b,#ff5c6c);--altin:light-dark(#a87b00,#f0b90b);--gri:light-dark(#98a1b2,#5d677a)}
:root[data-theme=light]{color-scheme:light}:root[data-theme=dark]{color-scheme:dark}
*{box-sizing:border-box;min-width:0}
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.55 Inter,"Segoe UI",system-ui,sans-serif;overflow-x:clip}
.band{padding:clamp(18px,2.6vw,36px) max(4vw,16px);max-width:1320px;margin:0 auto}
h1{font-size:clamp(26px,3.4vw,40px);line-height:1.08;letter-spacing:-.02em;margin:0 0 10px;font-weight:750;text-wrap:balance;max-width:30ch}
h2{font-size:21px;margin:0 0 6px;letter-spacing:-.01em;font-weight:650;text-wrap:balance}
p{margin:0 0 10px;max-width:76ch}
.mut{color:var(--mut)}.k{font-size:13px}
.ozet{margin:8px 0 0;padding-left:18px;max-width:86ch}.ozet li{margin:4px 0}
.rakam{display:grid;grid-template-columns:repeat(auto-fit,minmax(12em,1fr));gap:10px;margin:18px 0}
.rk{background:var(--kart);border:1px solid var(--cizgi);border-radius:10px;padding:12px 14px}
.rk b{display:block;font-size:24px;font-weight:650;font-variant-numeric:tabular-nums;white-space:nowrap}
.rk span{font-size:13px;color:var(--mut)}
.panel{background:var(--kart);border:1px solid var(--cizgi);border-radius:12px;padding:14px}
.setler{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:10px}
.setler button{font:inherit;font-size:13px;min-height:40px;padding:6px 12px;border-radius:8px;border:1px solid var(--cizgi);background:transparent;color:var(--fg);cursor:pointer;text-align:left;max-width:100%}
.setler button[aria-pressed=true]{background:var(--ana2);border-color:var(--ana)}
.setler button:focus-visible{outline:2px solid var(--ana);outline-offset:2px}
.setler small{color:var(--mut);margin-left:6px}
#grafik{height:min(60vh,540px);min-height:340px}
.lejant{display:flex;flex-wrap:wrap;gap:6px 14px;font-size:13px;color:var(--mut);margin-top:8px}
.lejant i{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:5px;vertical-align:-1px}
#setbilgi{color:var(--fg)}
.iki{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:22px}
.scroll{overflow-x:auto}
table{border-collapse:collapse;width:100%;font-size:13px;font-variant-numeric:tabular-nums}
th,td{padding:6px 7px;border-bottom:1px solid var(--cizgi);text-align:right;white-space:nowrap}
th{color:var(--mut);font-weight:500;font-size:12px;vertical-align:bottom}
td:first-child,th:first-child{text-align:left;white-space:normal;min-width:12em}
tr.tik{cursor:pointer}tr.tik:hover td{background:var(--ana2)}
.ar{color:var(--yesil)}.ek{color:var(--kirmizi)}.test{color:var(--altin)}
.ay{display:grid;grid-template-columns:auto minmax(0,1fr) 4.5em;gap:3px 10px;font-size:13px;align-items:center}
.ay .bar{height:12px;position:relative;background:linear-gradient(var(--cizgi),var(--cizgi)) 50% 0/1px 100% no-repeat}.ay .bar i{position:absolute;top:0;height:100%;border-radius:2px}
.ay .v{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
details{margin-top:6px}summary{cursor:pointer;color:var(--ana);min-height:32px}
.yontem p{color:var(--mut)}
@media(max-width:860px){.iki{grid-template-columns:minmax(0,1fr)}}
@media(max-width:600px){#grafik{height:56vh}.rk b{font-size:20px}th,td{padding:6px 4px}}
</style></head><body>
<div class="band">
<h1 id="baslik">__COIN__ 15m: %1-1.5'lik hareketlerden önce hangi sinyaller geliyor?</h1>
<p class="mut" id="altbaslik">Yükleniyor…</p>
<ul class="ozet" id="ozet"></ul>
<div class="rakam" id="rakam"></div>
<div class="panel">
<div class="setler" id="setler" role="group" aria-label="Grafikte gösterilen koşul"></div>
<div id="grafik"></div>
<div class="lejant"><span><i style="background:var(--yesil)"></i>hedef</span><span><i style="background:var(--kirmizi)"></i>stop</span><span><i style="background:var(--gri)"></i>başabaş / zaman stopu</span><span><i style="background:var(--altin)"></i>test dönemi başlangıcı</span><span>▲ long ▼ short</span><span id="setbilgi"></span></div>
</div>
</div>
<div class="band iki">
<div><h2>Seçili koşulun aylık sonucu</h2><p class="mut k">İşlem başına net % toplamı (sabit büyüklük, bileşik değil). Parantez: işlem sayısı. Altın renkli aylar test dönemi.</p><div class="ay" id="aylik"></div></div>
<div><h2>Son işlemler</h2><p class="mut k">Satıra tıkla, grafik o işleme gider.</p><div class="scroll"><table id="islemler"></table></div></div>
</div>
<div class="band"><h2>Önceden seçilen koşullar, beş farklı çıkışla</h2><p class="mut k" id="hipnot"></p><div class="scroll"><table id="hip"></table></div></div>
<div class="band iki">
<div><h2>Hareketi haber veren sinyaller</h2><p class="mut k" id="harnot"></p><div class="scroll"><table id="har"></table></div></div>
<div><h2>Yön ipuçları zayıf</h2><p class="mut k" id="yonnot"></p><div class="scroll"><table id="yon"></table></div></div>
</div>
<div class="band"><h2>Kör tarama: eğitimin en iyileri testte dağılıyor</h2><p class="mut k" id="kombnot"></p>
<div class="iki"><div class="scroll"><table id="komb_long"></table></div><div class="scroll"><table id="komb_short"></table></div></div>
<details><summary>Tüm tekli sinyaller (işlem simülasyonu)</summary><div class="iki"><div class="scroll"><table id="tek_long"></table></div><div class="scroll"><table id="tek_short"></table></div></div></details></div>
<div class="band yontem"><h2>Yöntem ve sınırlar</h2><div id="yontem"></div></div>
<script type="application/json" id="veri">__VERI__</script>
<script src="https://unpkg.com/lightweight-charts@4.1.3/dist/lightweight-charts.standalone.production.js"></script>
<script>
{
const V=JSON.parse(document.getElementById('veri').textContent);
const E=s=>String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const $=id=>document.getElementById(id);
const f=(x,d=2)=>x==null||isNaN(x)?'–':(+x).toFixed(d);
const fs=(x,d=2)=>x==null||isNaN(x)?'–':(x>0?'+':'')+(+x).toFixed(d);
const renk=x=>x>0?'ar':x<0?'ek':'';
const ea=V.etiket, sinir=V.egitim_sinir, AC=V.ana_cikis;
const tarih=ms=>new Date(ms).toISOString().slice(0,16).replace('T',' ');
const maliyet=(ea.komisyon+ea.kayma)*200;
if(V.yorum.baslik)$('baslik').textContent=V.yorum.baslik;
$('ozet').innerHTML=(V.yorum.ozet||[]).map(x=>`<li>${E(x)}</li>`).join('');
$('altbaslik').textContent=`${V.coin}USDT perpetual, 15 dakikalık mumlar, ${f(V.ay.egitim+V.ay.test,1)} ay (eğitim ilk ${f(V.ay.egitim,1)} ay, test son ${f(V.ay.test,1)} ay). Ana çıkış: hedef +%${f(ea.hedef*100,1)}, stop ${ea.sl_atr}×ATR, %${f(ea.be_tetik*100,2)} kârda başabaş, en fazla ${ea.pencere/4} saat. Maliyet gidiş-dönüş %${f(maliyet,2)}.`;
// --- rakamlar
const yt=V.yon_taban, H=V.hipotezler, taban=H[0].cikis[AC];
const har=[...V.yon].filter(r=>r.egitim.n>=300).sort((a,b)=>Math.min(b.egitim.hareket,b.test.hareket)-Math.min(a.egitim.hareket,a.test.hareket));
const ust=(r,b,y)=>r[b][y]==null?null:r[b][y]-(y==='long'?yt[b].yukari:100-yt[b].yukari);
const yonl=[];for(const r of V.yon)for(const y of ['long','short'])if(r.egitim[y+'_n']>=150&&r.test[y+'_n']>=60)yonl.push({r,y,e:ust(r,'egitim',y),t:ust(r,'test',y)});
yonl.sort((a,b)=>Math.min(b.e,b.t)-Math.min(a.e,a.t));
const kl=V.kombinasyon.long.slice(0,5),ks=V.kombinasyon.short.slice(0,5),kt=[...kl,...ks];
const kotu=kt.filter(k=>(k.test.islem.ort??0)<0).length;
$('rakam').innerHTML=[
 [`${fs(taban.test.ort)}%`,`her mumda girince işlem başına net (test). Maliyet %${f(maliyet,2)}: maliyet öncesi ≈ 0`],
 [`%${f(yt.egitim.hareket,0)} → %${f(har[0].egitim.hareket,0)}`,`6 saatte ±%${f(ea.hedef*100,1)} hareket olasılığı: tüm mumlar → "${har[0].ad}" sonrası`],
 [`+${f(Math.min(yonl[0].e,yonl[0].t),1)} puan`,`en tutarlı yön ipucu (${yonl[0].y==='long'?yonl[0].r.ad_long:yonl[0].r.ad_short}); başa baş için ≈ +${f(maliyet/ea.hedef/2,1)} gerekir`],
 [`${kotu} / ${kt.length}`,`eğitimin en iyi kombinasyonundan testte eksiye dönen (${V.denenen_kombinasyon} denendi)`]
].map(([b,s])=>`<div class="rk"><b>${E(b)}</b><span>${E(s)}</span></div>`).join('');
// --- setler
const setler=[];
H.slice(1).forEach(h=>setler.push({ad:h.ad,alt:'önceden seçilen',L:h.islemler.long,S:h.islemler.short,ist:h.cikis[AC]}));
for(const y of ['long','short']){const k=V.kombinasyon[y][0];if(k&&k.islemler)setler.push({ad:k.gad.join(' + '),alt:`kör tarama #1 ${y}`,L:y==='long'?k.islemler:[],S:y==='short'?k.islemler:[],ist:{egitim:k.egitim.islem,test:k.test.islem}})}
$('setler').innerHTML=setler.map((s,i)=>`<button type="button" data-i="${i}" aria-pressed="${i===0}">${E(s.ad)}<small>${E(s.alt)}</small></button>`).join('');
const cv=n=>{const d=document.createElement('span');d.style.color=`var(${n})`;document.body.appendChild(d);const c=getComputedStyle(d).color;d.remove();return c};
const R={mut:cv('--mut'),cizgi:cv('--cizgi'),yesil:cv('--yesil'),kirmizi:cv('--kirmizi'),gri:cv('--gri'),altin:cv('--altin'),kart:cv('--kart')};
const ch=LightweightCharts.createChart($('grafik'),{autoSize:true,layout:{background:{color:R.kart},textColor:R.mut,fontFamily:'Inter, system-ui, sans-serif'},
 grid:{vertLines:{color:R.cizgi},horzLines:{color:R.cizgi}},timeScale:{timeVisible:true,secondsVisible:false,borderColor:R.cizgi},rightPriceScale:{borderColor:R.cizgi},crosshair:{mode:0}});
const ser=ch.addCandlestickSeries({upColor:R.yesil,downColor:R.kirmizi,borderVisible:false,wickUpColor:R.yesil,wickDownColor:R.kirmizi});
const M=V.mum;ser.setData(M.t.map((t,i)=>({time:t,open:M.o[i],high:M.h[i],low:M.l[i],close:M.c[i]})));
const AD={1:'hedef','-1':'stop',0:'başabaş',2:'zaman'};
const rk2=so=>so===1?R.yesil:so===-1?R.kirmizi:R.gri;
function goster(i){
 const s=setler[i];if(!s)return;
 document.querySelectorAll('#setler button').forEach(b=>b.setAttribute('aria-pressed',String(+b.dataset.i===i)));
 const tum=[...s.L.map(x=>[...x,1]),...s.S.map(x=>[...x,-1])].sort((a,b)=>a[0]-b[0]);
 const mk=tum.map(([g,so,,,,,y])=>({time:g/1000-900,position:y>0?'belowBar':'aboveBar',shape:y>0?'arrowUp':'arrowDown',color:rk2(so),size:1}));
 mk.push({time:sinir/1000,position:'aboveBar',shape:'square',color:R.altin,text:'test',size:2});
 mk.sort((a,b)=>a.time-b.time);ser.setMarkers(mk);
 const e=s.ist.egitim,t=s.ist.test;
 $('setbilgi').textContent=`eğitim ${e.n} işlem, ort ${fs(e.ort,3)}% · test ${t.n} işlem, ort ${fs(t.ort,3)}%`;
 const ay={};for(const [g,,net] of tum){const k=new Date(g).toISOString().slice(0,7);(ay[k]=ay[k]||[0,0,g>=sinir])[0]+=net;ay[k][1]++}
 const kk=Object.keys(ay).sort();const mx=Math.max(1,...kk.map(k=>Math.abs(ay[k][0])));
 $('aylik').innerHTML=kk.map(k=>{const [v,n,ts]=ay[k];const w=Math.abs(v)/mx*50;
  return `<span class="${ts?'test':''}">${k} <span class="mut">(${n})</span></span><div class="bar"><i style="left:${v>=0?50:50-w}%;width:${w}%;background:var(${v>=0?'--yesil':'--kirmizi'})"></i></div><span class="v ${renk(v)}">${fs(v,1)}%</span>`}).join('');
 const son=tum.slice(-30).reverse();
 $('islemler').innerHTML=`<thead><tr><th>Giriş (UTC)</th><th>Yön</th><th>Sonuç</th><th>Net %</th><th>En iyi %</th><th>Stop %</th><th>Süre</th></tr></thead><tbody>`+
  son.map(([g,so,net,c,mfe,slm,y])=>`<tr class="tik" data-g="${g}"><td>${tarih(g)}${g>=sinir?' <span class="test">test</span>':''}</td><td class="${y>0?'ar':'ek'}">${y>0?'long':'short'}</td><td>${AD[so]}</td><td class="${renk(net)}">${fs(net)}</td><td>${f(mfe)}</td><td>${f(slm)}</td><td>${Math.round((c-g)/60000)+1} dk</td></tr>`).join('')+'</tbody>';
 const bit=M.t[M.t.length-1];ch.timeScale().setVisibleRange({from:bit-86400*4,to:bit});
}
$('setler').addEventListener('click',e=>{const b=e.target.closest('button');if(b)goster(+b.dataset.i)});
$('islemler').addEventListener('click',e=>{const r=e.target.closest('tr.tik');if(!r)return;const g=+r.dataset.g/1000;ch.timeScale().setVisibleRange({from:g-3600*12,to:g+3600*12})});
goster(0);
// --- hipotez tablosu
const CK=Object.keys(H[0].cikis);
$('hipnot').textContent=`Hücre: işlem başına net % (long + short birlikte), eğitim | test. Koşullar taramadan önce piyasa mantığıyla seçildi; long adı yazılı, short tarafı aynası (ör. aralığın alt %20'si, 4s fiyat<EMA50). Artıya geçen tek hücre olursa bile karşı dönemde tutmuyorsa şanstır.`;
$('hip').innerHTML=`<thead><tr><th>Koşul</th>${CK.map(c=>`<th>${E(c)}</th>`).join('')}<th>n (ana, eğt|test)</th></tr></thead><tbody>`+
 H.map(h=>`<tr><td>${E(h.ad)}<br><span class="mut">${E(h.long_ad||'koşul yok')}</span></td>${CK.map(c=>{const x=h.cikis[c];return `<td><span class="${renk(x.egitim.ort)}">${fs(x.egitim.ort,3)}</span> | <span class="${renk(x.test.ort)}">${fs(x.test.ort,3)}</span></td>`}).join('')}<td>${h.cikis[AC].egitim.n} | ${h.cikis[AC].test.n}</td></tr>`).join('')+'</tbody>';
// --- hareket
$('harnot').textContent=`Koşuldan sonraki ${ea.pencere/4} saatte, girişten ±%${f(ea.hedef*100,1)} uzağa gidilme olasılığı (yön fark etmez). Tüm mumlar: eğitim %${f(yt.egitim.hareket,1)}, test %${f(yt.test.hareket,1)}. Bu sinyaller "büyük hareket geliyor" der, yönünü söylemez.`;
$('har').innerHTML=`<thead><tr><th>Sinyal (long adıyla)</th><th>Eğt %</th><th class="test">Test %</th><th>Yukarı önce (eğt | test)</th></tr></thead><tbody>`+
 `<tr><td><b>Tüm mumlar</b></td><td>${f(yt.egitim.hareket,1)}</td><td>${f(yt.test.hareket,1)}</td><td>${f(yt.egitim.yukari,1)} | ${f(yt.test.yukari,1)}</td></tr>`+
 har.slice(0,12).map(r=>`<tr><td>${E(r.ad)} <span class="mut">${E(r.grup)}</span></td><td>${f(r.egitim.hareket,1)}</td><td>${f(r.test.hareket,1)}</td><td>${f(r.egitim.long,1)} | ${f(r.test.long,1)}</td></tr>`).join('')+'</tbody>';
// --- yon
$('yonnot').textContent=`Hareket geldiyse önce sinyalin yönünde mi geldi? Değer: taban orana göre fark (puan). Taban: yukarı önce eğitimde %${f(yt.egitim.yukari,1)}, testte %${f(yt.test.yukari,1)} (test döneminde piyasa düştü). Maliyeti karşılamak için simetrik ±%${f(ea.hedef*100,1)}'te en az %${f(50+maliyet/ea.hedef/2,1)} isabet gerekir.`;
$('yon').innerHTML=`<thead><tr><th>Sinyal</th><th>Yön</th><th>Eğt fark</th><th class="test">Test fark</th><th>n (eğt | test)</th></tr></thead><tbody>`+
 yonl.slice(0,12).map(o=>`<tr><td>${E(o.y==='long'?o.r.ad_long:o.r.ad_short)}</td><td class="${o.y==='long'?'ar':'ek'}">${o.y}</td><td class="${renk(o.e)}">${fs(o.e,1)}</td><td class="${renk(o.t)}">${fs(o.t,1)}</td><td>${o.r.egitim[o.y+'_n']} | ${o.r.test[o.y+'_n']}</td></tr>`).join('')+'</tbody>';
// --- komb + tekli
const hucre=o=>!o||!o.n?'<td>–</td><td>–</td><td>–</td>':`<td>${o.n}</td><td>${f(o.hedef,1)}</td><td class="${renk(o.ort)}">${fs(o.ort,3)}</td>`;
for(const y of ['long','short']){
 const Y=y==='long'?'LONG':'SHORT';
 $('komb_'+y).innerHTML=`<thead><tr><th>${Y} kombinasyonu</th><th>Eğt n</th><th>hedef%</th><th>ort%</th><th class="test">Test n</th><th class="test">hedef%</th><th class="test">ort%</th></tr></thead><tbody>`+
  V.kombinasyon[y].slice(0,10).map(k=>`<tr><td>${E(k.gad.join(' + '))}</td>${hucre(k.egitim.islem)}${hucre(k.test.islem)}</tr>`).join('')+'</tbody>';
 const tb=V.taban[y];
 $('tek_'+y).innerHTML=`<thead><tr><th>${Y} sinyali</th><th>Kaldıraç</th><th>Eğt n</th><th>hedef%</th><th>ort%</th><th class="test">Test n</th><th class="test">hedef%</th><th class="test">ort%</th></tr></thead><tbody>`+
  `<tr><td><b>Taban (her mumda gir)</b></td><td>1.00</td>${hucre(tb.egitim.islem)}${hucre(tb.test.islem)}</tr>`+
  V.tekli[y].map(x=>`<tr><td>${E(x.gad)} <span class="mut">${E(x.grup)}</span></td><td>${f(x.kaldirac)}</td>${hucre(x.egitim.islem)}${hucre(x.test.islem)}</tr>`).join('')+'</tbody>';
}
$('kombnot').textContent=`${V.denenen_kombinasyon} adet 2'li/3'lü kombinasyon, eğitim döneminde t-skoruna (ortalama ÷ sapma × √n) göre sıralandı; test sütunları bu seçimden sonra bir kez ölçüldü. Ana çıkış ayarıyla. "Kaldıraç" (alttaki tabloda): sinyal varken mumların hedefe ulaşma oranı ÷ tüm mumlarınki.`;
$('yontem').innerHTML=[
 'Sinyal mum kapanışında, sadece kapanmış mumlarla hesaplanır; giriş o mumun kapanış fiyatından yapılır (botla aynı kural). Üst zaman dilimi ve BTC değerleri, 15m mum kapandığı anda kapanmış en son mumdan alınır.',
 'İşlemin yolu 1 dakikalık mumlarla izlenir; aynı dakikada hem stop hem hedef görülürse stop sayılır. Başabaş, tetiklendiği dakikadan sonra geçerli olur ve stopu girişin maliyet kadar üstüne (net ≈ 0) taşır. Stop mesafesi ATR(14)×kat, %0.5 ile %2.5 arasında sınırlı.',
 'İşlem simülasyonu: koşul gelince gir, o yöndeki pozisyon kapanmadan yeni giriş yok. Long ve short ayrı ayrı simüle edilir. Getiriler işlem başına %, sabit büyüklükle toplanır (bileşik değil).',
 'Dahil olmayanlar: funding ücreti, emir defteri derinliği, gerçek kayma (tahmini %0.02 alındı). Tek coin (SOL) ve tek yıl; başka coinlerde ya da başka piyasa döneminde sonuç farklı olabilir.'
].map(x=>`<p>${E(x)}</p>`).join('');
}
</script></body></html>"""

if __name__ == "__main__":
    olustur(sys.argv[1] if len(sys.argv) > 1 else "SOL")
