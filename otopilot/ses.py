"""Seslendirme + fon müziği. Kalıcı kural: her Reels anlatıcı, çarpıcı, heyecanlı, dinletecek tonda seslendirilir;
arkada telifsiz müzik çalar, konuşurken müzik kısılır. Geçerli anlatım sesi yoksa içerik o çalıştırmada yayınlanmaz (ertelenir):
  anlatım metni : Gemini (denetimli) → kural metni
  ses           : Gemini TTS (markanın sesi) → edge-tts (yalnız edge_izinli markada) → yoksa ertelenir
  müzik         : muzik/<kod>/*.mp3 ya da muzik/*.mp3 varsa o, yoksa kodla sentez (otopilot/muzik.py)
"""
from __future__ import annotations

import asyncio
import base64
from concurrent.futures import ThreadPoolExecutor
import os
import re
import subprocess
import tempfile
import wave
from pathlib import Path

import numpy as np
import requests

from . import llm, muzik
from .ortak import KOK, log

SR = muzik.SR
GEMINI = "https://generativelanguage.googleapis.com/v1beta"
VARSAYILAN_TARZ = ("Sen heyecanlı, çarpıcı ve dinleten bir Instagram Reels anlatıcısısın. Enerjik, vurgulu, merak uyandıran, "
                   "akıcı ve hızlı tempoda; gülümseyerek konuşur gibi, doğal Türkçe telaffuzla oku. Satır sonlarında kısa nefes payı bırak.")
EDGE_VARSAYILAN = "tr-TR-AhmetNeural"
_tts_modeller: list[str] | None = None


# ---------------- anlatım metni ----------------

_BIR = ["", "bir", "iki", "üç", "dört", "beş", "altı", "yedi", "sekiz", "dokuz"]
_ON = ["", "on", "yirmi", "otuz", "kırk", "elli", "altmış", "yetmiş", "seksen", "doksan"]


def sayi_yazi(n: int) -> str:
    """0–999999 Türkçe okunuşu (seslendirme rakamı yanlış okumasın, doğrulama da tutarlı olsun)."""
    if n == 0:
        return "sıfır"
    if n >= 1_000_000:
        return str(n)
    def uc(x: int) -> str:
        y, o, b = x // 100, (x // 10) % 10, x % 10
        return " ".join(p for p in (("yüz" if y == 1 else f"{_BIR[y]} yüz") if y else "", _ON[o], _BIR[b]) if p)
    bin_, kalan = divmod(n, 1000)
    bas = ("bin" if bin_ == 1 else f"{uc(bin_)} bin") if bin_ else ""
    return " ".join(p for p in (bas, uc(kalan)) if p)


def _rakamlari_yaz(m: str) -> str:
    m = re.sub(r"(\d)\.(\d{3})\b", r"\1\2", m)  # 1.700 → 1700
    return re.sub(r"\b\d{1,6}\b", lambda x: sayi_yazi(int(x.group(0))), m)


def konusma_metni(metin: str, marka: dict) -> str:
    """Ekran yazısını seslendirmeye uygun hâle getirir (%, ₺, adres, kısaltma)."""
    m = str(metin or "")
    m = re.sub(r"\+\s*%\s*(\d+)", r"yüzde \1 fazla", m)
    m = re.sub(r"%\s*(\d+)", r"yüzde \1", m)
    m = re.sub(r"₺\s*([\d.,]+)", r"\1 lira", m)
    m = re.sub(r"\s*\+\s*KDV", " artı KDV", m)
    m = re.sub(r"\b[\w-]+\.(?:com\.tr|net\.tr|org\.tr|com|tr|net)\b", marka["ad"], m)
    m = m.replace("&", " ve ").replace("…", "").replace("→", "").replace("|", ",")
    m = re.sub(r"(\d+)\s*/\s*100\b", r"100 üzerinden \1", m)  # 77/100 → "100 üzerinden 77"
    m = re.sub(r"\s*\([^)]*\)", "", m)          # parantez içi (İngilizce terim vb.) okunmaz
    m = re.sub(r"(^|[.!?]\s+)\d+[.)]\s+", r"\1", m)  # "1. Tasarımı seçin" → "Tasarımı seçin"
    m = m.replace(" — ", ", ").replace("—", ", ")
    m = re.sub(r"[#*_]", "", m)
    m = re.sub(r"\s*([?!])\s*[.!]+", r"\1", m)   # "?." "!." → tek işaret
    m = re.sub(r"\.{2,}", ".", m).replace(":.", ".").replace(": :", ":")
    m = _rakamlari_yaz(m)
    return re.sub(r"\s+", " ", m).strip()


def _sahne_yazilari(sh: dict) -> list[str]:
    y = [sh.get(a) for a in ("etiket", "rakam", "baslik", "alt", "ust_yazi") if sh.get(a)]
    y += list(sh.get("maddeler", []))
    y += [e["ust_yazi"] for e in sh.get("eylemler", []) if e.get("ust_yazi")]
    return [str(x) for x in y]


def _kural_satiri(sh: dict, marka: dict, ilk: bool, ilk_sayfa: bool = True) -> str:
    tip = sh.get("tip") or sh.get("tur")
    b, a = sh.get("baslik") or "", sh.get("alt") or ""
    if tip == "kapak":
        s = f"{b}! {a}" if a and len(a) < 60 else f"{b}!"
    elif tip == "liste":
        s = f"{b}: " + ", ".join(sh.get("maddeler", [])[:2]) + "."
    elif tip == "rakam":
        s = f"{sh.get('rakam', '')}! {a}" if a else f"{sh.get('rakam', '')}!"  # başlık ekranda; tekrar okunmaz
    elif tip == "cta":
        s = f"{b}. {marka['cta']}!"
    elif sh.get("tur") == "sayfa":
        y = sh.get("ust_yazi") or next((e["ust_yazi"] for e in sh.get("eylemler", []) if e.get("ust_yazi")), "")
        y = re.sub(r"^\s*\d+\s*[.)]\s*", "", y)  # "1. Tasarımınızı seçin" → "Tasarımınızı seçin"
        if ilk_sayfa:
            s = f"Şimdi gerçek ekranda bakalım: {y}" if y else "Şimdi gerçek ekranda bakalım."
        else:
            s = y or (b or "Bu kadar kolay")
    else:
        s = f"{b}. {a}" if a else b
    s = s.strip(" .") + ("!" if ilk else ".")
    return konusma_metni(s, marka)


def kural_anlatim(senaryo: dict, marka: dict) -> list[str]:
    out, sayfa_goruldu = [], False
    for i, sh in enumerate(senaryo["sahneler"]):
        out.append(_kural_satiri(sh, marka, i == 0, not sayfa_goruldu))
        sayfa_goruldu = sayfa_goruldu or sh.get("tur") == "sayfa"
    return out


def _rakamlar(metin: str) -> set[str]:
    return set(re.findall(r"\d+", metin.replace(".", "")))


# 2026-12-09 kullanıcı: "Site Mucidi hep aynı şablon". Ölçüm: son 8 video + 7 günlük planın neredeyse hepsi "Müşteriniz … mı?"
# sorusuyla açılıp "profildeki linkten ücretsiz / yedi gün" ile kapanıyordu. → Açılış ve kapanış TİPİ her videoda döner,
# geçmişle aynı başlayan açılış/kapanış denetimde reddedilir.
ACILIS_TIPLERI = {
    "sonuc_once": "SONUÇ ÖNCE: ekrandaki bitmiş işi/sonucu ilk cümlede söyle, nasıl olduğunu sonra anlat.",
    "sahne": "SOMUT SAHNE: hedef kitleden birinin gününden tek bir an (saat, yer, küçük bir sorun); soru değil, düz cümle.",
    "tersine": "TERS KÖŞE: yaygın bir inancın tersini söyleyen kısa, iddialı ama doğru bir tespit; soru değil.",
    "esnaf_cumlesi": "GERÇEK CÜMLE: hedef kitlenin ya da müşterisinin sık kurduğu gerçekçi bir cümleyle, tırnak içinde başla.",
    # 2026-12-24 kullanıcı kararı: "meydan okuma" tipi kaldırıldı ("Sonuna kadar bakın, yorum butonunu yakalayabilecek misiniz?"
    # anlaşılmadı, vaat edilen düğme videoda yoktu). Yerine izleyicinin derdini söyleyen tip.
    "dert": "DERT: izleyicinin yaşadığı somut sorunu tek net cümleyle söyle ('Müşteriden Google yorumu istemek zor mu?'); "
            "video o derdin çözümünü göstersin.",
    "gozlem": "GÖZLEM: herkesin bildiği ama kimsenin söylemediği bir durum; rakam ve istatistik uydurma, soru değil.",
    "soru": "SORU: tek, somut ve beklenmedik bir soru ('Müşteriniz/Müşterileriniz…' ile BAŞLAMA).",
}
KAPANIS_TIPLERI = {
    "kaydet": "KAYDET: videoyu kaydetmeye değer kılan kısa bir neden + harekete çağrı.",
    "gonder": "GÖNDER: bu videonun işine yarayacağı birine göndermeyi öner + harekete çağrı.",
    "geri_donus": "GERİ DÖNÜŞ: ilk cümleye geri dönen kısa bir cevap/kapanış + harekete çağrı.",
    "yorum": "YORUM: izleyiciden tek kelimelik yorum iste (ör. sektörünü yazsın) + harekete çağrı.",
    "sade": "SADE: tek, kısa, net harekete çağrı; süslemesiz.",
}
_MUSTERI = re.compile(r"^\W*müşteri", re.I)


def _kelimeler(s, n: int) -> str:
    return " ".join(re.findall(r"\w+", str(s or "").lower())[:n])


def son_anlatimlar(kod: str | None, haric: str | None = None) -> list[list[str]]:
    """Geçmişteki son 8 reels anlatımı + plandaki diğer günlerin anlatımları (en yeni sonda)."""
    if not kod:
        return []
    import json as _json
    from .ortak import DURUM, gecmis
    out = [k["anlatim"] for k in gecmis(kod)[-12:] if isinstance(k.get("anlatim"), list) and k["anlatim"]][-8:]
    try:
        plan = _json.loads((DURUM / kod / "plan.json").read_text(encoding="utf-8"))
        out += [v["anlatim"] for g, v in sorted(plan.items()) if isinstance(v, dict) and isinstance(v.get("anlatim"), list)
                and v["anlatim"] and v.get("id") != haric]
    except (OSError, ValueError, AttributeError):
        pass
    return out


def cesit_sorunu(satirlar, son: list[list[str]], marka: dict | None = None) -> list[str]:
    """Açılış/kapanış geçmişle aynı kalıpta mı? (boş liste = temiz)"""
    if not satirlar:
        return []
    hatalar, ilk, sonsatir = [], str(satirlar[0] or ""), str(satirlar[-1] or "")
    ilkler, sonlar = [str(a[0]) for a in son if a], [str(a[-1]) for a in son if a]
    if _kelimeler(ilk, 2) and _kelimeler(ilk, 2) in {_kelimeler(x, 2) for x in ilkler[-8:]}:
        hatalar.append(f"0: açılış son videolardan biriyle aynı başlıyor ('{_kelimeler(ilk, 2)}'); başka bir açılış tipi kullan")
    if _MUSTERI.search(ilk) and sum(bool(_MUSTERI.search(x)) for x in ilkler[-6:]) >= 2:
        hatalar.append("0: açılış yine 'Müşteri…' ile başlıyor (son videoların çoğu böyleydi)")
    if ilk.strip().endswith("?") and sum(x.strip().endswith("?") for x in ilkler[-4:]) >= 2:
        hatalar.append("0: açılış yine soru; son videoların çoğu soruyla açıldı, düz cümleyle başla")
    for y in (marka or {}).get("yasak_acilislar", []):
        if re.search(y, ilk, re.I):
            hatalar.append(f"0: tekrar eden açılış kalıbı ({y})"); break
    if _kelimeler(sonsatir, 3) and _kelimeler(sonsatir, 3) in {_kelimeler(x, 3) for x in sonlar[-4:]}:
        hatalar.append("son: kapanış son videolardan biriyle aynı başlıyor; farklı bir kapanış kur")
    if re.search(r"yedi gün", sonsatir, re.I) and sum(bool(re.search(r"yedi gün", x, re.I)) for x in sonlar[-3:]) >= 2:
        hatalar.append("son: 'yedi gün' son kapanışların çoğunda vardı; bu kez kullanma")
    return hatalar


def kanca_sorunu(satirlar, senaryo: dict) -> list[str]:
    """2026-12-24 açılış standardı: ilk sesli cümle ekrandaki ilk kancayla aynı mesaj mı? Yumuşak denetim: yalnız ikinci
    denemeye geri bildirim olur, metni reddetmez (taslağa düşürmez); videoda film.acilis_kancasi ekranı sesle eşler."""
    if not satirlar or not senaryo.get("sahneler"):
        return []
    from .film import KANCA_ESIK, kanca_uyumu, oyun_kancasi
    ilk = senaryo["sahneler"][0]
    ekran = ilk.get("baslik") or ilk.get("ust_yazi") or ""
    h = []
    if oyun_kancasi(str(satirlar[0] or "")):
        h.append("0: ilk satır oyun/bekletme kancası ('sonuna kadar bakın', '... yakalayabilecek misiniz', 'o ayrıntıyı bulun'); "
                 "izleyicinin derdini ya da merakını söyleyen net bir cümle kur")
    if ekran and kanca_uyumu(str(satirlar[0] or ""), ekran) < KANCA_ESIK:
        h.append(f"0: ilk satır 1. sahnenin ekran kancasıyla ('{ekran}') aynı mesajı taşımıyor; aynı anahtar kelimelerle, en çok 8 kelimeyle söyle")
    return h


def anlatim_denetle(satirlar, senaryo: dict, marka: dict) -> list[str]:
    from .beyin import GENEL_YASAK
    hatalar = []
    if not isinstance(satirlar, list) or len(satirlar) != len(senaryo["sahneler"]):
        return ["satır sayısı sahne sayısıyla aynı değil"]
    izinli = _rakamlar(" ".join(map(str, senaryo.get("olgular", [])))
                       + " " + " ".join(y for sh in senaryo["sahneler"] for y in _sahne_yazilari(sh)))
    yasak = [y.lower() for y in marka.get("yasak_ifadeler", []) + GENEL_YASAK]
    from .beyin import selamla_basliyor
    if satirlar and selamla_basliyor(str(satirlar[0] or "")):
        hatalar.append("0: selam/giriş kalıbıyla açılıyor (ilk satır doğrudan kanca olmalı)")
    for i, s in enumerate(satirlar):
        s = str(s or "")
        if not s.strip():
            hatalar.append(f"{i}: boş")
        if len(s.split()) > 32:
            hatalar.append(f"{i}: çok uzun")
        if re.search(r"https?://|www\.|#|[\U0001F300-\U0001FAFF]", s):
            hatalar.append(f"{i}: adres/etiket/emoji")
        uydurma = _rakamlar(s) - izinli
        if uydurma:
            hatalar.append(f"{i}: kaynaksız rakam {sorted(uydurma)}")
        if any(y in s.lower() for y in yasak):
            hatalar.append(f"{i}: yasak ifade")
    return hatalar


def anlatim_yaz(senaryo: dict, marka: dict, kod: str | None = None, haric: str | None = None) -> tuple[list[str], str]:
    """Sahne başına bir konuşma satırı. Gemini denetimden geçemezse kural metni."""
    if senaryo.get("sabit_anlatim"):   # taraf videosu: anlatım bankada ekranla birlikte yazıldı
        return list(senaryo["sabit_anlatim"]), senaryo["sabit"]
    import random as _r
    kod = kod or marka.get("kod")
    son = son_anlatimlar(kod, haric)
    acilis = _r.choice(list(ACILIS_TIPLERI) if not son else [k for k in ACILIS_TIPLERI if k != "soru"] + ["soru"] * (len(son) % 4 == 0))
    kapanis = _r.choice(list(KAPANIS_TIPLERI))
    sahneler = []
    for i, sh in enumerate(senaryo["sahneler"]):
        kelime = max(4, min(13, round(sh.get("sure", 3) * 2.3)))  # Reels 15-30 sn: kısa, vurucu
        sahneler.append(f"{i + 1}. sahne ({sh.get('tip') or sh.get('tur')}, en çok {kelime} kelime) ekranda: " + " | ".join(_sahne_yazilari(sh)))
    sistem = (f"{marka['ad']} için Instagram Reels anlatım metni yazıyorsun. {VARSAYILAN_TARZ}\n"
              f"Hedef kitle: {marka['hedef_kitle'].strip()}\n"
              "KURALLAR: Türkçe, 'siz' diye hitap. Her sahneye TEK satır. 1. satır ilk saniyede durduran çarpıcı bir kanca "
              "(soru ya da şaşırtan tespit). 1. SATIR = 1. SAHNENİN EKRAN KANCASI: ekrandaki ilk başlıkla AYNI mesajı, aynı anahtar "
              "kelimelerle, en çok 8 kelimeyle söyle (sessiz izleyen de sesli izleyen de aynı kancayı alır; 'sonuna kadar izleyin/bakın', "
              "'bugün size … anlatacağım' gibi bekletme yok, konu ilk 3 saniyede belli olur). Diğer satırlarda ekrandaki yazıyı "
              "kelimesi kelimesine okuma; canlı, akıcı, merak uyandıran anlatıcı dili kullan. İçerik izleyicinin bir tanıdığına "
              "göndereceği bir neden taşısın (işe yarar bilgi, fark ettiren hata, güncel gelişme, kendini bulacağı durum); uydurma yok. "
              "OYUN KANCASI YASAK: 'sonuna kadar bakın/izleyin', '... yakalayabilecek/bulabilecek/tahmin edebilecek misiniz?', "
              "'son cümleye dikkat', 'o ayrıntıyı/o gizli hatayı bulun' gibi izleyiciye görev veren ya da bekleten cümle kurma; "
              "kanca izleyicinin derdini, merakını ya da somut faydayı söyler ve videoda GÖSTERİLMEYEN bir şeyi vaat etmez. "
              "OLGULAR'da gerçek ve somut bir rakam/resmî kayıt bilgisi varsa (ör. belgeli tesis sayısı) kancada onu öne çıkar; "
              "rakamı birebir OLGULAR'daki gibi kullan, uydurma. Açılış tipi yalnız söyleyiş biçimidir, ekran kancasının mesajını değiştirmez. "
              "Son satır harekete çağrı (" + marka["cta"] + "). Rakam yalnız OLGULAR'da ya da ekranda varsa. Web adresi, emoji, etiket yok. "
              "OLGULAR'da ya da ekranda olmayan hiçbir özellik, hizmet, süre, kargo/teslimat, fiyat ya da vaat SÖYLEME. "
              "Toplam en çok 60 kelime; video 30 saniyeyi geçmesin. "
              f"Yasak: {', '.join(marka.get('yasak_ifadeler', []))}. Kelime sınırlarına uy.")
    if kod or marka.get("kod"):
        from . import strateji
        sistem += "\n" + strateji.baglam(kod or marka["kod"], marka)
    istem = ("OLGULAR:\n- " + "\n- ".join(map(str, senaryo.get("olgular", []))) + "\n\nSAHNELER:\n" + "\n".join(sahneler)
             + f"\n\nBU VİDEONUN AÇILIŞ TİPİ: {ACILIS_TIPLERI[acilis]}\nBU VİDEONUN KAPANIŞ TİPİ: {KAPANIS_TIPLERI[kapanis]}"
             + ("\nSON VİDEOLARIN AÇILIŞLARI (bunları ve kalıplarını TEKRARLAMA): " + " / ".join(str(a[0])[:90] for a in son[-8:]) if son else "")
             + ("\nSON VİDEOLARIN KAPANIŞLARI (aynı cümleyi kurma): " + " / ".join(str(a[-1])[:80] for a in son[-5:]) if son else "")
             + f'\n\nÖnce en az 5 farklı tipte açılış kancası düşün, en güçlüsünü 1. satırda kullan; selamla/girişle başlama.'
             f'\nYalnız JSON döndür: {{"satirlar": [{len(sahneler)} satır], "kanca_adaylari": ["isteğe bağlı: 5 aday"]}}')
    ek = ""
    for deneme in range(2):   # 2026-12-09: çeşitlilik sorunu geri bildirilerek bir kez daha
        try:
            veri = llm.json_sor(sistem, istem + ek)
        except Exception as e:
            log(f"anlatım yazılamadı: {e}"); break
        if not veri:
            break
        satirlar = [konusma_metni(s, marka) for s in veri.get("satirlar", [])]
        hatalar = anlatim_denetle(satirlar, senaryo, marka)
        cesit = (cesit_sorunu(satirlar, son, marka) + kanca_sorunu(satirlar, senaryo)) if not hatalar else []
        if not hatalar and (not cesit or deneme == 1):
            if cesit:
                log(f"anlatım çeşitlilik uyarısı (ikinci denemede de): {cesit}")
            return satirlar, veri.get("_saglayici", "llm")
        log(f"anlatım denetimden geçmedi: {hatalar or cesit}")
        if hatalar:
            break
        ek = "\n\nÖNCEKİ DENEMEN REDDEDİLDİ, düzelt:\n- " + "\n- ".join(cesit)
    log("anlatım: kural metni")
    return kural_anlatim(senaryo, marka), "kural"


# ---------------- seslendirme ----------------

def _ses_modelleri(anahtar: str | None = None) -> list[str]:
    global _tts_modeller
    if _tts_modeller is None:
        adlar = [m["name"].removeprefix("models/") for m in llm.model_listesi()
                 if "tts" in m["name"] and "generateContent" in m.get("supportedGenerationMethods", [])]
        def puan(a):
            s = re.search(r"gemini-(\d+(?:\.\d+)?)", a)
            return ("flash" in a, float(s.group(1)) if s else 0.0, not re.search(r"preview|exp", a))
        _tts_modeller = sorted(adlar, key=puan, reverse=True)[:3]
        log(f"gemini ses modelleri: {', '.join(_tts_modeller) or 'yok'}")
    return _tts_modeller


def _yeniden_ornekle(x: np.ndarray, kaynak: int) -> np.ndarray:
    if kaynak == SR or not len(x):
        return x.astype(np.float32)
    n = int(len(x) * SR / kaynak)
    return np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x).astype(np.float32)


def _gemini_ses(satirlar: list[str], marka: dict, ses_adi: str) -> np.ndarray | None:
    """Gemini TTS. HİÇBİR YÖNERGE VERİLMEZ: model Türkçe talimatı da İngilizce kısa yönergeyi de sesli okudu
    (2026-11-23, iki ayrı hata). Yalnız okunacak Türkçe metin gider; ton ünlem/noktalama ve ses seçimiyle gelir."""
    if not llm.gemini_anahtarlari():
        return None
    metin = "\n".join(satirlar)
    govde = {"contents": [{"parts": [{"text": metin}]}],
             "generationConfig": {"responseModalities": ["AUDIO"], "speechConfig": {
                 "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": ses_adi}}}}}
    for model in _ses_modelleri():
        if f"gemini-ses:{model}" in llm._kota_doldu:
            continue
        try:  # anahtar havuzu: TTS kotası metinden ayrı (model × anahtar); dolan anahtar bugün atlanır
            j = llm.gemini_cagir(model, govde, "gemini-ses", zaman=180, deneme=2)
        except llm.TavanDoldu:
            return None
        if j is None:
            continue
        try:
            veri = j["candidates"][0]["content"]["parts"][0]["inlineData"]
            pcm = np.frombuffer(base64.b64decode(veri["data"]), dtype="<i2").astype(np.float32) / 32768
            oran = int(re.search(r"rate=(\d+)", veri.get("mimeType", "")).group(1)) if "rate=" in veri.get("mimeType", "") else 24000
            log(f"ses: gemini {model} ({ses_adi})")
            return _yeniden_ornekle(pcm, oran)
        except Exception as e:
            log(f"gemini ses {model} hata: {str(e)[:160]}")
    return None


def _coz(yol: Path) -> np.ndarray:
    c = subprocess.run(["ffmpeg", "-v", "error", "-i", str(yol), "-f", "f32le", "-ac", "1", "-ar", str(SR), "-"],
                       capture_output=True, check=True)
    return np.frombuffer(c.stdout, dtype=np.float32).copy()


def _edge_ses(satirlar: list[str], marka: dict) -> list[np.ndarray] | None:
    try:
        import edge_tts
    except ImportError:
        return None
    ayar = marka.get("ses") or {}
    ses_adi = ayar.get("edge", EDGE_VARSAYILAN)
    parcalar = []
    try:
        with tempfile.TemporaryDirectory() as d:
            for i, s in enumerate(satirlar):
                yol = Path(d) / f"{i}.mp3"
                iletisim = edge_tts.Communicate(s, ses_adi, rate=ayar.get("edge_hiz", "+12%"), pitch="+2Hz")
                # Playwright (sync) aynı iş parçacığında olay döngüsü çalıştırıyor → ayrı iş parçacığında çalıştır
                with ThreadPoolExecutor(1) as h:
                    h.submit(lambda: asyncio.run(iletisim.save(str(yol)))).result(timeout=90)
                parcalar.append(_sessizlik_kirp(_coz(yol)))
        log(f"ses: edge-tts ({ses_adi})")
        return parcalar
    except Exception as e:
        log(f"edge-tts hata: {str(e)[:160]}")
        return None


def _enerji(x: np.ndarray, pencere: float = 0.02) -> np.ndarray:
    n = max(1, int(pencere * SR))
    k = len(x) // n
    return np.sqrt(np.mean(x[: k * n].reshape(k, n) ** 2, axis=1)) if k else np.zeros(0)


def _sessizlik_kirp(x: np.ndarray) -> np.ndarray:
    e = _enerji(x)
    if not len(e):
        return x
    aktif = np.where(e > max(e.max() * 0.04, 1e-4))[0]
    if not len(aktif):
        return x[:0]
    n = int(0.02 * SR)
    return x[max(0, aktif[0] * n - n): min(len(x), (aktif[-1] + 2) * n)]


def _merkez(x: np.ndarray) -> float:
    """Spektral ağırlık merkezi (Hz). Konuşma ~1-2,5 kHz; tıslama/parazit 4 kHz üstü."""
    if len(x) < 64:
        return 0.0
    F = np.abs(np.fft.rfft(x * np.hanning(len(x))))
    f = np.fft.rfftfreq(len(x), 1 / SR)
    return float((F * f).sum() / max(F.sum(), 1e-9))


PARAZIT_SURE, PARAZIT_HZ = 0.40, 3500.0


def parazit_temizle(x: np.ndarray) -> np.ndarray:
    """Gemini TTS'in sesin başına/sonuna eklediği kısa, tıslama gibi gürültüyü atar (videonun sonundaki cızırtının kaynağı,
    2026-11-23). Ölçüt: sessizlikle ayrılmış, ≤0,4 sn ve spektral merkezi 3,5 kHz üstü uç ses adacığı."""
    e = _enerji(x)
    if not len(e):
        return x
    pen = int(0.02 * SR)
    aktif = e > max(e.max() * 0.04, 1e-4)
    adalar, bas, bosluk = [], None, 0
    for i, a in enumerate(aktif):
        if a:
            if bas is None:
                bas = i
            bosluk = 0
        elif bas is not None:
            bosluk += 1
            if bosluk >= 3:  # ≥60 ms sessizlik adacığı kapatır
                adalar.append([bas, i - bosluk + 1])
                bas, bosluk = None, 0
    if bas is not None:
        adalar.append([bas, len(aktif) - bosluk])
    if len(adalar) < 2:
        return x
    def parazit(a):
        b, s_ = a[0] * pen, a[1] * pen
        return (s_ - b) / SR <= PARAZIT_SURE and _merkez(x[b:s_]) > PARAZIT_HZ
    while len(adalar) >= 2 and parazit(adalar[-1]):
        adalar.pop()
    while len(adalar) >= 2 and parazit(adalar[0]):
        adalar.pop(0)
    b, s_ = adalar[0][0] * pen, adalar[-1][1] * pen
    return x[max(0, b - pen): min(len(x), s_ + 2 * pen)]


def _whisper_bol(x: np.ndarray, satirlar: list[str]) -> list[np.ndarray] | None:
    """Sessizlikle bölünemeyen (satır arası duraksız) seslendirmeyi Whisper kelime zamanlarıyla satırlara böler."""
    try:
        x16 = np.interp(np.linspace(0, len(x) - 1, int(len(x) * 16000 / SR)), np.arange(len(x)), x).astype(np.float32)
        parca, _ = _model().transcribe(x16, language="tr", beam_size=1, word_timestamps=True,
                                       condition_on_previous_text=False, vad_filter=False)
        kel = [w for p in parca for w in (p.words or [])]
    except Exception as e:
        log(f"kelime zamanıyla bölme çalışmadı: {type(e).__name__}")
        return None
    say = [max(1, len(_sade(s).split())) for s in satirlar]
    if len(kel) < len(satirlar):
        return None
    sinirlar, onceki = [], 0
    for o in np.cumsum(say)[:-1] / sum(say):
        i = min(max(int(round(o * len(kel))), onceki + 1), len(kel) - 1)
        aday = [j for j in (i - 1, i, i + 1) if onceki < j <= len(kel) - 1]
        j = max(aday, key=lambda j: kel[j].start - kel[j - 1].end)  # en uzun duraksama
        sinirlar.append(int((kel[j - 1].end + kel[j].start) / 2 * SR))
        onceki = j
    if sorted(set(sinirlar)) != sinirlar:
        return None
    return [parazit_temizle(_sessizlik_kirp(k)) for k in np.split(x, sinirlar)]


def bol(x: np.ndarray, adet: int, satirlar: list[str]) -> list[np.ndarray]:
    """Tek parça seslendirmeyi satırlara böler: en uzun (adet-1) sessizlik sınır sayılır; yetmezse harf oranıyla."""
    x = _sessizlik_kirp(parazit_temizle(x))
    if adet <= 1:
        return [x]
    e = _enerji(x)
    pen = int(0.02 * SR)
    sessiz = e < max(e.max() * 0.04, 1e-4)
    araliklar, bas = [], None
    for i, s in enumerate(sessiz):
        if s and bas is None:
            bas = i
        elif not s and bas is not None:
            if i - bas >= 8:  # ≥160 ms
                araliklar.append((i - bas, bas, i))
            bas = None
    if len(araliklar) >= adet - 1:
        sinirlar = sorted((b + s) // 2 * pen for _, b, s in sorted(araliklar, reverse=True)[: adet - 1])
    else:  # yedek: harf sayısına göre
        oran = np.cumsum([len(s) for s in satirlar])[:-1] / sum(len(s) for s in satirlar)
        sinirlar = [int(o * len(x)) for o in oran]
    kesik = np.split(x, sinirlar)
    return [parazit_temizle(_sessizlik_kirp(k)) for k in kesik]


YEDEK_SESLER = ["Kore", "Charon", "Puck", "Zephyr", "Fenrir"]


def seslendir(satirlar: list[str], marka: dict) -> tuple[list[np.ndarray] | None, str]:
    """Satır başına ses parçası (44,1 kHz mono). Her parça yazıya dökülüp metinle karşılaştırılır (Türkçe mi, doğru mu);
    geçmezse başka Gemini sesiyle yeniden denenir. Hiçbiri geçmezse (None, 'yok') → içerik yayınlanmaz, ertelenir
    (kural: iyi anlatım sesi olmadan paylaşım yok; calistir.SesYok).
    Kötü/yanlış ses yayına çıkmaz (2026-11-23: talimat okuma, yabancı dille başlama, robotik yedek ses şikâyetleri)."""
    ayar = marka.get("ses") or {}
    sesler = list(dict.fromkeys([ayar.get("gemini", "Puck"), *YEDEK_SESLER]))[:3]
    for ses_adi in sesler:
        tek = _gemini_ses(satirlar, marka, ses_adi)
        if tek is None:
            break  # anahtar/kota yok
        if not _toplam_makul(tek, satirlar):
            log(f"gemini sesi ({ses_adi}) metne göre fazla uzun/kısa → reddedildi")
            continue
        parcalar = bol(tek, len(satirlar), satirlar)
        if not _makul(parcalar, satirlar):
            parcalar = _whisper_bol(_sessizlik_kirp(parazit_temizle(tek)), satirlar)
            if not parcalar or not _makul(parcalar, satirlar):
                log(f"gemini sesi ({ses_adi}) satırlara makul bölünemedi → reddedildi")
                continue
            log("satırlar kelime zamanlarıyla bölündü")
        sonuc = dogrula(parcalar, satirlar)
        if sonuc is True:
            return parcalar, "gemini"
        if sonuc is None and _toplam_makul(tek, satirlar):
            log("ses doğrulama modeli çalışmadı; yalnız süre denetimiyle kabul edildi")
            return parcalar, "gemini-denetimsiz"
        log(f"gemini sesi ({ses_adi}) dinleme denetiminden geçmedi → başka sesle yeniden")
    if not ayar.get("edge_izinli"):
        log("geçerli ses yok → içerik bu çalıştırmada yayınlanmayacak, ertelenir (kötü ses ya da anlatımsız video yayınlanmaz)")
        if any(k.startswith("gemini-ses") for k in llm._kota_doldu):  # panel "Yapay zekâ" rozeti: seslendirme kotası yüzünden ertelendi
            try:
                import pathlib
                from .kota_kaydi import kaydet
                kaydet(pathlib.Path(__file__).resolve().parent.parent / "durum", "gemini_ses")
            except Exception:  # noqa: BLE001
                pass
        return None, "yok"
    log("edge-tts deneniyor")
    parcalar = _edge_ses(satirlar, marka)
    if parcalar and _makul(parcalar, satirlar) and dogrula(parcalar, satirlar) is not False:
        return parcalar, "edge"
    return None, "yok"


# ---------------- dinleme denetimi (Whisper, yerel, ücretsiz) ----------------

_whisper = None
BENZERLIK_ESIK = 0.62


def _sade(t: str) -> str:
    t = _rakamlari_yaz(str(t or "").replace("%", " yüzde "))
    t = t.lower().translate(str.maketrans("çğıöşüâîû", "cgiosuaiu"))
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", t)).strip()


def benzerlik(a: str, b: str) -> float:
    import difflib
    return difflib.SequenceMatcher(None, _sade(a), _sade(b)).ratio()


def _model():
    global _whisper
    if _whisper is None:
        from faster_whisper import WhisperModel
        _whisper = WhisperModel(os.environ.get("WHISPER_MODEL", "small"), device="cpu", compute_type="int8")
    return _whisper


def dinle(p: np.ndarray) -> tuple[str, str, float]:
    """Ses parçasını yazıya döker: (metin, dil, dil olasılığı)."""
    x = np.interp(np.linspace(0, len(p) - 1, int(len(p) * 16000 / SR)), np.arange(len(p)), p).astype(np.float32)
    parcalar, bilgi = _model().transcribe(x, beam_size=1, vad_filter=False, condition_on_previous_text=False)
    return " ".join(s.text for s in parcalar).strip(), bilgi.language, float(bilgi.language_probability)


def dogrula(parcalar: list[np.ndarray], satirlar: list[str]) -> bool | None:
    """True: hepsi Türkçe ve metinle uyumlu. False: en az biri değil. None: denetim modeli çalışmadı.
    İçerik loglanmaz; yalnız oranlar."""
    try:
        sonuc = []
        for p, s in zip(parcalar, satirlar):
            metin, dil, olas = dinle(p)
            b = benzerlik(metin, s)
            sonuc.append((dil, round(olas, 2), round(b, 2)))
            if dil != "tr" or b < BENZERLIK_ESIK:
                log(f"dinleme denetimi: satır {len(sonuc)} dil={dil} ({olas:.2f}) benzerlik={b:.2f} → RED")
                return False
        log(f"dinleme denetimi geçti: {sonuc}")
        return True
    except Exception as e:
        log(f"dinleme denetimi çalışmadı: {type(e).__name__}: {str(e)[:120]}")
        return None


HIZ = (9.0, 24.0)  # Türkçe seslendirmede saniyedeki harf (boşluk dahil) makul aralığı


def _konusma_suresi(x: np.ndarray) -> float:
    """Sessizlikler hariç konuşma süresi (sn)."""
    e = _enerji(x)
    if not len(e):
        return 0.0
    return float(np.sum(e > max(e.max() * 0.04, 1e-4)) * 0.02)


def _toplam_makul(x: np.ndarray, satirlar: list[str]) -> bool:
    """Tüm ses, metnin uzunluğuna uygun mu? Talimat ya da fazladan cümle okunduysa konuşma süresi şişer → False."""
    sn = _konusma_suresi(x)
    harf = sum(len(s) for s in satirlar)
    return sn > 0.5 and HIZ[0] <= harf / sn <= HIZ[1] * 1.15


def _makul(parcalar: list[np.ndarray], satirlar: list[str]) -> bool:
    """Her satır duyulabilir ve hızı insan konuşması aralığında mı (yarım kalan/boş/fazladan okuma elenir)."""
    if len(parcalar) != len(satirlar):
        return False
    for p, s in zip(parcalar, satirlar):
        sn = _konusma_suresi(p)
        if sn < 0.4 or not (HIZ[0] * 0.8 <= len(s) / max(sn, 0.1) <= HIZ[1] * 1.3):
            return False
    return True


# ---------------- miks ----------------

def muzik_dosyasi(kod: str, tohum: str) -> Path | None:
    import random
    for klasor in (KOK / "muzik" / kod, KOK / "muzik"):
        parcalar = sorted(klasor.glob("*.mp3")) if klasor.exists() else []
        if parcalar:
            return random.Random(tohum).choice(parcalar)
    return None


def fon(sure: float, marka: dict, tohum: str) -> np.ndarray:
    dosya = muzik_dosyasi(marka.get("kod", ""), tohum)
    if dosya:
        m = _coz(dosya)
        m = np.tile(m, int(np.ceil(sure * SR / max(len(m), 1))))[: int(sure * SR)]
        return np.stack([m, m], axis=1) * 0.8
    return muzik.uret(sure, marka, tohum)


SONUS = 1.8  # video sonunda müziğin sönme süresi (sn)


def miks(sure: float, konusmalar: list[tuple[float, np.ndarray]], marka: dict, tohum: str, cikti: Path) -> Path:
    """konusmalar: (başlangıç sn, mono ses). Konuşma varken müzik kısılır (ducking). 44,1 kHz stereo wav yazar.
    Cızırtı önlemi (2026-11-23): dosya videodan 0.5 sn uzun, son 0.8 sn yumuşak söner, tepe -1 dBFS altında (kırpılma yok)."""
    n_video = int(sure * SR)
    n = n_video + int(0.5 * SR)
    ses = np.zeros(n, dtype=np.float32)
    for an, p in konusmalar:
        i = int(an * SR)
        if i < n:
            p = np.array(p[: n - i], dtype=np.float32)
            tepe = np.max(np.abs(p)) or 1.0
            p = p / tepe * 0.9
            gi, ci = min(len(p), int(0.015 * SR)), min(len(p), int(0.06 * SR))  # tık/cızırtı olmasın: kenarlar yumuşak
            if gi:
                p[:gi] *= np.linspace(0, 1, gi)
            if ci:
                p[-ci:] *= np.linspace(1, 0, ci) ** 2
            ses[i:i + len(p)] += p
    m = fon(sure, marka, tohum)[:n]
    if len(m) < n:
        m = np.pad(m, ((0, n - len(m)), (0, 0)))
    if konusmalar:
        aktif = (np.abs(ses) > 0.02).astype(np.float32)
        w = int(0.25 * SR)
        aktif = np.convolve(aktif, np.ones(w) / w, mode="same").clip(0, 1)
        kazanc = 0.50 - 0.24 * np.minimum(aktif * 3, 1)  # konuşurken 0.26 (arkada net duyulur), arada 0.50
    else:
        kazanc = np.full(n, 0.70, dtype=np.float32)
    sonuc = m * kazanc[:, None] + ses[:, None]
    son_bas = max(0, n_video - int(SONUS * SR))
    zarf = np.ones(n, dtype=np.float32)
    zarf[son_bas:n_video] = (0.5 + 0.5 * np.cos(np.linspace(0, np.pi, n_video - son_bas))) ** 1.5  # yumuşak, kulakta kesilmez
    zarf[n_video:] = 0
    sonuc = sonuc * zarf[:, None]
    tepe = float(np.max(np.abs(sonuc))) or 1.0
    sonuc = (sonuc / tepe * 0.79 * 32767).astype("<i2")  # tepe ≈ -2 dBFS: AAC kodlamada taşma/kırpılma payı
    with wave.open(str(cikti), "wb") as w_:
        w_.setnchannels(2)
        w_.setsampwidth(2)
        w_.setframerate(SR)
        w_.writeframes(sonuc.tobytes())
    return cikti
