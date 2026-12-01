"""Senaryodaki sahneleri tek tek kaydedip geçişlerle Reels videosuna birleştirir.

Sahne türleri:
  kart     — kendi şablonumuz (sablon/kart.html): kapak, liste, izgara, urun, rakam, telefon, cta, hikaye
  sayfa    — gerçek bir web sayfası (url ya da yerel html) + isteğe bağlı eylemler, üst yazı, kaydırma
"""
from __future__ import annotations

import base64
import functools
import json
import random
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
    m["logo_yol"] = Path(marka["logo_yol"]).as_uri()
    m["maskot_yol"] = Path(marka["maskot_yol"]).as_uri() if marka.get("maskot_yol") else ""
    return m


def kart_klip(tarayici, sahne: dict, marka: dict, cikti: Path) -> Path:
    sablon = (SABLON / "kart.html").read_text(encoding="utf-8")
    enjekte = f"<script>window.SAHNE={json.dumps(sahne, ensure_ascii=False)};window.MARKA={json.dumps(_marka_js(marka), ensure_ascii=False)};</script>"
    html = sablon.replace('<div id="kok"></div>', '<div id="kok"></div>' + enjekte)
    gecici = SABLON / f".sahne-{cikti.stem}.html"  # göreli font yolu için şablon klasöründe
    gecici.write_text(html, encoding="utf-8")
    sayfa = yeni_sayfa(tarayici)
    try:
        # 2026-12-01 2. tur: "domcontentloaded" CSS arka plan fotoğrafını beklemiyordu → 0. karede fotoğraf yoktu (SGB/Davetiyeler).
        # Yine "load" beklenir (60 sn); ayrıca tüm <img> ve CSS background-image görselleri gerçekten yüklenip çözülene kadar
        # beklenir. Uzak görsel takılırsa bir kez daha denenir; yine olmazsa hata yukarı (yedek yol).
        for deneme in range(2):
            try:
                sayfa.goto(gecici.as_uri(), wait_until="load", timeout=60000)
                sayfa.evaluate("document.fonts.ready")
                sayfa.wait_for_function("[...document.images].every(i => i.complete)", timeout=45000)
                eksik = sayfa.evaluate(ARKA_PLAN_BEKLE_JS)
                if eksik:
                    raise RuntimeError(f"arka plan görseli yüklenmedi: {eksik[:2]}")
                break
            except Exception as e:  # noqa: BLE001
                if deneme:
                    raise
                log(f"kart sahnesi yüklenemedi ({type(e).__name__}); bir kez daha deneniyor")
        return kaydet(sayfa, cikti, sahne.get("sure", 3), sifirdan=True)
    finally:
        sayfa.context.close()
        gecici.unlink(missing_ok=True)


ARKA_PLAN_BEKLE_JS = """
async () => {
  const urller = [...new Set([...document.querySelectorAll('*')]
      .map(el => getComputedStyle(el).backgroundImage)
      .flatMap(b => [...b.matchAll(/url\\(["']?([^"')]+)["']?\\)/g)].map(m => m[1])))];
  const sonuc = await Promise.all(urller.map(u => new Promise(res => {
      const i = new Image();
      const bitti = ok => res(ok ? null : u);
      i.onload = () => (i.decode ? i.decode().then(() => bitti(true), () => bitti(true)) : bitti(true));
      i.onerror = () => bitti(false);
      setTimeout(() => bitti(i.complete && i.naturalWidth > 0), 20000);
      i.src = u;
  })));
  return sonuc.filter(Boolean);
}
"""


UST_YAZI_JS = """
([metin, ana, font, konum]) => {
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
    @keyframes __g{from{opacity:0;transform:translateY(-14px) scale(.96)}to{opacity:1;transform:none}}`;
    document.head.appendChild(st);
  }
  document.querySelectorAll('.__ust').forEach(e => e.remove());
  if (!metin) return;
  const d = document.createElement('div'); d.className = '__ust';
  d.style[konum === 'alt' ? 'bottom' : 'top'] = konum === 'alt' ? '170px' : '92px';
  const s = document.createElement('span'); s.textContent = metin; d.appendChild(s);
  document.body.appendChild(d);
}
"""


def ust_yazi(sayfa, metin: str | None, marka: dict, konum: str = "ust") -> None:
    sayfa.evaluate(UST_YAZI_JS, [metin or "", marka["renk"]["ana"], _font_b64(), konum])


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
        if sahne.get("ust_yazi"):
            ust_yazi(sayfa, sahne["ust_yazi"], marka, sahne.get("ust_konum", "ust"))
        eylemler = {}
        for i, e in enumerate(sahne.get("eylemler", [])):
            eylemler[e["t"] + i * 1e-6] = _eylem(e, marka)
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


@functools.cache
def _altyazi_filtresi_var() -> bool:
    try:
        return " subtitles " in subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True, timeout=30).stdout
    except Exception:  # noqa: BLE001
        return False


def birlestir(klipler: list[Path], cikti: Path, muzik: Path | None = None, hazir_ses: Path | None = None,
              altyazi: Path | None = None) -> Path:
    sureler = [_sure(k) for k in klipler]
    girdiler = []
    for k in klipler:
        girdiler += ["-i", str(k)]
    filtre, onceki, ofset = [], "[0:v]", 0.0
    for i in range(1, len(klipler)):
        ofset += sureler[i - 1] - GECIS
        etiket = f"[v{i}]"
        filtre.append(f"{onceki}[{i}:v]xfade=transition=fade:duration={GECIS}:offset={ofset:.3f}{etiket}")
        onceki = etiket
    toplam = sum(sureler) - GECIS * (len(klipler) - 1)
    if not filtre:
        filtre.append("[0:v]null[v0]")
        onceki = "[v0]"
    if altyazi and altyazi.exists() and not _altyazi_filtresi_var():
        log("ffmpeg'de 'subtitles' (libass) filtresi yok → altyazısız devam")
        altyazi = None
    if altyazi and altyazi.exists():   # 2026-12-01: konuşmayla eş zamanlı, kelime kelime vurgulu altyazı (libass)
        filtre.append(f"{onceki}subtitles=filename={altyazi}:fontsdir={FONT}[vs]")
        onceki = "[vs]"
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


def film_yap(tarayici, sahneler: list[dict], marka: dict, klasor: Path, ad: str, tohum: str,
             anlatim: list[str] | None = None, hazir_parcalar: list | None = None) -> tuple[Path, str]:
    """Videoyu üretir; (yol, ses_kaynagi) döner. Anlatım varsa sahne süreleri konuşmaya göre uzar ve her satır
    kendi sahnesinin başında başlar; her durumda fon müziği çalar (ses: gemini | edge | yok)."""
    from . import ses
    klasor.mkdir(parents=True, exist_ok=True)
    sahneler = [dict(s) for s in sahneler]
    if sahneler and sahneler[0].get("tur") == "kart":
        sahneler[0]["ilk"] = True   # P0 2026-12-01: kanca 0. karede görünür (kart.html .ilk)
    if hazir_parcalar and anlatim and len(hazir_parcalar) == len(anlatim):
        parcalar, kaynak = [ses.parazit_temizle(p) for p in hazir_parcalar], "plan-hazir"
    else:
        parcalar, kaynak = (ses.seslendir(anlatim, marka) if anlatim else (None, "yok"))
    if parcalar:
        for i, (sh, p) in enumerate(zip(sahneler, parcalar)):
            son = i == len(sahneler) - 1
            gerek = SES_ONCE + len(p) / ses.SR + SES_SONRA + (SON_PAY if son else GECIS)  # son sahnede sönüş payı: konuşma kesilmez
            sh["sure"] = round(min(max(sh.get("sure", 3.0), gerek), EN_UZUN_SAHNE + (SON_PAY if son else 0)), 2)
    if anlatim and sahneler and sahneler[0].get("tur") == "kart":
        sahneler[0]["ilk"] = True   # kanca 0. karede görünür
    klipler = []
    for i, sahne in enumerate(sahneler):
        klipler.append(klip_uret(tarayici, sahne, marka, klasor / f"{ad}-s{i:02d}.mp4"))
    sureler = [_sure(k) for k in klipler]
    toplam = sum(sureler) - GECIS * (len(klipler) - 1)
    konusmalar, an = [], 0.0
    for i, d in enumerate(sureler):
        if parcalar:
            konusmalar.append((an + (0.12 if i == 0 else SES_ONCE), parcalar[i]))
        an += d - GECIS
    miks = ses.miks(toplam, konusmalar, marka, tohum, klasor / f"{ad}-ses.wav")
    ass = _altyazi_ass(anlatim, konusmalar, marka, klasor / f"{ad}-altyazi.ass") if (anlatim and parcalar) else None
    son = birlestir(klipler, klasor / f"{ad}.mp4", hazir_ses=miks, altyazi=ass)
    for k in [*klipler, miks, *( [ass] if ass else [] )]:
        k.unlink(missing_ok=True)
    return son, kaynak


def _ass_renk(hex_: str) -> str:
    h = hex_.lstrip("#")
    return f"&H00{h[4:6]}{h[2:4]}{h[0:2]}".upper()


def _altyazi_ass(anlatim: list[str], konusmalar: list, marka: dict, yol: Path) -> Path | None:
    """Her satır kendi konuşma aralığında; kelimeler konuşmayla birlikte vurgulanır (karaoke \\kf, kelime uzunluğuna orantılı süre).
    İlk satır atlanır: ilk sahnede aynı cümle zaten başlık olarak ekranda (çift yazı olmasın)."""
    from . import ses
    try:
        vurgu = _ass_renk((marka.get("renk") or {}).get("vurgu", "#FFD54A"))
        satirlar = ["[Script Info]", "ScriptType: v4.00+", "PlayResX: 1080", "PlayResY: 1920", "WrapStyle: 0", "",
                    "[V4+ Styles]",
                    "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, "
                    "StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
                    f"Style: A,Montserrat,58,{vurgu},&H00FFFFFF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,5,2,2,90,90,430,1", "",
                    "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
        def zm(t: float) -> str:
            t = max(0.0, t)
            return f"{int(t // 3600)}:{int(t % 3600 // 60):02d}:{t % 60:05.2f}"
        for i, ((bas, parca), metin) in enumerate(zip(konusmalar, anlatim)):
            if i == 0 or not str(metin).strip():
                continue
            sure = len(parca) / ses.SR
            kelimeler = str(metin).split()
            agirlik = [len(k) + 1 for k in kelimeler]
            top = sum(agirlik)
            parcalar = "".join(f"{{\\kf{max(1, round(sure * 100 * a / top))}}}{k} " for k, a in zip(kelimeler, agirlik)).strip()
            satirlar.append(f"Dialogue: 0,{zm(bas)},{zm(bas + sure + 0.15)},A,,0,0,0,,{parcalar}")
        if len(satirlar) <= 12:
            return None
        yol.write_text("\n".join(satirlar) + "\n", encoding="utf-8")
        return yol
    except Exception as e:  # noqa: BLE001
        log(f"altyazı oluşturulamadı ({e}); videoya altyazısız devam")
        return None


def kapak_kare(video: Path, cikti: Path, saniye: float = 1.2) -> Path:
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{saniye}", "-i", str(video), "-frames:v", "1", "-q:v", "2", str(cikti)], check=True)
    return cikti
