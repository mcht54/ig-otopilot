"""Komut satırı:
  python -m otopilot.calistir otomatik            # saati gelmiş ve bugün yapılmamış markalar
  python -m otopilot.calistir uret --marka sgb    # tek marka, şimdi (YAYIN=acik değilse yalnız önizleme)
  python -m otopilot.calistir olc                 # tüm markaların ölçümlerini güncelle

YAYIN=acik ortam değişkeni yoksa hiçbir şey paylaşılmaz, yalnız cikti/ altına önizleme üretilir.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import random
import re
import shutil
import statistics
import subprocess
import sys
import traceback
from pathlib import Path

from PIL import Image, ImageStat
from playwright.sync_api import sync_playwright

from . import beyin, dagitim, platform_ayar
from .film import film_yap, kapak_kare
from .instagram import Instagram, InstagramHatasi
from .ortak import (CIKTI, TR, BelirsizYayin, bugun, gizle, gecmis, gecmis_guncelle, gecmis_yaz, json_kaydet, log, marka,
                    marka_kodlari, simdi)

# Bugünün kaydı bu durumlardaysa marka yeniden üretilmez. 'belirsiz' (paylaşım gitmiş olabilir) hiçbir zaman kendiliğinden
# yeniden paylaşılmaz; 'ertelendi' (geçerli anlatım sesi yok) aynı gün sonraki çalıştırmada yeniden denenir.
TAMAM_DURUMLAR = ("yayinlandi", "onizleme", "belirsiz")
# Sürmekte olan kayıtlar (marka → {"kayit", "yayin_basladi"}): main() hata yakalayıcısı yayımlanmış Reels'i boş 'hata' ile ezmesin
_SUREN: dict[str, dict] = {}


class SesYok(RuntimeError):
    """Geçerli anlatım sesi üretilemedi: kural gereği anlatımsız (yalnız müzikli) video yayınlanmaz."""


# ---------------- video kalite denetimi ----------------

def video_denetle(yol: Path, en_az: float = 5, en_cok: float = 90) -> list[str]:
    h = []
    c = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height:format=duration,size",
                        "-of", "json", str(yol)], capture_output=True, text=True)
    if c.returncode:
        return ["ffprobe okuyamadı"]
    bilgi = json.loads(c.stdout)
    akis, bicim = bilgi["streams"][0], bilgi["format"]
    if (akis["width"], akis["height"]) != (1080, 1920):
        h.append(f"boyut {akis['width']}x{akis['height']}")
    sure = float(bicim["duration"])
    if not en_az <= sure <= en_cok:
        h.append(f"süre {sure:.1f}s")
    if int(bicim["size"]) > 250 * 1024 * 1024:
        h.append("dosya çok büyük")
    # boş/tek renk kare (yüklenemeyen sayfa) var mı?
    tmp = yol.with_suffix(".kare.jpg")
    for oran in (0.1, 0.35, 0.6, 0.85):
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{sure * oran:.2f}", "-i", str(yol), "-frames:v", "1", str(tmp)], check=False)
        if tmp.exists():
            sapma = statistics.mean(ImageStat.Stat(Image.open(tmp).convert("L")).stddev)
            if sapma < 6:
                h.append(f"%{int(oran*100)} noktasında boş kare")
            tmp.unlink()
    # ses: sessiz video yayınlanmaz (müzik/anlatım duyulmalı)
    v = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(yol), "-af", "volumedetect", "-f", "null", "-"], capture_output=True, text=True)
    m = re.search(r"mean_volume:\s*(-?[\d.]+) dB", v.stderr)
    if not m or float(m.group(1)) < -40:
        h.append(f"ses yok/çok kısık ({m.group(1) if m else '?'} dB)")
    return h


# ---------------- açılış/akış kalite denetimi (2026-12-24) ----------------
# otopilot/video_kalite.py = ~/Documents/mcht-video-kalite/video_kalite.py'nin birebir kopyası (10 hesabın ortak ölçütü;
# değişince kopyayı da güncelle). Yalnız ffmpeg + stdlib; tesseract yoksa yazı ölçümleri "olculemedi" olur, video düşmez.
# YAYINI ASLA DURDURMAZ. VIDEO_KALITE=kapali → hiç çalışmaz; VIDEO_KALITE_YENIDEN=kapali → yeniden üretim yok, yalnız kayıt.
ACILIS_SORUNLARI = {"ilk_kare_bos", "icerik_kucuk", "ilk_saniye_hareket", "ilk_saniye_yazi", "kanca_uyumu"}


def _bayrak(ad: str) -> bool:
    return os.environ.get(ad, "acik").strip().lower() not in ("kapali", "0", "false", "hayir")


def _ozet(r: dict) -> dict:
    o = r.get("olcum", {})
    return {"puan": r.get("puan"), "gecti": r.get("gecti"), "sorunlar": r.get("sorun_kodlari", []),
            "olcum": {k: o[k] for k in ("ilk_kare_bos_oran", "ilk_kare_icerik_alan", "ilk_saniye_hareket", "en_uzun_durgun_sn",
                                         "ses_baslangic_sn", "ilk_saniye_buyuk_kelime") if k in o},
            "olculemedi": r.get("olculemedi", [])}


def acilis_kalite(tarayici, reel: Path, senaryo: dict, m: dict, klasor: Path, anlatim: list[str] | None, bilgi: dict) -> Path:
    """Render sonrası açılış ölçümü. Açılış sorunu varsa ve ilk sahne kapak değilse (açılış kartı eklenebilir) aynı ses ve
    sahnelerle BİR KEZ açılış düzeltmeli yeniden üretir; puanı yüksekse onu kullanır. Sonuç senaryo['kalite'] ve
    klasor/kalite.json'a yazılır. Her hata yutulur: ilk video aynen yayına devam eder."""
    if not _bayrak("VIDEO_KALITE"):
        return reel
    try:
        from . import video_kalite as vk
        from .film import acilis_acik
        ilk_cumle = (anlatim or [""])[0]
        r = vk.denetle(reel, metin={"ilk_cumle": ilk_cumle, "ekran_kanca": bilgi.get("ekran_kanca") or ""})
        kayit = {**_ozet(r), "yeniden": False, "acilis_karti": bool(bilgi.get("acilis_karti"))}
        log(f"video kalite: {'GEÇTİ' if r['gecti'] else 'KALDI'} {r['puan']}/100 {r.get('sorunlar', [])}")
        ilk = (senaryo.get("sahneler") or [{}])[0]
        duzeltilir = (acilis_acik(m) and m.get("acilis_karti", True) is not False and not bilgi.get("acilis_karti") and bilgi.get("parcalar")
                      and not (ilk.get("tur") == "kart" and ilk.get("tip") == "kapak"))
        if not r["gecti"] and set(r.get("sorun_kodlari", [])) & ACILIS_SORUNLARI and duzeltilir and _bayrak("VIDEO_KALITE_YENIDEN"):
            b2: dict = {"ses_kaynagi_once": bilgi.get("ses_kaynagi")}
            yol2, _ = film_yap(tarayici, senaryo["sahneler"], m, klasor, "reel-duzelt", senaryo["tohum"], anlatim=anlatim,
                               hazir_parcalar=bilgi["parcalar"], bilgi=b2, duzelt=True)
            r2 = vk.denetle(yol2, metin={"ilk_cumle": ilk_cumle, "ekran_kanca": b2.get("ekran_kanca") or ""})
            log(f"video kalite (açılış düzeltmeli 2. üretim): {r2['puan']}/100 {r2.get('sorunlar', [])}")
            if r2["puan"] > r["puan"] and not video_denetle(yol2):
                shutil.move(str(yol2), str(reel))
                kayit = {**_ozet(r2), "yeniden": True, "ilk_puan": r["puan"], "acilis_karti": bool(b2.get("acilis_karti"))}
            else:
                yol2.unlink(missing_ok=True)
                kayit["yeniden_denendi"] = r2["puan"]
        senaryo["kalite"] = kayit
        json_kaydet(klasor / "kalite.json", kayit)
    except Exception as e:  # noqa: BLE001 — kalite denetimi yeni hata riski getirmez
        log(f"video kalite denetimi çalışmadı ({type(e).__name__}: {gizle(str(e))[:160]}); yayın etkilenmez")
    return reel


def kanca_onar(senaryo: dict, anlatim: list[str] | None, hazir_parcalar: list | None, m: dict) -> tuple[list[str] | None, list | None]:
    """2026-12-24 kullanıcı kararı: kanca izleyicinin derdini/merakını söyleyen net cümle; oyun kancası ("sonuna kadar bakın,
    ... yakalayabilecek misiniz?") yasak. Plan sesleri günler önce üretildiği için yayın anında onarılır: yeni kanca ekran
    başlığı VE ilk sesli cümle olur, anlatım aynı marka sesiyle yeniden seslendirilir. Ses üretilemezse ya da herhangi bir
    hata olursa HİÇBİR ŞEY değişmez (eski metin + eski ses; yayın etkilenmez). ACILIS_KANCA_ONAR=kapali ile kapanır."""
    from . import film, ses
    if not anlatim or not film.acilis_acik(m) or not _bayrak("ACILIS_KANCA_ONAR"):
        return anlatim, hazir_parcalar
    try:
        kanca = film.kanca_karari(senaryo, anlatim, m)
        if not kanca:
            return anlatim, hazir_parcalar
        yeni = [ses.konusma_metni(kanca, m), *anlatim[1:]]
        if hazir_parcalar:   # plan sesi hazır: tüm anlatım aynı sesle yeniden (tek satır eklemek ses rengini bozar)
            parcalar, kaynak = ses.seslendir(yeni, m)
            if not parcalar or kaynak not in ("gemini", "gemini-denetimsiz"):
                log(f"kanca onarımı: yeni ses üretilemedi ({kaynak}); eski kanca ve ses kullanılıyor")
                return anlatim, hazir_parcalar
            hazir_parcalar = parcalar
        eski = (senaryo["sahneler"][0].get("baslik") or senaryo["sahneler"][0].get("ust_yazi"))
        film.kanca_uygula(senaryo, kanca)
        senaryo["kanca_onarimi"] = {"eski_ekran": eski, "eski_ses": anlatim[0], "yeni": kanca}
        log(f"kanca onarımı: ekran '{eski}' / ses '{anlatim[0]}' → '{kanca}'")
        return yeni, hazir_parcalar
    except Exception as e:  # noqa: BLE001 — onarım yeni hata riski getirmez
        log(f"kanca onarımı çalışmadı ({type(e).__name__}: {gizle(str(e))[:160]}); eski kanca kullanılıyor")
        return anlatim, hazir_parcalar


# ---------------- üretim ----------------

def hikaye_sahnesi(senaryo: dict, kapak_uri: str) -> dict:
    h = senaryo.get("hikaye", {})
    if h.get("kayit_url"):
        return {"tur": "sayfa", "url": h["kayit_url"], "sure": 7.0, "ust_yazi": h.get("baslik"),
                "eylemler": [{"t": 1.4, "tikla": "davetiyeyi aç"}]}
    # Görselsiz hikâyede Reels kapağı (üzerinde yazı var) zemin yapılmaz: yazılar üst üste biniyordu; telefon çerçevesinde kullanılabilir
    gorsel = h.get("gorsel") or (kapak_uri if h.get("telefon") else None)
    return {"tur": "kart", "tip": "hikaye", "sure": 6.0, "gorsel": gorsel, "telefon": h.get("telefon"),
            "etiket": h.get("etiket"), "baslik": h.get("baslik") or senaryo["konu"], "alt": h.get("alt")}



# Bu markaların hikâyesini Mac'teki Hikâye Robotu atar (Reels'i "hikâyene ekle" ile, tıklanabilir + çıkartmalı).
# Ayrı video hikâyesi bu markalarda ATILMAZ (2026-11-27 kullanıcı kararı). Robotta oturumu olmayan marka listeye girmez.
ROBOT_HIKAYE = {x.strip() for x in os.environ.get("ROBOT_HIKAYE", "sitemucidi,sgb,markakarnem").split(",") if x.strip()}

def aciklama_denetle(aciklama: str, kod: str = "") -> str:
    """Ortak açıklama denetçisi (2026-11-27): TDK yazım + kesik satır + soru işareti + 3-5 hashtag. Hata yayını durdurmaz."""
    try:
        from . import aciklama_denetim as ad
        from . import llm

        def sor(istem: str) -> str:
            y = llm._gemini("Sen titiz bir Türkçe editörsün. Yalnız istenen JSON'u döndür.", istem)
            if not y:
                raise RuntimeError("gemini yok")
            return y

        r = ad.denetle(aciklama, "instagram", llm=sor if llm.izin("gemini") else None)
        if r["duzeltmeler"] or r["hatalar"]:
            log(f"açıklama denetimi [{kod}]: düzeltme={r['duzeltmeler'][:6]} uyarı={r['hatalar'][:3]}")
        return r["metin"] or aciklama
    except Exception as e:  # noqa: BLE001
        log(f"açıklama denetimi çalışmadı: {type(e).__name__}")
        return aciklama


def _uret_bir(kod: str, m: dict, tarayici, klasor: Path, senaryo: dict, aciklama: str, kaynak: str, anlatim: list[str] | None = None,
              hazir_parcalar: list | None = None) -> dict:
    from . import ses
    if hazir_parcalar and anlatim and len(anlatim) == len(hazir_parcalar) == len(senaryo["sahneler"]):
        anlatim_kaynagi = senaryo.get("anlatim_kaynagi") or "plan"  # ses günler önce üretildi ve denetlendi: metne dokunulmaz
    elif anlatim and len(anlatim) == len(senaryo["sahneler"]):
        hazir_parcalar = None
        anlatim_kaynagi = senaryo.get("anlatim_kaynagi") or "plan"
        if anlatim_kaynagi == "kural":  # planda kota doluyken kalıp metin yazıldıysa paylaşım günü yapay zekâyla yeniden dene
            yeni, yeni_kaynak = ses.anlatim_yaz(senaryo, m)
            if yeni_kaynak != "kural":
                anlatim, anlatim_kaynagi = yeni, yeni_kaynak
        anlatim = [ses.konusma_metni(a, m) for a in anlatim]  # eski planlarda rakam/işaret kalmasın
    else:
        hazir_parcalar = None
        anlatim, anlatim_kaynagi = ses.anlatim_yaz(senaryo, m)
    # P0 2026-12-01 kullanıcı kuralı: kalıp (kural) metin otomatik yayınlanmaz. Ekran metni ya da anlatım hâlâ kalıpsa
    # onaylı içerik bankası denenir; o da yoksa içerik TASLAK kalır (yayın yok, aynı gün sonraki çalıştırmada yeniden denenir).
    if kaynak == "kural" or anlatim_kaynagi == "kural":
        raise SesYok(f"TASLAK: metin kalıp (ekran: {kaynak}, anlatım: {anlatim_kaynagi}); yapay zekâ yeniden yazamadı, "
                     "onaylı içerik bankasında uygun içerik yok")
    anlatim, hazir_parcalar = kanca_onar(senaryo, anlatim, hazir_parcalar, m)
    from . import film as _film
    _film.SON_BILGI.clear()   # açılış bilgisi (ekran kancası, açılış kartı, ses parçaları) kalite denetimi için
    reel, ses_kaynagi = film_yap(tarayici, senaryo["sahneler"], m, klasor, "reel", senaryo["tohum"], anlatim=anlatim,
                                 hazir_parcalar=hazir_parcalar)
    film_bilgi = dict(_film.SON_BILGI)
    senaryo.update(anlatim=anlatim, anlatim_kaynagi=anlatim_kaynagi, ses_kaynagi=ses_kaynagi)
    log(f"anlatım ({anlatim_kaynagi}, ses: {ses_kaynagi}): {' / '.join(anlatim)}")
    if ses_kaynagi == "yok":
        raise SesYok("geçerli anlatım sesi üretilemedi (Gemini sesi yok/denetimden geçmedi); anlatımsız video yayınlanmaz")
    vh = video_denetle(reel)
    if vh:
        raise RuntimeError(f"video kalite: {vh}")
    reel = acilis_kalite(tarayici, reel, senaryo, m, klasor, anlatim, film_bilgi)
    kapak = kapak_kare(reel, klasor / "kapak.jpg", 1.2)
    hikaye, _ = film_yap(tarayici, [hikaye_sahnesi(senaryo, kapak.as_uri())], m, klasor, "hikaye", senaryo["tohum"] + "h")
    hh = video_denetle(hikaye, en_az=3, en_cok=15)
    if hh:
        raise RuntimeError(f"hikâye kalite: {hh}")
    senaryo["metin_kaynagi"] = kaynak
    aciklama = aciklama_denetle(aciklama, kod)
    (klasor / "aciklama.txt").write_text(aciklama, encoding="utf-8")
    json_kaydet(klasor / "senaryo.json", senaryo)
    return {"senaryo": senaryo, "aciklama": aciklama, "reel": reel, "hikaye": hikaye, "kapak": kapak}


def uret(kod: str, tarayici, klasor: Path, hazir: dict | None = None) -> dict:
    """hazir: bugünün plan öğesi (panelde görülen/düzenlenen içerik). Üretilemezse içerik baştan kurulur."""
    m = beyin.guncel_marka(kod)
    if hazir:
        try:
            s = beyin.iddia_kontrol(kod, hazir["senaryo"])  # plan günler önce kuruldu: kampanya/deneme hâlâ geçerli mi
            log(f"{kod}: bugünün planı kullanılıyor ({hazir['format']}: {hazir['konu']})")
            s["anlatim_kaynagi"] = hazir.get("anlatim_kaynagi") or "plan"
            from . import plan
            aciklama_plan, anlatim_plan = hazir["aciklama"], hazir.get("anlatim")
            if s.get("metin_kaynagi") == "kural" or s.get("anlatim_kaynagi") == "kural":
                # P0 2026-12-01: plan kota doluyken kalıp metinle kurulmuştu → yayın anında Gemini→Groq ile yeniden yaz
                ekran_degisti = False
                if s.get("metin_kaynagi") == "kural":
                    s2, ac2, k2 = beyin.parlat(s, m, kod, random.Random(s["tohum"]))
                    if k2 != "kural" and not beyin.metin_denetle(s2, ac2, m):
                        s, aciklama_plan, ekran_degisti = s2, ac2, True
                        s["metin_kaynagi"] = k2
                        log(f"{kod}: kalıp ekran metni yayın anında yeniden yazıldı ({k2})")
                if s.get("anlatim_kaynagi") == "kural" or ekran_degisti:   # iyi (gemini/groq) anlatım boşuna yeniden yazılmaz
                    from . import ses as _ses
                    an2, ak2 = _ses.anlatim_yaz(s, m)
                    if ak2 != "kural":
                        anlatim_plan, s["anlatim_kaynagi"] = an2, ak2
                        log(f"{kod}: anlatım yayın anında yeniden yazıldı ({ak2})")
                    elif ekran_degisti:
                        s["anlatim_kaynagi"] = "kural"   # yeni ekran metniyle eşleşen anlatım yazılamadı → son kapı taslağa alır
                hazir = {**hazir, "anlatim": anlatim_plan, "aciklama": aciklama_plan, "anlatim_kaynagi": s["anlatim_kaynagi"]}
                parcalar = None   # kalıp metnin hazır sesi kullanılmaz
                log(f"{kod}: plan kalıp metindi → ekran: {s.get('metin_kaynagi')}, anlatım: {s.get('anlatim_kaynagi')}")
                return _uret_bir(kod, m, tarayici, klasor, s, aciklama_plan, s.get("metin_kaynagi", "plan"), anlatim_plan,
                                 hazir_parcalar=None)
            parcalar = plan.hazir_ses(hazir, klasor)
            log(f"{kod}: {'önceden hazırlanmış ve denetlenmiş ses kullanılıyor' if parcalar else 'hazır ses yok; ses şimdi üretilecek'}")
            return _uret_bir(kod, m, tarayici, klasor, s, hazir["aciklama"], s.get("metin_kaynagi", "plan"), hazir.get("anlatim"),
                             hazir_parcalar=parcalar)
        except SesYok:
            raise  # başka formatla denemek de aynı ses servisine düşer (kota yakar); içerik ertelenir
        except Exception as e:
            log(f"{kod}: plan üretilemedi ({e}); içerik baştan kuruluyor")
            log(traceback.format_exc())
    atla: set[str] = set()
    son_hata = None
    for deneme in range(len(m["formatlar"]) + 2):  # her format bir kez + ağsız yedek
        senaryo = beyin.planla(kod, m, tarayici, klasor, atla=atla)
        rnd = random.Random(senaryo["tohum"])
        senaryo, aciklama, kaynak = beyin.parlat(senaryo, m, kod, rnd)
        hatalar = beyin.metin_denetle(senaryo, aciklama, m)
        if hatalar:
            log(f"{senaryo['format']} metin kalite hatası: {hatalar}; başka format deneniyor")
            son_hata = hatalar
            atla.add(senaryo["format"])
            continue
        try:
            return _uret_bir(kod, m, tarayici, klasor, senaryo, aciklama, kaynak)
        except SesYok:
            raise
        except Exception as e:
            son_hata = e
            log(f"{senaryo['format']} üretilemedi ({e}); başka format deneniyor")
            log(traceback.format_exc())
            atla.add(senaryo["format"])
            continue
    raise RuntimeError(f"hiçbir formatla içerik üretilemedi: {son_hata}")


def bugun_paylasildi_mi(ig: Instagram, kod: str) -> bool | None:
    """Hesapta bugün (TR) tarihli gönderi var mı? Liste okunamazsa None. Yalnız paylaşımı ENGELLEMEK için kullanılır:
    listede olmaması paylaşım olmadığının kanıtı değildir (belirsiz kayıt bununla yeniden paylaşılmaz)."""
    try:
        medya = ig.son_medyalar(10)
    except Exception as e:
        log(f"{kod}: hesaptaki son gönderiler okunamadı ({str(e)[:160]})")
        return None
    for md in medya:
        try:
            z = dt.datetime.fromisoformat(str(md.get("timestamp", "")).replace("+0000", "+00:00"))
        except ValueError:
            continue
        if z.tzinfo and z.astimezone(TR).date().isoformat() == bugun():
            return True
    return False


def yayinlanabilir(kod: str, ig: Instagram | None = None, panel: bool = True) -> bool:
    """Panelde açık VE anahtarı olan en az bir platform var mı? (Instagram Reels ya da dağıtım platformlarından biri)
    panel=False: panel ayarına bakmadan yalnız anahtarlar."""
    ig = ig or Instagram(kod)
    acik = platform_ayar.acik if panel else (lambda _k, _p: True)
    if ig.hazir and acik(kod, "instagram"):
        return True
    return any(acik(kod, p) and hazir(kod) for p, (hazir, _) in dagitim.PLATFORMLAR.items())


def _bugunku_kayit(kod: str, tarih: str) -> dict | None:
    return next((k for k in gecmis(kod) if k.get("tarih") == tarih and k.get("tur") == "reels"), None)


def gunluk(kod: str, zorla: bool = False) -> dict:
    tarih = bugun()
    yayin_acik = os.environ.get("YAYIN") == "acik"
    onceki = _bugunku_kayit(kod, tarih)
    if onceki and onceki.get("durum") in TAMAM_DURUMLAR and not zorla:
        if not (yayin_acik and onceki["durum"] == "onizleme"):
            if onceki["durum"] == "belirsiz":
                log(f"{kod}: bugünkü paylaşım belirsiz — elle kontrol edin; otomatik yeniden paylaşılmaz ({onceki.get('not_') or onceki.get('hata') or ''})")
            else:
                log(f"{kod}: bugün zaten yapıldı ({onceki['durum']})")
            return {**onceki, "atlandi": True}
    from . import plan
    ig = Instagram(kod)
    if yayin_acik and not zorla and not yayinlanabilir(kod, ig):
        # panelde bu hesabın paylaşılabilecek her platformu kapalı: üretim yapılmaz, kayıt yazılmaz (açılırsa sonraki koşu üretir)
        log(f"{kod}: panelde tüm platformlar kapalı → bugün üretilmedi")
        return {"tarih": tarih, "tur": "reels", "durum": "atlandi", "atlandi": True, "not_": "panelde tüm platformlar kapalı"}
    if ig.hazir:
        try:
            olc(kod, ig)
            plan.hesap_kaydet(kod, ig.hesap())
        except Exception as e:
            log(f"{kod} ölçüm hatası: {e}")
    if yayin_acik and ig.hazir and not zorla and bugun_paylasildi_mi(ig, kod):
        # geçmişte kayıt yok/hata ama hesapta bugünkü gönderi var (ör. yanıt alınamayan yayın): ikinci kez paylaşılmaz
        kayit = {"format": "?", "anahtar": "", **(onceki or {}), "tarih": tarih, "tur": "reels", "durum": "belirsiz",
                 "not_": "bugün hesapta paylaşım var, elle kontrol"}
        gecmis_guncelle(kod, kayit)
        log(f"{kod}: bugün hesapta paylaşım var → yeniden paylaşılmadı (belirsiz, elle kontrol)")
        return kayit
    klasor = CIKTI / tarih / kod
    try:
        hazir = plan.bugunku(kod, klasor)
    except Exception as e:
        log(f"{kod}: plan okunamadı ({e})")
        hazir = None
    try:
        with sync_playwright() as p:
            tarayici = p.chromium.launch(args=["--disable-gpu", "--font-render-hinting=none"])
            try:
                sonuc = uret(kod, tarayici, klasor, hazir)
            finally:
                tarayici.close()
    except SesYok as e:
        taslak = str(e).startswith("TASLAK")
        kayit = {"tarih": tarih, "tur": "reels", "durum": "taslak" if taslak else "ertelendi", "hata": str(e)[:300], "format": "?",
                 "anahtar": "", "not_": ("kalıp metin otomatik yayınlanmaz (P0 kuralı); hiçbir platforma paylaşılmadı, onaylı içerik "
                                         "bankası boş — sonraki çalıştırmada yapay zekâyla yeniden denenir" if taslak else
                                         "geçerli anlatım sesi yok; bu çalıştırmada hiçbir platforma paylaşılmadı, sonraki çalıştırmada yeniden denenir")}
        gecmis_guncelle(kod, kayit)
        log(f"{kod}: ertelendi — {e}")
        return kayit
    s = sonuc["senaryo"]
    kayit = {
        "tarih": tarih, "tur": "reels", "format": s["format"], "anahtar": s["anahtar"], "ek_anahtarlar": s.get("ek_anahtarlar", []),
        "konu": s["konu"], "baslik": next((x.get("baslik") for x in s["sahneler"] if x.get("baslik")), s["konu"]),
        "metin_kaynagi": s["metin_kaynagi"], "durum": "onizleme", "klasor": str(klasor.relative_to(CIKTI.parent)),
        "anlatim": s.get("anlatim"), "ses_kaynagi": s.get("ses_kaynagi"), "aciklama": sonuc["aciklama"],
    }
    if s.get("kalite"):  # 2026-12-24: açılış kalite puanı (ölçümle karşılaştırmak için; olcum ayrıntısı klasördeki kalite.json'da)
        kayit["acilis_kalite"] = {k: s["kalite"].get(k) for k in ("puan", "gecti", "sorunlar", "yeniden")}
    _SUREN[kod] = {"kayit": kayit, "yayin_basladi": False}
    try:  # video yedeği: bir platform hata verirse sonradan yalnız o platforma gönderilebilsin (eksik komutu)
        yedek = CIKTI / f"{tarih}-{kod}-reel.mp4"
        shutil.copyfile(sonuc["reel"], yedek)
        if plan.yukle(yedek):
            kayit["video_yedek"] = yedek.name
    except Exception as e:
        log(f"video yedeği yüklenemedi: {e}")
    try:  # panelde geçmiş içeriğin kapağı görünsün (GitHub sürüm dosyası; sunucuya yük yok)
        on = CIKTI / f"{tarih}-{kod}.jpg"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(sonuc["kapak"]), "-vf", "scale=360:-2", "-q:v", "5", str(on)], check=True)
        if plan.yukle(on):
            kayit["gorsel"] = plan.gorsel_url(on.name, "y")
    except Exception as e:
        log(f"kapak panele yüklenemedi: {e}")
    ig_acik = platform_ayar.acik(kod, "instagram")
    if yayin_acik:
        if not ig_acik:  # panelde Instagram Reels kapalı → Reels de hikâye de atlanır; diğer platformlar yine denenir
            kayit["ig_kapali"] = True
            log(f"{kod} instagram → {platform_ayar.NOT}")
        elif not ig.hazir:
            kayit["hata"] = f"Instagram anahtarı yok (IG_{kod.upper()}_ID/TOKEN ya da IG_TOKEN + META_{kod.upper()}_IG_ID)"
            kayit["durum"] = "hata"
            log(kayit["hata"])
        else:
            _SUREN[kod]["yayin_basladi"] = True
            try:
                b = ig.reels(sonuc["reel"], sonuc["aciklama"])
                kayit.update(durum="yayinlandi", medya_id=b["id"], link=b.get("permalink"), yayin_zamani=simdi().isoformat())
            except InstagramHatasi as e:  # yayından önce kesin hata (kapsayıcı/yükleme/işleme): yayımlanmadı
                kayit.update(durum="hata", hata=str(e)[:300])
                log(f"Reels paylaşılamadı: {e}")
            except Exception as e:  # BelirsizYayin ya da beklenmeyen hata: gönderi gitmiş olabilir
                kayit.update(durum="belirsiz", hata=f"{type(e).__name__}: {str(e)[:280]}",
                             not_="Reels gönderildi ama sonucu alınamadı; elle kontrol, otomatik yeniden paylaşılmaz")
                log(f"Reels BELİRSİZ ({type(e).__name__}): {e} — hikâye ve diğer platformlar bu çalıştırmada atlandı")
            if kayit["durum"] in ("yayinlandi", "belirsiz"):
                gecmis_guncelle(kod, kayit)  # sonraki adımlar çökse/iş kesilse de kimlik ve durum kalsın
            if kayit["durum"] == "yayinlandi" and not platform_ayar.acik(kod, "instagram_hikaye"):
                kayit["hikaye_kapali"] = True
                log(f"{kod} instagram_hikaye → {platform_ayar.NOT}")
            elif kayit["durum"] == "yayinlandi" and kod in ROBOT_HIKAYE:
                kayit["hikaye_robot"] = True
            elif kayit["durum"] == "yayinlandi":
                try:
                    h = ig.hikaye(sonuc["hikaye"])
                    kayit["hikaye_id"] = h["id"]
                except Exception as e:  # ağ hatası dahil: hikâye düşerse Reels kaydı bozulmaz
                    kayit["hikaye_hata"] = f"{'BELIRSIZ: ' if isinstance(e, BelirsizYayin) else ''}{str(e)[:280]}"
                    log(f"hikâye paylaşılamadı: {e}")
        if kayit["durum"] == "belirsiz":
            kayit["platformlar"] = {"instagram": f"BELIRSIZ: {kayit.get('hata', '')[:200]}"}
            gecmis_guncelle(kod, kayit)
            _SUREN.pop(kod, None)
            log(f"{kod}: belirsiz — {kayit['format']} — {kayit['baslik']}")
            return kayit
        # Diğer platformlar (Facebook, YouTube Shorts, TikTok) Instagram'dan bağımsız denenir
        etiketler = re.findall(r"#\w+", sonuc["aciklama"])
        if kod in _SUREN:
            _SUREN[kod]["yayin_basladi"] = True  # dağıtım başladı: beklenmeyen hata 'belirsiz' yazılsın, yeniden paylaşılmasın
        kayit["platformlar"] = dagitim.dagit(kod, sonuc["reel"], sonuc["aciklama"], etiketler)
        if kayit.get("ig_kapali"):
            kayit["platformlar"]["instagram"] = kayit["platformlar"]["instagram_hikaye"] = platform_ayar.NOT
        else:
            kayit["platformlar"]["instagram"] = kayit.get("link") or (
                f"http-ig-medya:{kayit['medya_id']}" if kayit.get("medya_id") else
                (f"HATA: {kayit['hata']}" if kayit.get("hata") else "atlandı: anahtar yok"))
            kayit["platformlar"]["instagram_hikaye"] = platform_ayar.NOT if kayit.get("hikaye_kapali") else \
                "robot: Hikâye Robotu paylaşır" if kayit.get("hikaye_robot") else ("http-ig-hikaye:" + kayit["hikaye_id"]) if kayit.get("hikaye_id") else (
                f"HATA: {kayit['hikaye_hata']}" if kayit.get("hikaye_hata") else "atlandı")
        degerler = [str(v) for v in kayit["platformlar"].values()]
        if any(v.startswith(("http", "tiktok-taslak")) for v in degerler):
            kayit["durum"] = "yayinlandi"
        elif kayit.get("ig_kapali") and any(v.startswith("BELIRSIZ") for v in degerler):
            # Instagram panelde kapalı, başka platform belirsiz: 'onizleme' kalırsa sonraki koşu yeniden paylaşırdı
            kayit.update(durum="belirsiz", not_="bir platformda sonuç alınamadı; elle kontrol, otomatik yeniden paylaşılmaz")
        elif kayit.get("ig_kapali") and any(v.startswith("HATA") for v in degerler):
            kayit.update(durum="hata", hata=next(v for v in degerler if v.startswith("HATA"))[:300])
        elif all(v.startswith("atlandı") for v in degerler if v) and not ig.hazir:
            # bu markanın hiçbir hesabı henüz bağlı değil: hata sayma, önizleme olarak kalsın
            kayit.update(durum="onizleme", hata=None, not_="hiçbir platform anahtarı yok")
    gecmis_guncelle(kod, kayit)
    _SUREN.pop(kod, None)
    log(f"{kod}: {kayit['durum']} — {kayit['format']} — {kayit['baslik']}")
    return kayit


def _ig_tamamla(kod: str, k: dict, pl: dict, video: Path, aciklama: str, ig_tekrar: bool, hikaye_tekrar: bool) -> int:
    """Instagram Reels'i (kesin hata almışsa) ve hikâyeyi tamamlar. Hikâyede Reels videosu kullanılır (≤60 sn).
    Her denemeden önce sayaç kaydedilir; yanıt alınamazsa BELIRSIZ yazılır ve bir daha denenmez."""
    ig, tamam = Instagram(kod), 0
    if not ig.hazir:
        return 0
    if ig_tekrar:
        k["ig_tekrar"] = k.get("ig_tekrar", 0) + 1
        gecmis_guncelle(kod, k)
        log(f"{kod}: Instagram Reels yeniden deneniyor ({k['ig_tekrar']}. tekrar)")
        try:
            b = ig.reels(video, aciklama)
            k.update(medya_id=b["id"], link=b.get("permalink"), yayin_zamani=simdi().isoformat(), hata=None)
            pl["instagram"] = b.get("permalink") or f"http-ig-medya:{b['id']}"
            tamam += 1
        except InstagramHatasi as e:
            pl["instagram"] = f"HATA: {str(e)[:290]}"
        except Exception as e:
            pl["instagram"] = f"BELIRSIZ: {type(e).__name__}: {str(e)[:250]}"
            k["not_"] = "Reels yeniden gönderildi ama sonucu alınamadı; elle kontrol, otomatik yeniden paylaşılmaz"
        k["platformlar"] = pl
        gecmis_guncelle(kod, k)
    if hikaye_tekrar and str(pl.get("instagram", "")).startswith("http"):
        k["hikaye_tekrar"] = k.get("hikaye_tekrar", 0) + 1
        gecmis_guncelle(kod, k)
        try:
            h = ig.hikaye(video)
            k["hikaye_id"], k["hikaye_hata"] = h["id"], None
            pl["instagram_hikaye"] = "http-ig-hikaye:" + h["id"]
            tamam += 1
        except Exception as e:
            k["hikaye_hata"] = f"{'BELIRSIZ: ' if isinstance(e, BelirsizYayin) else ''}{str(e)[:280]}"
            pl["instagram_hikaye"] = f"HATA: {k['hikaye_hata']}"
            log(f"{kod}: hikâye yine paylaşılamadı: {e}")
        k["platformlar"] = pl
        gecmis_guncelle(kod, k)
    return tamam


def eksik(kodlar: list[str] | None = None, elle: bool = False) -> int:
    """Bugün yayınlanmış ama bir platforma (Facebook vb.) gidememiş içeriği yalnız o platforma gönderir.
    Instagram'a yalnız kesin hata (medya kimliği yok) almışsa en çok 3 kez yeniden gönderir; hikâyesi eksikse tamamlar.
    Video: sürüm yedeği, yoksa Instagram'daki yayından.
    elle=True (panel "Düzelt"): otomatik deneme sayısı (3) dolmuş olsa da bir kez daha dener; BELIRSIZ yine ASLA yeniden gönderilmez."""
    sinir = 99 if elle else 3
    import requests
    from . import plan
    tarih, tamam = bugun(), 0
    for kod in kodlar or marka_kodlari():
        k = next((x for x in gecmis(kod) if x.get("tarih") == tarih and x.get("tur") == "reels"), None)
        pl = (k or {}).get("platformlar") or {}
        hatali = [p for p, v in pl.items() if str(v).startswith("HATA") and p not in ("instagram", "instagram_hikaye")]  # BELIRSIZ değil
        hatali += [p for p in dagitim.PLATFORMLAR if pl and p not in pl]  # sonradan eklenen platform (ör. Facebook hikâye)
        # anahtarı sonradan eklenen platform (ör. YouTube): bugünkü içerik de oraya gitsin
        hatali += [p for p, (hazir, _) in dagitim.PLATFORMLAR.items()
                   if str(pl.get(p, "")).startswith("atlandı: anahtar") and hazir(kod) and p not in hatali]
        # Instagram yalnız KESİN hata ise (yayından önce düştü, medya kimliği yok) yeniden denenir; BELIRSIZ asla
        ig_tekrar = bool(k) and str(pl.get("instagram", "")).startswith("HATA") and not k.get("medya_id") \
            and k.get("ig_tekrar", 0) < sinir and platform_ayar.acik(kod, "instagram")
        hk = str(pl.get("instagram_hikaye", "atlandı"))
        hikaye_tekrar = bool(k) and kod not in ROBOT_HIKAYE and "BELIRSIZ" not in hk and hk.startswith(("HATA", "atlandı")) \
            and not hk.startswith(("atlandı: anahtar", platform_ayar.NOT)) and k.get("hikaye_tekrar", 0) < sinir \
            and platform_ayar.acik(kod, "instagram_hikaye") \
            and (ig_tekrar or str(pl.get("instagram", "")).startswith("http"))
        if not k or k.get("durum") != "yayinlandi" or not (hatali or ig_tekrar or hikaye_tekrar):
            continue
        klasor = CIKTI / "eksik" / kod
        klasor.mkdir(parents=True, exist_ok=True)
        video = plan.indir(k["video_yedek"], klasor) if k.get("video_yedek") else None
        aciklama = k.get("aciklama") or ""
        try:
            if (not video or not aciklama) and k.get("medya_id"):
                md = Instagram(kod)._istek("GET", k["medya_id"], fields="media_url,caption")
                aciklama = aciklama or md.get("caption", "")
                if not video and md.get("media_url"):
                    video = klasor / "reel.mp4"
                    r = requests.get(md["media_url"], timeout=300)
                    r.raise_for_status()
                    video.write_bytes(r.content)
        except Exception as e:
            log(f"{kod}: eksik platform için video alınamadı: {gizle(str(e))[:160]}")
            continue
        if not video or not aciklama:
            log(f"{kod}: eksik platform için video/açıklama yok")
            continue
        if ig_tekrar or hikaye_tekrar:
            tamam += _ig_tamamla(kod, k, pl, video, aciklama, ig_tekrar, hikaye_tekrar)
        if hatali:
            log(f"{kod}: eksik platformlar tamamlanıyor: {', '.join(hatali)}")
            k["platformlar"] = dagitim.dagit(kod, video, aciklama, re.findall(r"#\w+", aciklama), onceki=pl)
            gecmis_guncelle(kod, k)
            tamam += sum(1 for p in hatali if str(k["platformlar"].get(p, "")).startswith("http"))
    log(f"eksik: {tamam} platform tamamlandı")
    return 0


# ---------------- ölçüm ve öğrenme ----------------

def olc(kod: str, ig: Instagram | None = None) -> None:
    ig = ig or Instagram(kod)
    if not ig.hazir:
        return
    ks = gecmis(kod)
    sinir_eski = (simdi() - dt.timedelta(days=21)).isoformat()
    sinir_yeni = (simdi() - dt.timedelta(hours=24)).isoformat()
    for k in ks:
        if k.get("medya_id") and sinir_eski <= k.get("yayin_zamani", "") <= sinir_yeni:
            try:
                k["olcum"] = ig.olcumler(k["medya_id"])
                k["olcum_zamani"] = simdi().isoformat()
            except InstagramHatasi as e:
                log(f"ölçüm alınamadı {k['medya_id']}: {e}")
    olculen = [k for k in ks if k.get("olcum")]
    if olculen:
        erisim = [max(1, k["olcum"].get("reach") or 0) for k in olculen]
        oran = [((k["olcum"].get("likes") or 0) + 2 * (k["olcum"].get("comments") or 0) + 3 * (k["olcum"].get("saved") or 0)
                 + 4 * (k["olcum"].get("shares") or 0)) / max(1, k["olcum"].get("reach") or 0) for k in olculen]
        me, mo = statistics.median(erisim) or 1, statistics.median(oran) or 1e-6
        for k, e, o in zip(olculen, erisim, oran):
            k["skor"] = round(0.5 * e / me + 0.5 * o / mo, 3)
    gecmis_yaz(kod, ks)


# ---------------- rapor ve anahtar yenileme ----------------

def rapor(tarih: str | None = None) -> str:
    """Bugünün içerikleri için Markdown özet (önizleme e-postası / hata bildirimi)."""
    tarih = tarih or bugun()
    satir = [f"## {tarih} içerikleri", ""]
    for kod in marka_kodlari():
        k = next((x for x in gecmis(kod) if x.get("tarih") == tarih and x.get("tur") == "reels"), None)
        if not k:
            continue
        m = marka(kod)
        satir.append(f"### {m['ad']} — {k.get('durum')}")
        satir.append(f"- Format: `{k.get('format')}` · Konu: {k.get('konu', '')} · Metin: {k.get('metin_kaynagi', '-')}")
        if k.get("link"):
            satir.append(f"- Instagram: {k['link']}")
        if k.get("hata"):
            satir.append(f"- **Hata:** {k['hata']}")
        if k.get("hikaye_hata"):
            satir.append(f"- **Hikâye hatası:** {k['hikaye_hata']}")
        if k.get("not_"):
            satir.append(f"- Not: {k['not_']}")
        yol = CIKTI.parent / k.get("klasor", "") / "aciklama.txt"
        if k.get("klasor") and yol.exists():
            satir += ["", "<details><summary>Açıklama metni</summary>", "", "```", yol.read_text(encoding="utf-8"), "```", "</details>"]
        satir.append("")
    return "\n".join(satir)


def sayfa_sitesi(sayfa: str, t: str, m: dict) -> str:
    """Facebook sayfasının 'web sitesi' alanı markanın sitesini göstermiyorsa yazar (sayfa ↔ site kimlik bağı, SEO)."""
    import requests
    from .dagitim import GRAPH
    site = m.get("site", "")
    try:
        w = requests.get(f"{GRAPH}/{sayfa}", params={"fields": "website", "access_token": t}, timeout=30).json().get("website", "") or ""
        if m.get("site_kisa", "~") in w:
            return "site ✓"
        r = requests.post(f"{GRAPH}/{sayfa}", data={"website": site, "access_token": t}, timeout=30)
        return "site yazıldı ✓" if r.ok else f"site yazılamadı ({r.status_code}: {r.text[:120]})"
    except Exception as e:
        return f"site ? {type(e).__name__}"


def kontrol() -> int:
    """Bağlantı denemesi: her markanın Instagram hesabını ve Facebook sayfa erişimini okur (paylaşım yapmaz, anahtar yazdırmaz)."""
    import requests
    from .dagitim import GRAPH, _sayfa_anahtari
    hata = 0
    if os.environ.get("IG_TOKEN"):  # anahtarın izinleri (anahtarın kendisi yazılmaz): hangi izin hangi hesaplar için verilmiş
        try:
            j = requests.get(f"{GRAPH}/debug_token", params={"input_token": os.environ["IG_TOKEN"], "access_token": os.environ["IG_TOKEN"]},
                             timeout=30).json()
            if "error" in j:
                log(f"anahtar izinleri: {j['error'].get('message', '')[:200]}")
            d = j.get("data", {})
            pr = requests.get(f"{GRAPH}/me/permissions", params={"access_token": os.environ["IG_TOKEN"]}, timeout=30).json()
            if "data" in pr:  # depo herkese açık: izin adları/hedef kimlikleri loga yazılmaz, yalnız sayılar
                durumlar = [x.get("status") for x in pr["data"]]
                log(f"  verilen izinler: {durumlar.count('granted')} verildi, {len(durumlar) - durumlar.count('granted')} verilmedi")
            else:
                log(f"  izin listesi okunamadı: {pr.get('error', {}).get('message', '')[:160]}")
            if d.get("scopes"):
                log(f"  izin sayısı: {len(d['scopes'])}")
            log(f"anahtar geçerli={d.get('is_valid')} bitiş={d.get('expires_at')}")
            for g in d.get("granular_scopes", []):
                hedef = g.get("target_ids")
                log(f"  ayrıntılı izin: {f'{len(hedef)} hedef' if hedef else 'tümü'}")
        except Exception as e:
            log(f"anahtar izinleri okunamadı: {type(e).__name__}")
    for kod in marka_kodlari():
        ig = Instagram(kod)
        satir = [f"{kod:12}"]
        if ig.hazir:
            try:
                h = ig.hesap()
                satir.append(f"IG ✓ @{h.get('username')} ({h.get('followers_count')} takipçi) kimlik={ig.kimlik}")
            except InstagramHatasi as e:
                hata = 1
                satir.append(f"IG ✗ {str(e)[:120]}")
        else:
            satir.append("IG – anahtar/kimlik yok")
        if os.environ.get(f"META_{kod.upper()}_PAGE_ID"):
            try:
                sayfa, t = _sayfa_anahtari(kod)
                g = requests.get(f"{GRAPH}/me/accounts", params={"fields": "id,tasks", "limit": 50, "access_token": os.environ["IG_TOKEN"]}, timeout=30)
                gorev = next((a.get("tasks") for a in (g.json() or {}).get("data", []) if a.get("id") == sayfa), "sayfa listede yok") if g.ok else None
                b = requests.get(f"{GRAPH}/{sayfa}", params={"fields": "instagram_business_account,connected_instagram_account", "access_token": t}, timeout=30).json()
                bagli = (b.get("instagram_business_account") or b.get("connected_instagram_account") or {}).get("id")
                ib = (b.get("instagram_business_account") or {}).get("id")
                cb = (b.get("connected_instagram_account") or {}).get("id")
                kim = getattr(ig, "kimlik", None)
                satir.append(f"IG↔sayfa işletme={'✓' if ib == kim else ('başka' if ib else 'yok')} bağlı={'✓' if cb == kim else ('başka' if cb else 'yok')}")
                satir.append(f"FB sayfa ✓ {sayfa} görevler={gorev}" if g.ok else f"FB sayfa ? ({g.status_code}: {g.text[:160]})")
                satir.append(sayfa_sitesi(sayfa, t, marka(kod)))
            except Exception as e:
                hata = 1
                satir.append(f"FB sayfa ✗ {str(e)[:120]}")
        else:
            satir.append("FB sayfa – kimlik yok")
        print(gizle("  ".join(satir)), flush=True)
    return hata


def anahtar_yenile() -> None:
    """Instagram ile Giriş anahtarlarını uzatır ve GitHub sırrına yazar (GH_PAT gerekir). Anahtar yazdırılmaz."""
    pat, depo = os.environ.get("GH_PAT"), os.environ.get("GITHUB_REPOSITORY")
    for kod in marka_kodlari():
        ig = Instagram(kod)
        if not ig.hazir:
            continue
        yeni = ig.anahtar_yenile()
        if not yeni:
            continue
        if not (pat and depo):
            log(f"{kod}: anahtar yenilendi ama GH_PAT yok, sırra yazılamadı")
            continue
        r = subprocess.run(["gh", "secret", "set", f"IG_{kod.upper()}_TOKEN", "-R", depo], input=yeni, text=True,
                           env={**os.environ, "GH_TOKEN": pat}, capture_output=True)
        log(f"{kod}: anahtar {'güncellendi' if r.returncode == 0 else 'GÜNCELLENEMEDİ: ' + r.stderr[:200]}")


def plan_komutu() -> int:
    """Gün içinde birkaç kez: panel isteklerini işler, 7 günlük planı tamamlar, takipçi sayılarını kaydeder, panele bildirir."""
    from . import panel, plan
    for kod in marka_kodlari():
        ig = Instagram(kod)
        if ig.hazir:
            try:
                plan.hesap_kaydet(kod, ig.hesap())
            except Exception as e:
                log(f"{kod} hesap bilgisi alınamadı: {e}")
    from . import strateji
    for kod in marka_kodlari():  # haftalık araştırma (tutan içerikler, rakipler, sorular, mevsim); eskiyse yenilenir
        strateji.arastir(kod, beyin.guncel_marka(kod))
    yanit = panel.gonder(donus=True) or {}
    with sync_playwright() as p:
        tarayici = p.chromium.launch(args=["--disable-gpu", "--font-render-hinting=none"])
        try:
            sonuc = plan.panel_isle(yanit, tarayici)
            yeni = plan.hafta_plani(tarayici)
        finally:
            tarayici.close()
    try:   # kalıp ekran metni yayın gününe kalmasın (akşam kota bitince taslağa düşüyordu)
        parlak = plan.metin_parlat()
        log(f"kalıp metin parlatma: {parlak} plan günü yeniden yazıldı")
    except Exception as e:
        log(f"kalıp metin parlatma çalışmadı: {type(e).__name__}: {str(e)[:160]}")
    try:
        sesli = plan.ses_hazirla()
        log(f"ses hazırlama: {sesli} plan gününe denetlenmiş ses eklendi")
    except Exception as e:
        log(f"ses hazırlama çalışmadı: {type(e).__name__}: {str(e)[:160]}")
    panel.onay(sonuc)
    panel.gonder()
    tut = set()
    for kod in marka_kodlari():
        tut |= {f"{g}-{kod}{u}" for g in plan.oku(kod) for u in (".jpg", ".zip", "-ses.npz")}
        tut |= {f"{k['tarih']}-{kod}.jpg" for k in gecmis(kod) if k.get("tarih", "") >= (simdi().date() - dt.timedelta(days=15)).isoformat()}
        tut |= {k["video_yedek"] for k in gecmis(kod) if k.get("video_yedek") and k.get("tarih", "") >= (simdi().date() - dt.timedelta(days=3)).isoformat()}
        # Yarış koruması: günlük koşu videoyu yükleyip gecmis.json'u henüz commit etmeden plan koşusu temizlerse
        # yeni yedek silinir (2026-12-04 davetiyeler → WhatsApp 404). Son 3 günün yedeklerini adından koru.
        tut |= {f"{(simdi().date() - dt.timedelta(days=i)).isoformat()}-{kod}{u}" for i in range(4) for u in ("-reel.mp4", ".jpg")}
    plan.temizle(tut)
    log(f"plan: {yeni} yeni gün, panel: {len(sonuc['uygulanan'])} uygulandı, {len(sonuc['reddedilen'])} reddedildi, {len(sonuc['tanitim'])} tanıtım")
    return 0


def nabiz_tarihi() -> str:
    """Varsayılan denetim günü: TR saati 12:00'den önceyse dün, değilse bugün.
    GitHub zamanlayıcısı 22:00 nabzını ertesi sabaha (ör. 07:09) kaydırabiliyor; günün ilk Reels'i 12:30'da
    olduğundan öğleden önce 'bugün' denetlenirse her marka yanlışlıkla 'hiç üretim yapılmadı' görünür."""
    s = simdi()
    return (s.date() - dt.timedelta(days=1)).isoformat() if s.hour < 12 else s.date().isoformat()


def nabiz(tarih: str | None = None) -> int:
    """Gün sonu (22:00) denetimi: o gün Instagram'a paylaşılamayan marka varsa listeler ve 1 döner (akış e-posta bildirimi açar)."""
    tarih = tarih or nabiz_tarihi()
    sorun = []
    for kod in marka_kodlari():
        k = next((x for x in gecmis(kod) if x.get("tarih") == tarih and x.get("tur") == "reels"), None)
        if not k and not yayinlanabilir(kod) and yayinlanabilir(kod, panel=False):
            continue  # anahtarı olan platformların hepsi panelde kapalı: bilerek üretilmedi, sorun değil
        if not k:
            sorun.append(f"- **{marka(kod)['ad']}**: {tarih} günü hiç üretim yapılmadı")
        elif k.get("durum") != "yayinlandi":
            sorun.append(f"- **{marka(kod)['ad']}**: {k.get('durum')} — {str(k.get('hata') or k.get('not_') or '')[:300]}")
    if sorun:
        print(f"{tarih} günü paylaşılamayan markalar (yarın sistem kendisi yeniden dener; 'belirsiz' olanlar elle kontrol edilmeli):\n")
        print(gizle("\n".join(sorun)))
        return 1
    print(f"{tarih}: dört markanın paylaşımı da tamam.")
    return 0


# ---------------- zamanlama ----------------

def zamani_gelenler() -> list[str]:
    s = simdi()
    sonuc = []
    for kod in marka_kodlari():
        saat = marka(kod)["saat"]["reels"]
        hh, mm = map(int, saat.split(":"))
        if s.hour * 60 + s.minute >= hh * 60 + mm - 30:  # GitHub zamanlayıcısı gecikebilir
            sonuc.append(kod)
    return sonuc


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("komut", choices=["otomatik", "uret", "olc", "rapor", "yenile", "kontrol", "nabiz", "plan", "etkilesim", "eksik", "claude-parlat"])
    ap.add_argument("--marka", action="append")
    ap.add_argument("--zorla", action="store_true")
    ap.add_argument("--format", help="deneme için formatı zorla")
    ap.add_argument("--tarih", help="nabiz: denetlenecek gün (YYYY-AA-GG); boşsa 12:00'den önce dün, sonra bugün")
    a = ap.parse_args(argv)
    if a.format:
        os.environ["OTOPILOT_FORMAT"] = a.format
    if a.komut == "rapor":
        print(rapor())
        return 0
    if a.komut == "yenile":
        anahtar_yenile()
        return 0
    if a.komut == "kontrol":
        return kontrol()
    if a.komut == "nabiz":
        return nabiz(a.tarih)
    if a.komut == "plan":
        return plan_komutu()
    if a.komut == "claude-parlat":   # yalnız Mac (OTOPILOT_CLAUDE); plan.json'u değiştirir, gönderimi Mac betiği yapar
        from . import plan
        n = plan.claude_parlat(a.marka)
        log(f"claude parlatma: {n} plan günü Claude'la yeniden yazıldı")
        return 0
    if a.komut == "etkilesim":
        from . import etkilesim
        return etkilesim.calistir()
    if a.komut == "eksik":
        return eksik(a.marka)
    kodlar = a.marka or (zamani_gelenler() if a.komut == "otomatik" else marka_kodlari())
    if kodlar and a.komut != "olc" and os.environ.get("YAYIN") == "acik":
        from . import panel
        panel.gonder()  # paylaşımdan önce panelin güncel platform ayarları (ulaşılamazsa son bilinen ayar kullanılır)
    hata = 0
    for kod in kodlar:
        try:
            if a.komut == "olc":
                olc(kod)
            else:
                k = gunluk(kod, zorla=a.zorla)
                if k.get("durum") in ("hata", "belirsiz") and not k.get("atlandi"):
                    hata = 1
        except Exception as e:
            hata = 1
            log(f"{kod} HATA: {e}")
            log(traceback.format_exc())
            gecmis_guncelle(kod, hata_kaydi(kod, e))
    return hata


def hata_kaydi(kod: str, e: Exception) -> dict:
    """Beklenmeyen hatada yazılacak kayıt. Reels yayımlandıysa kayıt (medya_id ile) korunur; yayın denemesi başlamış ama
    sonucu bilinmiyorsa 'belirsiz' (yeniden paylaşılmaz); hiç başlamadıysa 'hata' (sonraki çalıştırma yeniden dener)."""
    suren = _SUREN.pop(kod, None)
    if suren and suren["kayit"].get("medya_id"):
        return {**suren["kayit"], "durum": "yayinlandi", "not_": f"Reels yayında; sonraki adımda hata: {str(e)[:250]}"}
    if suren and (suren["yayin_basladi"] or suren["kayit"].get("durum") == "belirsiz"):
        return {**suren["kayit"], "durum": "belirsiz", "hata": str(e)[:300],
                "not_": "yayın denemesi sırasında beklenmeyen hata; elle kontrol, otomatik yeniden paylaşılmaz"}
    return {"tarih": bugun(), "tur": "reels", "durum": "hata", "hata": str(e)[:300], "format": "?", "anahtar": ""}


if __name__ == "__main__":
    sys.exit(main())
