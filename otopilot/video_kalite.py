#!/usr/bin/env python3
"""Ortak video açılış/akış kalite kontrolü (10 hesap, tüm otomatik hatlar). 2026-12-24.

Yalnız ffmpeg/ffprobe + Python standart kütüphanesi (GitHub Actions, VDS konteyneri ve Mac'te aynı çalışır).
tesseract varsa ilk saniye yazısı da ölçülür (yoksa o kontroller "olculemedi" olur, video düşürülmez).

Kullanım:
    python3 video_kalite.py VIDEO.mp4 [--json] [--sayfa KARE.png] [--metin metin.json]
    --metin: {"ilk_cumle": "...", "ekran_kanca": "...", "aciklama": "..."} — hattın kendi bildiği metinler
Kod içinden:
    from video_kalite import denetle
    r = denetle("v.mp4", metin={...})   # r["gecti"], r["puan"], r["sorunlar"], r["olcum"]

Ölçütler (eşikler ESIK sözlüğünde, hat dosyalarından değiştirilebilir):
  1 ilk_kare_bos      ilk karenin düz (tek renk) alan oranı
  2 icerik_kucuk      ilk karede zemin dışı içeriğin kapladığı alan
  3 ilk_saniye_hareket 0–1 sn arası ortalama kare farkı (donuk açılış)
  4 ses_gecikmesi     ilk sesin başladığı saniye
  5 uzun_durgun       aynı görüntünün değişmeden kaldığı en uzun süre
  6 statik_video      videonun toplam hareketi
  7 ilk_saniye_yazi   0,1 ve 1,0 sn'de okunan kelime sayısı + yazı yüksekliği (tesseract varsa)
  8 yazi_tasma        kenara değen/kırpılan yazı (tesseract varsa)
  9 kanca_uyumu       ilk sesli cümle ile ekran kancasının ortak kelimesi (metin verilirse)
"""
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ESIK = {
    "bos_oran": 0.55,          # ilk karenin >%55'i düz zeminse "boş açılış"
    "icerik_alan": 0.40,       # zemin dışı içerik ilk karenin <%40'ı ise "ortada küçük görsel"
    "ilk_hareket": 1.0,        # 0–1 sn ortalama piksel farkı (0–255) bunun altındaysa donuk açılış
    "ses_gecikme": 0.6,        # ilk ses bu saniyeden sonra başlıyorsa
    "durgun_sn": 3.5,          # aynı kare bu kadar saniye değişmiyorsa
    "statik_ort": 1.2,         # tüm videonun ortalama kare farkı bunun altındaysa
    "yazi_min_kelime": 2,      # ilk saniyede okunabilir en az kelime
    "yazi_min_yuk": 0.028,     # kanca yazısının kelime kutusu yüksekliği / kare yüksekliği (1920'de ~54 px)
    "kenar_px": 6,             # kenara bu kadar yakın yazı = taşma şüphesi
}
AGIRLIK = {"ilk_kare_bos": 20, "icerik_kucuk": 15, "ilk_saniye_hareket": 10, "ses_gecikmesi": 10, "uzun_durgun": 10,
           "statik_video": 10, "ilk_saniye_yazi": 15, "yazi_tasma": 5, "kanca_uyumu": 5}
KUCUK = (54, 96)    # hareket ölçümü çözünürlüğü
ORTA = (108, 192)   # ilk kare analizi çözünürlüğü


def _calis(args, ikili=False, zaman=180):
    r = subprocess.run(args, capture_output=True, timeout=zaman)
    return r.stdout if ikili else r.stdout.decode("utf-8", "replace") + r.stderr.decode("utf-8", "replace")


def bilgi(v):
    j = json.loads(subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(v)],
                                  capture_output=True, text=True).stdout or "{}")
    vs = next((s for s in j.get("streams", []) if s.get("codec_type") == "video"), {})
    return {"sure": float(j.get("format", {}).get("duration") or 0), "w": int(vs.get("width") or 0), "h": int(vs.get("height") or 0),
            "ses": any(s.get("codec_type") == "audio" for s in j.get("streams", []))}


def kare(v, t, boyut):
    w, h = boyut
    b = _calis(["ffmpeg", "-v", "error", "-ss", f"{t:.3f}", "-i", str(v), "-frames:v", "1",
                "-vf", f"scale={w}:{h}:flags=area,format=gray", "-f", "rawvideo", "-"], ikili=True)
    return b if len(b) == w * h else None


def kareler(v, fps, boyut, sure):
    w, h = boyut
    b = _calis(["ffmpeg", "-v", "error", "-i", str(v), "-t", f"{sure:.2f}", "-vf", f"fps={fps},scale={w}:{h}:flags=area,format=gray",
                "-f", "rawvideo", "-"], ikili=True, zaman=600)
    n = w * h
    return [b[i:i + n] for i in range(0, len(b) - n + 1, n)]


def _ort_fark(a, b):
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


def bos_oran(px, w, h, blok=6, std_esik=4.0):
    """Düz (neredeyse tek renk) blokların oranı."""
    duz = top = 0
    for by in range(0, h - blok + 1, blok):
        for bx in range(0, w - blok + 1, blok):
            d = [px[(by + y) * w + bx + x] for y in range(blok) for x in range(blok)]
            m = sum(d) / len(d)
            s = (sum((x - m) ** 2 for x in d) / len(d)) ** 0.5
            duz += s < std_esik
            top += 1
    return duz / top if top else 0


def icerik_alani(px, w, h, fark=28):
    """Kenar piksellerinin baskın tonu = zemin; ondan belirgin farklı piksellerin kapladığı alan oranı."""
    kenar = [px[x] for x in range(w)] + [px[(h - 1) * w + x] for x in range(w)] + [px[y * w] for y in range(h)] + [px[y * w + w - 1] for y in range(h)]
    kova = {}
    for p in kenar:
        kova[p // 8] = kova.get(p // 8, 0) + 1
    zemin = max(kova, key=kova.get) * 8 + 4
    zemin_payi = kova[max(kova, key=kova.get)] / len(kenar)
    if zemin_payi < 0.45:  # kenarlar tek tonda değil: tam ekran görüntü
        return 1.0
    return sum(abs(p - zemin) > fark for p in px) / len(px)


def ses_baslangic(v, sure):
    o = _calis(["ffmpeg", "-v", "info", "-t", str(min(sure, 8)), "-i", str(v), "-af", "silencedetect=noise=-35dB:d=0.12", "-f", "null", "-"])
    bas = re.findall(r"silence_start: ([\d.]+)", o)
    son = re.findall(r"silence_end: ([\d.]+)", o)
    if bas and float(bas[0]) <= 0.05:
        return float(son[0]) if son else min(sure, 8)
    return 0.0


def ocr(v, t, gecici):
    if not shutil.which("tesseract"):
        return None
    png = Path(gecici) / f"ocr_{t:.2f}.png"
    _calis(["ffmpeg", "-v", "error", "-y", "-ss", f"{t:.3f}", "-i", str(v), "-frames:v", "1", str(png)])
    if not png.exists():
        return None
    dil = "tur" if "tur" in _calis(["tesseract", "--list-langs"]) else "eng"
    tsv = _calis(["tesseract", str(png), "-", "-l", dil, "--psm", "11", "tsv"])
    kel = []
    for s in tsv.splitlines()[1:]:
        p = s.split("\t")
        if len(p) < 12 or not p[11].strip():
            continue
        try:
            conf = float(p[10])
        except ValueError:
            continue
        txt = p[11].strip()
        if conf >= 55 and len(re.sub(r"\W", "", txt)) >= 2:
            kel.append({"t": txt, "x": int(p[6]), "y": int(p[7]), "w": int(p[8]), "h": int(p[9])})
    return kel


def _kelimeler(s):
    s = (s or "").replace("İ", "i").replace("I", "ı").lower().replace("ı", "i")  # "İ".lower() noktalı i üretir: önce çevir
    return {k for k in re.findall(r"\w{3,}", s)} - {"bir", "için", "icin", "ile", "bu", "ama", "gibi", "daha", "çok", "cok", "olan", "var", "yok"}


def denetle(v, metin=None, sayfa=None, esik=None):
    E = {**ESIK, **(esik or {})}
    v = Path(v)
    b = bilgi(v)
    sorun, olcum, olculemedi = [], {"sure": round(b["sure"], 2), "boyut": f"{b['w']}x{b['h']}"}, []
    if not b["sure"] or not b["w"]:
        return {"gecti": False, "puan": 0, "sorunlar": ["video okunamadı"], "olcum": olcum, "olculemedi": []}
    dikey = b["h"] > b["w"]
    if not dikey:
        sorun.append(("dikey_degil", f"video dikey değil ({b['w']}x{b['h']})"))

    w, h = ORTA
    ilk = kare(v, 0.05, ORTA)
    if ilk:
        bo = bos_oran(ilk, w, h)
        ia = icerik_alani(ilk, w, h)
        olcum["ilk_kare_bos_oran"] = round(bo, 2)
        olcum["ilk_kare_icerik_alan"] = round(ia, 2)
        if bo > E["bos_oran"]:
            sorun.append(("ilk_kare_bos", f"ilk karenin %{bo*100:.0f}'i düz zemin (sınır %{E['bos_oran']*100:.0f})"))
        if ia < E["icerik_alan"] and bo >= 0.5:  # desenli/dolu zeminde (ör. Cüzdan güneş deseni) alan ölçümü yanıltır
            sorun.append(("icerik_kucuk", f"ilk karede içerik ekranın yalnız %{ia*100:.0f}'ini kaplıyor (sınır %{E['icerik_alan']*100:.0f})"))

    kw, kh = KUCUK
    seri = kareler(v, 4, KUCUK, b["sure"])
    farklar = [_ort_fark(seri[i], seri[i + 1]) for i in range(len(seri) - 1)]
    if farklar:
        ilk_h = sum(farklar[:4]) / min(4, len(farklar))
        olcum["ilk_saniye_hareket"] = round(ilk_h, 2)
        if ilk_h < E["ilk_hareket"]:
            sorun.append(("ilk_saniye_hareket", f"ilk saniye donuk (hareket {ilk_h:.2f}, sınır {E['ilk_hareket']})"))
        en_uzun = cur = 0
        for f in farklar:
            cur = cur + 1 if f < 0.35 else 0
            en_uzun = max(en_uzun, cur)
        olcum["en_uzun_durgun_sn"] = round(en_uzun / 4, 2)
        if en_uzun / 4 > E["durgun_sn"]:
            sorun.append(("uzun_durgun", f"görüntü {en_uzun/4:.1f} sn hiç değişmiyor (sınır {E['durgun_sn']} sn)"))
        ort = sum(farklar) / len(farklar)
        olcum["ortalama_hareket"] = round(ort, 2)
        if ort < E["statik_ort"]:
            sorun.append(("statik_video", f"video genelinde neredeyse statik (hareket {ort:.2f}, sınır {E['statik_ort']})"))
        # sahne değişimleri (ortalama farkı çok aşan sıçramalar)
        olcum["sahne_degisimi"] = sum(1 for f in farklar if f > 18)

    if b["ses"]:
        sb = ses_baslangic(v, b["sure"])
        olcum["ses_baslangic_sn"] = round(sb, 2)
        if sb > E["ses_gecikme"]:
            sorun.append(("ses_gecikmesi", f"ilk ses {sb:.1f}. saniyede başlıyor (sınır {E['ses_gecikme']} sn)"))
    else:
        sorun.append(("ses_gecikmesi", "videoda ses yok"))

    with tempfile.TemporaryDirectory() as g:
        k0, k1 = ocr(v, 0.1, g), ocr(v, 1.0, g)
    if k0 is None:
        olculemedi += ["ilk_saniye_yazi", "yazi_tasma"]
    else:
        en_iyi = max([k0, k1 or []], key=len)
        yuk = sorted((x["h"] / b["h"] for x in en_iyi), reverse=True)
        buyuk = [y for y in yuk if y >= E["yazi_min_yuk"]]
        olcum["ilk_saniye_kelime"] = len(en_iyi)
        olcum["ilk_saniye_buyuk_kelime"] = len(buyuk)
        olcum["ilk_saniye_yazi"] = " ".join(x["t"] for x in sorted(en_iyi, key=lambda x: (x["y"] // 40, x["x"])))[:160]
        olcum["ilk_kare_yazi"] = " ".join(x["t"] for x in sorted(k0, key=lambda x: (x["y"] // 40, x["x"])))[:160]
        if len(buyuk) < E["yazi_min_kelime"]:
            sorun.append(("ilk_saniye_yazi", f"ilk 1 sn'de mobilde okunacak büyüklükte kanca yazısı yok ({len(en_iyi)} kelime okundu, "
                                             f"büyük olan {len(buyuk)})"))
        kp = E["kenar_px"]
        tasan = [x["t"] for x in (k0 + (k1 or [])) if x["x"] <= kp or x["x"] + x["w"] >= b["w"] - kp]
        if tasan:
            sorun.append(("yazi_tasma", f"kenara değen/kırpılmış yazı: {', '.join(tasan[:4])}"))

    if metin and metin.get("ilk_cumle") and metin.get("ekran_kanca"):
        ortak = _kelimeler(metin["ilk_cumle"]) & _kelimeler(metin["ekran_kanca"])
        olcum["kanca_ortak_kelime"] = sorted(ortak)
        if not ortak:
            sorun.append(("kanca_uyumu", "ilk sesli cümle ile ekran kancası ortak kelime taşımıyor (farklı mesaj)"))
    else:
        olculemedi.append("kanca_uyumu")

    eksi = sum(AGIRLIK.get(k, 5) for k, _ in sorun)
    puan = max(0, 100 - eksi)
    agir = {"ilk_kare_bos", "icerik_kucuk", "ilk_saniye_yazi", "ses_gecikmesi", "dikey_degil"}
    sonuc = {"gecti": puan >= 70 and not (agir & {k for k, _ in sorun}), "puan": puan,
             "sorunlar": [m for _, m in sorun], "sorun_kodlari": [k for k, _ in sorun], "olcum": olcum, "olculemedi": olculemedi}
    if sayfa:
        temas_sayfasi(v, sayfa, b["sure"])
        sonuc["sayfa"] = str(sayfa)
    return sonuc


def temas_sayfasi(v, cikis, sure):
    """0,1 / 1 / 2 / 3 sn kareleri soldan sağa yan yana (insan gözüyle karşılaştırma için; drawtext her ffmpeg'de yok, etiket yazılmaz)."""
    zamanlar = [t for t in (0.1, 1.0, 2.0, 3.0) if t < sure]
    with tempfile.TemporaryDirectory() as g:
        dosyalar = []
        for i, t in enumerate(zamanlar):
            p = Path(g) / f"k{i}.png"
            _calis(["ffmpeg", "-v", "error", "-y", "-ss", f"{t:.2f}", "-i", str(v), "-frames:v", "1",
                    "-vf", f"scale=360:640:force_original_aspect_ratio=decrease,pad=360:640:(ow-iw)/2:(oh-ih)/2", str(p)])
            dosyalar.append(p)
        girdi = sum((["-i", str(p)] for p in dosyalar), [])
        _calis(["ffmpeg", "-v", "error", "-y", *girdi, "-filter_complex", f"hstack=inputs={len(dosyalar)}", str(cikis)])


def main():
    a = sys.argv[1:]
    if not a or a[0] in ("-h", "--help"):
        print(__doc__); return 0
    v = a[0]
    metin = json.loads(Path(a[a.index("--metin") + 1]).read_text()) if "--metin" in a else None
    sayfa = a[a.index("--sayfa") + 1] if "--sayfa" in a else None
    r = denetle(v, metin=metin, sayfa=sayfa)
    if "--json" in a:
        print(json.dumps(r, ensure_ascii=False, indent=1))
    else:
        print(f"{Path(v).name}: {'GEÇTİ' if r['gecti'] else 'KALDI'} ({r['puan']}/100)")
        for s in r["sorunlar"]:
            print("  -", s)
        if r["olculemedi"]:
            print("  (ölçülemedi:", ", ".join(r["olculemedi"]) + ")")
    return 0 if r["gecti"] else 1


if __name__ == "__main__":
    sys.exit(main())
