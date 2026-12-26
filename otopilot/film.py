"""Senaryodaki sahneleri tek tek kaydedip geçişlerle Reels videosuna birleştirir.

Sahne türleri:
  kart     — kendi şablonumuz (sablon/kart.html): kapak, liste, izgara, urun, rakam, telefon, cta, hikaye
  sayfa    — gerçek bir web sayfası (url ya da yerel html) + isteğe bağlı eylemler, üst yazı, kaydırma
"""
from __future__ import annotations

import base64
import functools
import json
import os
import random
import re
import subprocess
from pathlib import Path

from .kayit import kaydet, tikla, yeni_sayfa
from .ortak import FONT, KOK, SABLON, log

GECIS = 0.35  # saniye, sahneler arası çapraz geçiş


@functools.cache
def _font_b64() -> str:
    return base64.b64encode((FONT / "Montserrat.ttf").read_bytes()).decode()


def _marka_js(marka: dict) -> dict:
    alan = ("ad", "site_kisa", "cta", "renk")
    m = {k: marka[k] for k in alan}
    for k in ("tema", "slogan", "kaydet_cta", "zemin_bulanik"):  # 2026-12-10: marka teması + sonda kaydet/gönder çağrısı
        if marka.get(k):
            m[k] = marka[k]
    m["logo_yol"] = Path(marka["logo_yol"]).as_uri()
    m["maskot_yol"] = Path(marka["maskot_yol"]).as_uri() if marka.get("maskot_yol") else ""
    return m


# 2026-12-24: CSS arka plan görselleri (kapak/açılış zemini) document.images'ta yok; eskiden beklenmiyordu. Uzak görsel geç
# gelirse ilk sahne düz renk zeminle kaydediliyordu (testte SGB açılışı fotoğrafsız çıktı, kalite denetimi %79 boş kare buldu).
ARKA_GORSEL_JS = r"""async (sinir) => {
  const urls = new Set();
  for (const el of document.querySelectorAll('*')) {
    for (const m of getComputedStyle(el).backgroundImage.matchAll(/url\(["']?([^"')]+)["']?\)/g)) urls.add(m[1]);
  }
  const yukle = u => new Promise(r => { const i = new Image(); i.onload = () => i.decode().then(() => r(true), () => r(true));
    i.onerror = () => r(false); i.src = u; });
  const zaman = new Promise(r => { const t0 = Date.now(); const bak = () => Date.now() - t0 > sinir ? r('zaman') : requestAnimationFrame(bak); bak(); });
  const sonuc = await Promise.race([Promise.all([...urls].map(yukle)), zaman]);
  return sonuc === 'zaman' ? -1 : sonuc.filter(x => !x).length;
}"""


def _arka_gorseller(sayfa) -> int:
    """Arka plan görselleri yüklenene kadar bekler; yüklenemeyen sayısı (-1: zaman aşımı). Hata kaydı tutar, durdurmaz."""
    try:
        return int(sayfa.evaluate(ARKA_GORSEL_JS, 20000))
    except Exception as e:  # noqa: BLE001
        log(f"film: arka plan görseli beklenemedi ({type(e).__name__})")
        return 0


def _yerel_gorseller(sahne: dict, klasor: Path) -> dict:
    """Uzak (https) sahne görsellerini önce diske indirir (2 deneme), sahnede yerel dosya adresiyle değiştirir. Tarayıcının
    CSS arka plan isteği bir kez düşünce aynı belgede yeniden denenmiyor (testte SGB açılışı fotoğrafsız çıktı). İnemeyen
    görsel eski adresiyle kalır."""
    import hashlib

    import requests

    from .ortak import UA

    def indir(u):
        if not (isinstance(u, str) and u.startswith(("http://", "https://"))):
            return u
        uzanti = Path(u.split("?")[0]).suffix.lower()
        hedef = klasor / "_gorsel" / (hashlib.sha1(u.encode()).hexdigest()[:16] + (uzanti if uzanti in (".jpg", ".jpeg", ".png", ".webp") else ".img"))
        if hedef.exists() and hedef.stat().st_size > 0:
            return hedef.as_uri()
        for _ in range(2):
            try:
                r = requests.get(u, timeout=20, headers={"User-Agent": UA})
                if r.ok and r.content and r.headers.get("content-type", "image").startswith("image"):
                    hedef.parent.mkdir(parents=True, exist_ok=True)
                    hedef.write_bytes(r.content)
                    return hedef.as_uri()
            except Exception:  # noqa: BLE001
                pass
        return u

    s = dict(sahne)
    for k in ("gorsel", "gorsel2", "zemin"):
        if s.get(k):
            s[k] = indir(s[k])
    if isinstance(s.get("gorseller"), list):
        s["gorseller"] = [indir(u) for u in s["gorseller"]]
    return s


def kart_klip(tarayici, sahne: dict, marka: dict, cikti: Path) -> Path:
    try:
        sahne = _yerel_gorseller(sahne, cikti.parent)
    except Exception as e:  # noqa: BLE001
        log(f"film: görseller önceden indirilemedi ({type(e).__name__})")
    sablon = (SABLON / "kart.html").read_text(encoding="utf-8")
    sahne_js = json.dumps(sahne, ensure_ascii=False).replace('"yerel:', '"' + KOK.as_uri() + '/')  # önbellekteki yerel görseller
    enjekte = f"<script>window.SAHNE={sahne_js};window.MARKA={json.dumps(_marka_js(marka), ensure_ascii=False)};</script>"
    html = sablon.replace('<div id="kok"></div>', '<div id="kok"></div>' + enjekte)
    gecici = SABLON / f".sahne-{cikti.stem}.html"  # göreli font yolu için şablon klasöründe
    gecici.write_text(html, encoding="utf-8")
    sayfa = yeni_sayfa(tarayici)
    try:
        sayfa.goto(gecici.as_uri(), wait_until="load")
        sayfa.evaluate("document.fonts.ready")
        sayfa.wait_for_function("[...document.images].every(i => i.complete)", timeout=30000)
        eksik = _arka_gorseller(sayfa)
        if eksik:   # bir kez sayfayı yeniden yükleyip dene (ilk karede düz zemin kalmasın)
            log(f"film: {eksik if eksik > 0 else 'bazı'} arka plan görseli yüklenemedi; sahne yeniden yükleniyor")
            sayfa.reload(wait_until="load")
            sayfa.evaluate("document.fonts.ready")
            sayfa.wait_for_function("[...document.images].every(i => i.complete)", timeout=30000)
            if _arka_gorseller(sayfa):
                log("film: arka plan görseli yine yüklenemedi (sahne görselsiz zeminle kaydedilir)")
        return kaydet(sayfa, cikti, sahne.get("sure", 3), sifirdan=True)
    finally:
        sayfa.context.close()
        gecici.unlink(missing_ok=True)


UST_YAZI_JS = """
([metin, ana, font, konum, buyuk]) => {
  if (!document.getElementById('__otf')) {
    try {  // CSP font-src'ye takılmamak için yazı tipini bellekten yükle
      const b = Uint8Array.from(atob(font), c => c.charCodeAt(0));
      const ff = new FontFace('OTM', b.buffer, { weight: '100 900' }); document.fonts.add(ff); ff.load();
    } catch (e) {}
    const st = document.createElement('style'); st.id = '__otf';
    st.textContent = `
    .__ust{position:fixed;left:18px;right:18px;z-index:2147483647;display:flex;justify-content:center;pointer-events:none}
    .__ust span{font-family:OTM,sans-serif;font-weight:800;font-size:19px;line-height:1.2;color:#fff;background:${ana};padding:10px 15px;border-radius:14px;
      box-shadow:0 10px 30px rgba(0,0,0,.35);text-align:center;text-wrap:balance;animation:__g .5s cubic-bezier(.2,.8,.2,1) both}
    @keyframes __g{from{opacity:0;transform:translateY(-14px) scale(.96)}to{opacity:1;transform:none}}
    .__ust.__buyuk{left:16px;right:16px}
    .__ust.__buyuk span{font-size:33px;font-weight:900;line-height:1.08;letter-spacing:-.01em;padding:14px 20px 16px;border-radius:16px;
      box-shadow:0 14px 40px rgba(0,0,0,.45);animation:none}`;
    document.head.appendChild(st);
  }
  document.querySelectorAll('.__ust').forEach(e => e.remove());
  if (!metin) return;
  const d = document.createElement('div'); d.className = buyuk ? '__ust __buyuk' : '__ust';   // büyük: açılış kancası, 0. karede tam görünür
  d.style[konum === 'alt' ? 'bottom' : 'top'] = konum === 'alt' ? '170px' : '92px';
  const s = document.createElement('span'); s.textContent = metin; d.appendChild(s);
  document.body.appendChild(d);
}
"""


def ust_yazi(sayfa, metin: str | None, marka: dict, konum: str = "ust", buyuk: bool = False) -> None:
    sayfa.evaluate(UST_YAZI_JS, [metin or "", marka["renk"]["ana"], _font_b64(), konum, buyuk])


KAZI_RECT_JS = """() => { const c = document.querySelector('[data-dd-kazi]'); if (!c || !c.offsetParent) return null;
  const r = c.getBoundingClientRect(); return r.width > 20 ? [r.left, r.top, r.width, r.height] : null; }"""
KAZI_BAS, KAZI_BIT, KAZI_AC = 0.15, 1.9, 2.4   # sn: kazıma 0,15'te başlar (ilk karede kapalı kalp), 2,4'te davetiye açılır


def kazima_eylemleri(kutu: list[float], fps: int = 30) -> dict[float, object]:
    """2026-12-24 (Davetiyeler): kazı-kazan kalpli davetiyede sürpriz videonun merakıdır. Kalp 0. karede kapalı görünür,
    kazıma hareketi hemen başlar (gerçek fare sürüklemesi, sayfanın kendi kazıma kodu çalışır). Yol, sayfanın kendi
    otomatik kazıma yolunun aynısıdır (merkezden dışa sarmal)."""
    import math
    x0, y0, w, h = kutu
    n = int((KAZI_BIT - KAZI_BAS) * fps)
    ey: dict[float, object] = {}
    for i in range(n + 1):
        u = i / n * 5.5
        x = x0 + w / 2 + math.cos(u * 3) * w * .34 * (1 - u / 7)
        y = y0 + h / 2 + math.sin(u * 2) * h * .32
        t = KAZI_BAS + i / fps + 2e-6

        def adim(s, x=x, y=y, ilk=i == 0):
            s.mouse.move(x, y, steps=3)
            if ilk:
                s.mouse.down()
        ey[t] = adim
    ey[KAZI_BIT + 0.04] = lambda s: s.mouse.up()
    return ey


def _eylem(e: dict, marka: dict):
    """Senaryodaki eylem sözlüğünü sayfa fonksiyonuna çevirir."""
    if "tikla" in e:
        return lambda s: tikla(s, e["tikla"])
    if "odak" in e:
        return lambda s: s.get_by_label(e["odak"]).first.evaluate("el => { el.focus(); el.select && el.select(); }")
    if "tus" in e:
        return lambda s: s.keyboard.type(e["tus"])
    if "sil" in e:
        return lambda s: s.keyboard.press("Backspace")
    if "ust_yazi" in e:
        return lambda s: ust_yazi(s, e["ust_yazi"], marka, e.get("konum", "ust"))
    if "js" in e:
        return lambda s: s.evaluate(e["js"])
    raise ValueError(f"bilinmeyen eylem: {e}")


def yazma_eylemleri(baslangic: float, alan: str, metin: str, hiz: float = 0.07) -> list[dict]:
    """Bir form alanını temizleyip metni harf harf yazan eylem listesi."""
    ey = [{"t": baslangic, "odak": alan}, {"t": baslangic + 0.02, "js": "document.execCommand && document.execCommand('delete')"}]
    for i, h in enumerate(metin):
        ey.append({"t": baslangic + 0.1 + i * hiz, "tus": h})
    return ey


def sayfa_klip(tarayici, sahne: dict, marka: dict, cikti: Path) -> Path:
    sayfa = yeni_sayfa(tarayici)
    try:
        if sahne.get("html_yol"):
            sayfa.goto(Path(sahne["html_yol"]).as_uri(), wait_until="load")
        else:
            yanit = sayfa.goto(sahne["url"], wait_until="networkidle", timeout=60000)
            if yanit and yanit.status >= 400:
                raise RuntimeError(f"sayfa {yanit.status}: {sahne['url']}")
        for metin in sahne.get("once_tikla", []):
            tikla(sayfa, metin)
            sayfa.wait_for_timeout(400)
        for js in sahne.get("once_js", []):
            sayfa.evaluate(js)
        if sahne.get("kaydir"):
            sayfa.evaluate("document.documentElement.style.scrollBehavior='auto'; document.body.style.scrollBehavior='auto'")
            sayfa.wait_for_timeout(300)
        sayfa.wait_for_timeout(int(sahne.get("bekle", 0.6) * 1000))
        if sahne.get("kanca_buyuk"):
            ust_yazi(sayfa, sahne["kanca_buyuk"], marka, "ust", buyuk=True)
        elif sahne.get("ust_yazi"):
            ust_yazi(sayfa, sahne["ust_yazi"], marka, sahne.get("ust_konum", "ust"))
        liste = list(sahne.get("eylemler", []))
        kazi = None
        if sahne.get("kazi_oto"):
            try:
                kutu = sayfa.evaluate(KAZI_RECT_JS)
                if kutu:
                    kazi = kazima_eylemleri(kutu)
                    # sayfanın açma düğmesine kazıma bittikten sonra basılır (kazıma yarım kalsa da davetiye açılır)
                    liste = [{**e, "t": max(e["t"], KAZI_AC)} if "tikla" in e else e for e in liste]
                    log("film: kazı-kazan kalp bulundu, kazıma 0,15 sn'de başlıyor")
            except Exception as e:  # noqa: BLE001
                log(f"film: kazıma alanı okunamadı ({type(e).__name__})")
        eylemler = {}
        for i, e in enumerate(liste):
            eylemler[e["t"] + i * 1e-6] = _eylem(e, marka)
        if kazi:
            eylemler.update(kazi)
        her_kare = None
        if sahne.get("kaydir"):
            sure = sahne["sure"]
            en_cok = sayfa.evaluate("document.documentElement.scrollHeight - innerHeight")
            hedef = min(en_cok * sahne.get("kaydir_oran", 0.7), sahne.get("kaydir_px", 2600))
            bas = sahne.get("kaydir_bas", 0.6)

            def her_kare(t, sayfa=sayfa):
                x = min(1, max(0, (t - bas) / max(0.1, sure - bas - 0.4)))
                y = hedef * (x * x * (3 - 2 * x))  # yumuşak başla/bitir
                sayfa.evaluate("y => window.scrollTo(0, y)", y)
        return kaydet(sayfa, cikti, sahne.get("sure", 4), eylemler=eylemler, her_kare=her_kare)
    finally:
        sayfa.context.close()


def _sure(yol: Path) -> float:
    c = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(yol)],
                       capture_output=True, text=True, check=True)
    return float(c.stdout.strip())


def muzik_sec(tohum: str) -> Path | None:
    parcalar = sorted((KOK / "muzik").glob("*.mp3")) if (KOK / "muzik").exists() else []
    if not parcalar:
        return None
    return random.Random(tohum).choice(parcalar)


GECIS_TURLERI = {"koyu": "fadeblack", "acik": "fadewhite", "yumusak": "fade"}


def birlestir(klipler: list[Path], cikti: Path, muzik: Path | None = None, hazir_ses: Path | None = None,
              gecis: str | None = None) -> Path:
    """gecis (markalar/<kod>.yaml 'gecis', açılış standardı açıkken): 'koyu' = kısa karartmalı geçiş. 2026-12-24 MarkaKarnem:
    çapraz geçişte iki yazılı katman (liste kartı + site) üst üste görünüyordu; karartmada iki katman aynı anda görünmez."""
    sureler = [_sure(k) for k in klipler]
    tur = GECIS_TURLERI.get(str(gecis or ""), "fade")
    girdiler = []
    for k in klipler:
        girdiler += ["-i", str(k)]
    filtre, onceki, ofset = [], "[0:v]", 0.0
    for i in range(1, len(klipler)):
        ofset += sureler[i - 1] - GECIS
        etiket = f"[v{i}]"
        filtre.append(f"{onceki}[{i}:v]xfade=transition={tur}:duration={GECIS}:offset={ofset:.3f}{etiket}")
        onceki = etiket
    toplam = sum(sureler) - GECIS * (len(klipler) - 1)
    if not filtre:
        filtre.append("[0:v]null[v0]")
        onceki = "[v0]"
    si = len(klipler)
    if hazir_ses:  # seslendirme + müzik miksi hazır (ses.miks): seviyesine dokunulmaz
        ses_girdi = ["-i", str(hazir_ses)]
        # sınırlayıcı: AAC kodlamada bile tepe -1 dBFS'yi aşamaz (cızırtı/kırpılma olmaz)
        filtre.append(f"[{si}:a]apad,atrim=0:{toplam:.3f},afade=t=out:st={max(0, toplam - 0.3):.3f}:d=0.3,"
                      f"alimiter=limit=0.84:attack=2:release=50:level=false,volume=0.95[a]")
    else:
        ses_girdi = ["-i", str(muzik)] if muzik else ["-f", "lavfi", "-t", f"{toplam:.3f}", "-i", "anullsrc=r=44100:cl=stereo"]
        filtre.append(f"[{si}:a]atrim=0:{toplam:.3f},afade=t=in:d=0.4,afade=t=out:st={max(0, toplam - 1.2):.3f}:d=1.2,volume=0.6[a]")
    komut = ["ffmpeg", "-y", "-loglevel", "error", *girdiler, *ses_girdi,
             "-filter_complex", ";".join(filtre), "-map", onceki, "-map", "[a]",
             "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p", "-r", "30",
             "-profile:v", "high", "-level", "4.1", "-maxrate", "8M", "-bufsize", "16M",
             "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-t", f"{toplam:.3f}", "-movflags", "+faststart", str(cikti)]
    subprocess.run(komut, check=True)
    log(f"film: {cikti} {toplam:.1f}s")
    return cikti


def klip_uret(tarayici, sahne: dict, marka: dict, cikti: Path) -> Path:
    if sahne["tur"] == "kart":
        return kart_klip(tarayici, sahne, marka, cikti)
    return sayfa_klip(tarayici, sahne, marka, cikti)


SES_ONCE = 0.25   # sahne açıldıktan sonra konuşmanın başlama payı (sn)
SES_SONRA = 0.45  # konuşma bittikten sonra sahnenin kalma payı (sn)
EN_UZUN_SAHNE = 8.0
SON_PAY = 2.0     # son konuşmadan sonra müziğin yavaşça sönmesi için (2026-11-23: "ses bir anda gidiyor")


YAZI_TIPLERI = ("kapak", "liste", "rakam")


def _yazi_sahnelerine_gorsel(tarayici, sahneler: list[dict], klasor: Path, ad: str) -> None:
    """2026-12-10: Instagram "çoğunluğu yazı olan" Reels'i önermez (MarkaKarnem: 4 sahnenin 3'ü düz zeminde yazı, erişim 5-15).
    Görseli olmayan kapak/liste/rakam sahnelerine videodaki gerçek görüntüyü zemin yapar: senaryodaki ilk görsel,
    yoksa ilk sayfa sahnesinin (gerçek site/rapor) ekran görüntüsü. Alınamazsa sahne eskisi gibi kalır."""
    eksik = [s for s in sahneler if s.get("tur") == "kart" and s.get("tip") in YAZI_TIPLERI and not s.get("gorsel")]
    if not eksik:
        return
    kaynak = next((s["gorsel"] for s in sahneler if s.get("tur") == "kart" and s.get("gorsel")), None)
    if not kaynak:
        sayfa = next((s for s in sahneler if s.get("tur") == "sayfa"), None)
        if sayfa:
            try:
                from .kaynak import ekran_goruntusu
                url = Path(sayfa["html_yol"]).as_uri() if sayfa.get("html_yol") else sayfa["url"]
                kaynak = ekran_goruntusu(tarayici, url, klasor / f"{ad}-zemin.png", once_tikla=sayfa.get("once_tikla")).as_uri()
            except Exception as e:  # noqa: BLE001
                log(f"film: zemin görüntüsü alınamadı: {type(e).__name__}")
    if kaynak:
        for s in eksik:
            s["gorsel"] = kaynak
            s["ekran"] = True           # 2026-12-24: açılışta ekran görüntüsü keskin, kanca levhası kenardan bant
            s["zemin_bulanik"] = True   # 2026-12-18: yazılı ekran görüntüsü zemini bulanık (iki kat yazı olmasın)


# ---------------- açılış standardı (2026-12-24) ----------------
# Ölçüm (son 30 gün): izleme 2-4 sn, ilk saniyede kaydırılıyor. Kök neden kodda: ilk sahnenin zemini bulanık/karanlık
# (zemin_bulanik), kanca yazısı alt yarıda ve 0. karede durağan; davetiyelerde video ürün kaydının küçük etiketiyle
# açılıyor; ilk sesli cümle ekran kancasından farklı mesaj taşıyabiliyor. ACILIS=kapali ile eski davranış.

def acilis_acik(marka: dict | None = None) -> bool:
    """Açılış standardı açık mı? Öncelik: ACILIS=kapali (hepsi kapalı) > ACILIS_MARKALAR (virgüllü kod listesi; 'hepsi' /
    'yok') > markalar/<kod>.yaml 'acilis: false'. marka verilmezse yalnız genel bayrak okunur (geri uyum)."""
    if os.environ.get("ACILIS", "acik").strip().lower() in ("kapali", "0", "false", "hayir"):
        return False
    if marka is None:
        return True
    liste = os.environ.get("ACILIS_MARKALAR", "").strip().lower()
    if liste and liste != "hepsi":
        return liste != "yok" and str(marka.get("kod", "")).lower() in {k.strip() for k in liste.split(",")}
    return marka.get("acilis", True) is not False


# Oyun/bekletme kancası (2026-12-24 kullanıcı kararı: YASAK): "Sonuna kadar bakın", "... yakalayabilecek misiniz?",
# "son cümlesine dikkat", "o ayrıntıyı bulun". İzleyicinin derdini söylemez, vaat ettiği şey çoğu zaman videoda yok.
OYUN_KANCASI = re.compile(
    r"sonuna kadar|son(una)? (cümle|saniye|kısm)\w* (dikkat|bak|izle)|dikkat(le)? (izle|bak)|dikkat!|"
    r"(yakala|bul|fark ed|tahmin ed|gör|say)\w*(ebil|abil)\w* (mi|mı|mu|mü)\w*|"
    r"\bo (ayrıntı|detay|gizli|hata|sır)\w*.*\b(bul|yakala|gör)\w*|"
    r"\b(yakalayın|bulun|bulabilir misiniz|kaçırmayın)\b", re.I)


def oyun_kancasi(metin: str | None) -> bool:
    return bool(metin) and bool(OYUN_KANCASI.search(_kucuk(metin)))


_DOLGU = {"bir", "için", "icin", "ile", "bu", "şu", "ama", "gibi", "daha", "çok", "olan", "var", "yok", "mı", "mi", "mu", "mü",
          "siz", "sizin", "bunu", "her", "hiç", "nasıl", "neden", "kadar", "olarak", "değil", "ve", "veya", "da", "de"}


def _kucuk(s: str) -> str:
    return str(s or "").replace("I", "ı").replace("İ", "i").lower()


def _kokler(s: str) -> set[str]:
    """Kelime kökü yaklaşığı (ilk 5 harf): 'yorumu'/'yorum', 'bungalovun'/'bungalov' aynı sayılır."""
    return {w[:5] for w in re.findall(r"\w+", _kucuk(s)) if len(w) >= 3 and w not in _DOLGU}


def kanca_uyumu(ses: str, ekran: str) -> float:
    """İlk sesli cümle ile ekran kancasının ortak kök oranı (0-1). Kısa olan metnin köklerine göre."""
    a, b = _kokler(ses), _kokler(ekran)
    if not a or not b:
        return 0.0
    return len(a & b) / min(len(a), len(b))


def kanca_metni(cumle: str | None, en_cok_kelime: int = 10, en_cok_harf: int = 75) -> str | None:
    """Anlatımın ilk cümlesi ekranda kanca olarak gösterilebilir mi? (tırnaksız, kısa) Değilse None."""
    s = re.sub(r"^[\s\"'“”‘’«»]+|[\s\"'“”‘’«»]+$", "", str(cumle or "")).strip()
    s = _BEKLETME.sub("", s).strip()   # ekranda "Sonuna kadar bakın," gibi bekletme öneki yer kaplamasın; mesaj aynı kalır
    s = ("İ" if s[:1] == "i" else s[:1].upper()) + s[1:]
    if not s or len(s.split()) > en_cok_kelime or len(s) > en_cok_harf:
        return None
    return s


KANCA_ESIK = 0.34
_BEKLETME = re.compile(r"^(videoyu\s+)?sonuna kadar (bakın|izleyin|izle|bak)[\s,.:!;–-]*", re.I)


def acilis_kancasi(sahneler: list[dict], anlatim: list[str] | None) -> str | None:
    """Kural (içerik stratejisti 10): söylenen ilk cümle = ilk ekran yazısı. Plan 7 gün önceden seslendirildiği için sesi
    değiştirmek mümkün değil; ilk kapak başlığı ilk sesli cümleyle farklı mesaj taşıyorsa ekranda o cümle gösterilir
    (eski başlık 'kanca_eski' olarak kalır). Ekran kancasını döndürür. ACILIS_KANCA_ESLE=kapali ile kapanır."""
    if not sahneler or sahneler[0].get("tur") != "kart" or sahneler[0].get("tip") != "kapak":
        return None
    ilk = sahneler[0]
    if not anlatim or os.environ.get("ACILIS_KANCA_ESLE", "acik").strip().lower() == "kapali":
        return ilk.get("baslik")
    if kanca_uyumu(anlatim[0], ilk.get("baslik", "")) >= KANCA_ESIK:
        return ilk.get("baslik")
    if oyun_kancasi(anlatim[0]):   # 2026-12-24: "yakalayabilecek misiniz" gibi oyun cümlesi dertli başlığın yerine geçmez
        log(f"açılış: ilk sesli cümle oyun kancası, ekran başlığı korunuyor ('{ilk.get('baslik')}')")
        return ilk.get("baslik")
    yeni = kanca_metni(anlatim[0])
    if yeni:
        log(f"açılış: ekran kancası ilk sesli cümleyle eşlendi ('{ilk.get('baslik')}' → '{yeni}')")
        ilk["kanca_eski"], ilk["baslik"] = ilk.get("baslik"), yeni
    return ilk.get("baslik")


# ---- kanca onarımı (2026-12-24 kullanıcı kararı) ----
# Kanca izleyicinin derdini/merakını söyleyen net cümledir; oyun kancası yasak; videoda gösterilmeyen şeyi vaat etmez.
# Plan sesleri günler önce üretildiği için onarım YAYIN ANINDA yapılır: yeni ilk cümle + aynı sesle tüm anlatım yeniden
# seslendirilir (calistir.kanca_onar); ses üretilemezse hiçbir şey değişmez (eski metin + eski ses).

def _davetiye_kancasi(url: str) -> str | None:
    """Dijital davetiye sayfası hangi açılışla başlıyor? Merak kancası: kazıma → 'Kalbi kazıyınca ne çıkıyor?'."""
    try:
        import requests

        from .ortak import UA
        t = requests.get(url, timeout=20, headers={"User-Agent": UA}).text
    except Exception:  # noqa: BLE001
        return None
    if "data-dd-kazi" in t:
        return "Kalbi kazıyınca ne çıkıyor?"
    if "data-dd-atla" in t:   # açılış animasyonlu sayfa (zarf, perde, kapı ...)
        return "Bu davetiye açılınca ne çıkıyor?"
    return None


def _merak_yaz(ekran: str, senaryo: dict, marka: dict) -> str | None:
    """Düz tespit kancasını (ör. 'İnşaat müşterisi tekliften önce referans projeyi arar') videonun cevapladığı merak/fayda
    sorusuna çevirir. Ücretsiz yapay zekâ (Gemini → Groq); geçmezse None (eski kanca kalır)."""
    from . import llm
    icerik = []
    for sh in senaryo.get("sahneler", [])[1:]:
        icerik += [str(x) for x in (sh.get("baslik"), sh.get("ust_yazi"), *(sh.get("maddeler") or [])) if x]
    sistem = ("Instagram Reels açılış kancası editörüsün. Verilen düz tespit cümlesini, videonun GERÇEKTEN cevapladığı tek bir "
              "merak ya da fayda sorusuna çevir. Kurallar: Türkçe, 'siz' dili, 4-8 kelime, soru işaretiyle biter, izleyicinin derdini "
              "söyler; aynı konu ve anahtar kelimeler; yeni rakam/bilgi/vaat ekleme; 'sonuna kadar izleyin', 'yakalayabilecek misiniz', "
              "'o ayrıntıyı bulun', 'dikkat' gibi oyun/bekletme ifadeleri YASAK. Yalnız JSON: {\"kanca\": \"...\"}")
    istem = json.dumps({"tespit": ekran, "videoda_gosterilenler": icerik[:12], "olgular": senaryo.get("olgular", [])[:6],
                        "hedef_kitle": str(marka.get("hedef_kitle", ""))[:300]}, ensure_ascii=False)
    try:
        v = llm.json_sor(sistem, istem) or {}
    except Exception as e:  # noqa: BLE001
        log(f"kanca: merak yazılamadı ({type(e).__name__})")
        return None
    k = re.sub(r"\s+", " ", str(v.get("kanca") or "")).strip().strip('"“”')
    rakam_izinli = set(re.findall(r"\d+", " ".join([ekran, *icerik, *map(str, senaryo.get("olgular", []))])))
    yasak = [str(y).lower() for y in marka.get("yasak_ifadeler", [])]
    if (not k.endswith("?") or not 3 <= len(k.split()) <= 9 or oyun_kancasi(k) or kanca_uyumu(k, ekran) < 0.2
            or set(re.findall(r"\d+", k)) - rakam_izinli or any(y and y in k.lower() for y in yasak)):
        log(f"kanca: yapay zekâ önerisi geçmedi ('{k}')")
        return None
    return k


def kanca_karari(senaryo: dict, anlatim: list[str] | None, marka: dict, yapay_zeka: bool = True) -> str | None:
    """Açılış kancası onarılmalı mı? Onarılacaksa YENİ KANCAYI döndürür (ekran başlığı = ilk sesli cümle olacak), yoksa None.
    - ilk sesli cümle oyun/bekletme kancasıysa → ekrandaki dertli başlık (o da oyunsa dokunulmaz)
    - marka 'kanca: merak' ve ekran kancası düz tespitse → merak/fayda sorusu (yapay zekâ, denetimli)
    - dijital davetiye sayfasıyla başlıyorsa ve kanca soru değilse → sürprizi saklayan merak sorusu (kazıma: 'Kalbi kazıyınca ne çıkıyor?')"""
    sh = senaryo.get("sahneler") or []
    if not sh or not anlatim:
        return None
    ilk = sh[0]
    kapak = ilk.get("tur") == "kart" and ilk.get("tip") == "kapak"
    ekran = (ilk.get("baslik") if kapak else ilk.get("ust_yazi")) or ""
    hedef = ekran
    merak = marka.get("kanca") == "merak"
    # 2026-12-25: biçimin videodan üretip verdiği hazır kanca (ör. davetiyeler iki seçenekli soru) önceliklidir
    yeni = ilk.get("kanca_yeni") if kapak else None
    if yeni and not oyun_kancasi(yeni) and kanca_metni(yeni):
        return None if ekran == yeni and kanca_uyumu(anlatim[0], yeni) >= 0.8 else yeni
    if ilk.get("tur") == "sayfa" and "/d/" in str(ilk.get("url", "")) and merak and not ekran.strip().endswith("?"):
        hedef = _davetiye_kancasi(ilk["url"]) or ekran
    elif merak and kapak and ekran and "?" not in ekran and not oyun_kancasi(ekran) and yapay_zeka:
        hedef = _merak_yaz(ekran, senaryo, marka) or ekran
    if not hedef or oyun_kancasi(hedef) or kanca_metni(hedef) is None:
        return None
    if hedef != ekran:
        return hedef
    if oyun_kancasi(anlatim[0]) and kapak:
        return hedef
    # merak markası: ekranda merak sorusu varken ses düz bir tespitle açılıyorsa soru korunur (ekran sese göre düzleştirilmez)
    if (merak and kapak and ekran.strip().endswith("?") and "?" not in anlatim[0]
            and kanca_uyumu(anlatim[0], ekran) < KANCA_ESIK):
        return hedef
    return None


def kanca_uygula(senaryo: dict, kanca: str) -> None:
    """Yeni kancayı ilk sahneye yazar (eski başlık 'kanca_eski' olarak kalır)."""
    ilk = senaryo["sahneler"][0]
    alan = "baslik" if ilk.get("tur") == "kart" else "ust_yazi"
    ilk["kanca_eski"], ilk[alan] = ilk.get(alan), kanca


SON_BILGI: dict = {}   # son film_yap çağrısının açılış bilgisi (calistir kalite denetimi okur)
ACILIS_SURE = 2.2   # sayfa kaydıyla başlayan videolarda öne eklenen açılış kartı (sn)


def _acilis_gorseli(tarayici, sahneler: list[dict], klasor: Path, ad: str) -> tuple[str | None, bool]:
    """Açılış kartının ana görseli: sayfa kaydıyla başlıyorsa o sayfanın bitmiş hâli (ör. açılmış davetiye), yoksa
    senaryodaki ilk görsel. (uri, ekran_goruntusu_mu)"""
    ilk = sahneler[0]
    if ilk.get("tur") == "sayfa":
        url = Path(ilk["html_yol"]).as_uri() if ilk.get("html_yol") else ilk.get("url")
        # aynı sayfanın sonraki sahnesi hangi tıklamayla bitmiş hâline geçiyorsa onu kullan (ör. davetiyede "atla")
        tik = next((s.get("once_tikla") for s in sahneler[1:] if s.get("tur") == "sayfa" and s.get("url") == ilk.get("url")
                    and s.get("once_tikla")), None)
        if tik is None:
            tik = list(ilk.get("once_tikla", [])) + [e["tikla"] for e in ilk.get("eylemler", []) if "tikla" in e]
        try:
            from .kaynak import ekran_goruntusu
            yol = ekran_goruntusu(tarayici, url, klasor / f"{ad}-acilis.png", once_tikla=tik)
            return yol.as_uri(), True
        except Exception as e:  # noqa: BLE001
            log(f"açılış: sayfa görüntüsü alınamadı ({type(e).__name__}); senaryodaki görsele bakılıyor")
    for s in sahneler:
        if s.get("tur") == "kart" and s.get("gorsel"):
            return s["gorsel"], bool(s.get("telefon"))
        if s.get("tur") == "kart" and s.get("gorseller"):
            return s["gorseller"][0], False
    return None, False


def acilis_sahnesi(tarayici, sahneler: list[dict], anlatim: list[str] | None, klasor: Path, ad: str) -> dict | None:
    """İlk sahne kart kapak değilse (ör. davetiye ürün kaydı) öne 0,0 sn'den dolu kadraj + büyük kanca kartı."""
    ilk = sahneler[0]
    kanca = kanca_metni(anlatim[0]) if anlatim else None
    kanca = kanca or ilk.get("baslik") or ilk.get("ust_yazi")
    if not kanca:
        return None
    gorsel, ekran = _acilis_gorseli(tarayici, sahneler, klasor, ad)
    if not gorsel:
        log("açılış: görsel yok, açılış kartı eklenmedi")
        return None
    return {"tur": "kart", "tip": "kapak", "ilk": True, "acilis": True, "ekran": ekran, "sure": ACILIS_SURE,
            "gorsel": gorsel, "baslik": kanca, "etiket": ilk.get("etiket")}


def _sayfa_basini_kisalt(sahne: dict, acilis_sure: float) -> None:
    """Açılış kartı eklenince sayfa kaydının başındaki bekleme (ilk tıklamaya kadar donuk kare) kısalır; konuşma açılış
    kartında başladığı için toplam süre neredeyse aynı kalır."""
    if sahne.get("tur") != "sayfa":
        return
    zamanlar = [e["t"] for e in sahne.get("eylemler", []) if "t" in e]
    ilk_t = min(zamanlar) if zamanlar else sahne.get("kaydir_bas", 0.6)
    kay = round(max(0.0, min(acilis_sure - GECIS, ilk_t - 0.3)), 2)
    if kay <= 0:
        return
    sahne["eylemler"] = [{**e, "t": round(max(0.0, e["t"] - kay), 3)} if "t" in e else e for e in sahne.get("eylemler", [])]
    if "kaydir_bas" in sahne:
        sahne["kaydir_bas"] = max(0.2, sahne["kaydir_bas"] - kay)
    sahne["sure"] = round(max(2.0, sahne.get("sure", 4) - kay), 2)


SAYFA_ACILIS_SURE = 5.6   # açılış kartı kapalı markada sayfa sahnesinin en kısa süresi (kazıma + açılış + kısa duruş)


def _sayfa_acilisi(ilk: dict, parcalar: list | None) -> str | None:
    """Açılış kartı kapalı markada (Davetiyeler) video ürün kaydıyla başlar: kanca 0. karede sayfanın üstünde büyük yazılır,
    kazı-kazan kalp varsa kazıma hemen başlar; sayfa kaydı uzun duruş yapmasın diye kısalır (4-8 sn donuk kare kalmaz)."""
    from . import ses
    kanca = ilk.get("ust_yazi")
    if kanca:
        ilk["kanca_buyuk"] = kanca
    ilk["kazi_oto"] = True
    gerek = (SES_ONCE + len(parcalar[0]) / ses.SR + SES_SONRA + GECIS) if parcalar else 0
    yeni = round(max(gerek, SAYFA_ACILIS_SURE), 2)
    if yeni < ilk.get("sure", 8):
        ilk["sure"] = yeni
        # kısalan sahnede geç kalan üst yazı değişimi sahne bitmeden görünsün
        ilk["eylemler"] = [{**e, "t": min(e["t"], round(yeni - 1.6, 2))} if "ust_yazi" in e else e for e in ilk.get("eylemler", [])]
    log(f"açılış: sayfa kaydı büyük kancayla başlıyor ({kanca}); sahne {ilk.get('sure')} sn")
    return kanca


def film_yap(tarayici, sahneler: list[dict], marka: dict, klasor: Path, ad: str, tohum: str,
             anlatim: list[str] | None = None, hazir_parcalar: list | None = None, bilgi: dict | None = None,
             duzelt: bool = False) -> tuple[Path, str]:
    """Videoyu üretir; (yol, ses_kaynagi) döner. Anlatım varsa sahne süreleri konuşmaya göre uzar ve her satır
    kendi sahnesinin başında başlar; her durumda fon müziği çalar (ses: gemini | edge | yok).
    bilgi: verilirse açılış bilgisi yazılır (ekran_kanca, acilis_karti, parcalar, ses_kaynagi) — kalite denetimi için.
    duzelt: kalite denetimi açılışı zayıf bulduysa ikinci üretim (ilk sahne kapak değilse de açılış kartı eklenir)."""
    from . import ses
    klasor.mkdir(parents=True, exist_ok=True)
    bilgi = bilgi if bilgi is not None else {}
    SON_BILGI.clear()
    acilis = acilis_acik(marka)
    sahneler = [dict(s) for s in sahneler]
    if sahneler and sahneler[0].get("tur") == "kart":
        sahneler[0]["ilk"] = True   # P0 2026-12-01: kanca 0. karede görünür (kart.html .ilk)
        if acilis:
            sahneler[0]["acilis"] = True   # 2026-12-24: keskin tam ekran görsel + büyük kanca levhası
    if hazir_parcalar and anlatim and len(hazir_parcalar) == len(anlatim):
        parcalar, kaynak = [ses.parazit_temizle(p) for p in hazir_parcalar], "plan-hazir"
    else:
        parcalar, kaynak = (ses.seslendir(anlatim, marka) if anlatim else (None, "yok"))
    if bilgi.get("ses_kaynagi_once"):
        kaynak = bilgi["ses_kaynagi_once"]
    if parcalar:
        for i, (sh, p) in enumerate(zip(sahneler, parcalar)):
            son = i == len(sahneler) - 1
            gerek = SES_ONCE + len(p) / ses.SR + SES_SONRA + (SON_PAY if son else GECIS)  # son sahnede sönüş payı: konuşma kesilmez
            sh["sure"] = round(min(max(sh.get("sure", 3.0), gerek), EN_UZUN_SAHNE + (SON_PAY if son else 0)), 2)
    _yazi_sahnelerine_gorsel(tarayici, sahneler, klasor, ad)
    on = None
    if acilis and sahneler:
        bilgi["ekran_kanca"] = acilis_kancasi(sahneler, anlatim)
        ilk = sahneler[0]
        kart_izinli = marka.get("acilis_karti", True) is not False
        if ilk.get("tur") == "sayfa" and not kart_izinli:
            bilgi["ekran_kanca"] = _sayfa_acilisi(ilk, parcalar)
        elif kart_izinli and (ilk.get("tur") == "sayfa" or (duzelt and ilk.get("tip") != "kapak")):
            on = acilis_sahnesi(tarayici, sahneler, anlatim, klasor, ad)
            if on:
                _sayfa_basini_kisalt(ilk, on["sure"])
                ilk.pop("ilk", None)
                bilgi["ekran_kanca"] = on["baslik"]
                log(f"açılış: öne açılış kartı eklendi ({on['baslik']})")
    elif sahneler:
        bilgi["ekran_kanca"] = sahneler[0].get("baslik") or sahneler[0].get("ust_yazi")
    bilgi["acilis_karti"] = bool(on)
    klipler = []
    if on:
        klipler.append(klip_uret(tarayici, on, marka, klasor / f"{ad}-s_acilis.mp4"))
    for i, sahne in enumerate(sahneler):
        klipler.append(klip_uret(tarayici, sahne, marka, klasor / f"{ad}-s{i:02d}.mp4"))
    sureler = [_sure(k) for k in klipler]
    toplam = sum(sureler) - GECIS * (len(klipler) - 1)
    ofs = 1 if on else 0
    konusmalar, an = [], 0.0
    for i, d in enumerate(sureler):
        if parcalar:
            if i == 0:
                konusmalar.append((0.12, parcalar[0]))   # ilk ses ≤0,5 sn: açılış kartında başlar
            elif i - ofs >= 1:
                konusmalar.append((an + SES_ONCE, parcalar[i - ofs]))
        an += d - GECIS
    miks = ses.miks(toplam, konusmalar, marka, tohum, klasor / f"{ad}-ses.wav")
    son = birlestir(klipler, klasor / f"{ad}.mp4", hazir_ses=miks, gecis=marka.get("gecis") if acilis else None)
    for k in [*klipler, miks]:
        k.unlink(missing_ok=True)
    bilgi["parcalar"], bilgi["ses_kaynagi"] = parcalar, kaynak
    SON_BILGI.update(bilgi)
    return son, kaynak


def kapak_kare(video: Path, cikti: Path, saniye: float = 1.2) -> Path:
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{saniye}", "-i", str(video), "-frames:v", "1", "-q:v", "2", str(cikti)], check=True)
    return cikti
