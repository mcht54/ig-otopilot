"""Üretim anında günlük tazeleme (2026-11-30, kullanıcı onayı: "o günün verilerine göre yaratıcı ve özgün içerik").

Sorun (ölçüldü): plan 7 gün önceden kuruluyor; metin o gece kota doluysa kalıptan (kural) yazılıp sesiyle birlikte
kilitleniyordu → son 36 videonun 32'si kalıp metin. Ayrıca Gemini yanıtı denetimden geçemeyince Groq hiç denenmeden kalıba düşülüyordu.

Akış (yayın altyapısına DOKUNMAZ; yalnız metni yeniden yazar):
 1) günlük gerçek veri: Google Trends TR günlük RSS + markanın anahtar kelimeleri için Google otomatik tamamlama
    (anahtarsız, ücretsiz). Alınamazsa bu açıkça kaydedilir; trend UYDURULMAZ.
 2) planın doğrulanmış OLGULAR'ı + marka kimliği (strateji.baglam) + günlük veri → aynı format/sahne yapısında yeni ekran yazıları,
    anlatım ve açıklama.
 3) kalite: beyin.metin_denetle + ses.anlatim_denetle + sahne başına kelime sınırı + SON 20 AÇILIŞLA TEKRAR kontrolü.
 4) sağlayıcı zinciri: Gemini (tüm anahtar/model havuzu) → Groq; her biri denetimden geçemezse hatalar geri bildirilerek bir kez daha.
    Hepsi düşerse None → çağıran planın mevcut metnini kullanır (kalıp yalnız son çare).
"""
from __future__ import annotations

import difflib
import json
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from . import beyin, llm
from .ortak import gecmis, log, simdi

UA = {"User-Agent": "Mozilla/5.0 (compatible; mcht-otopilot/1.0)"}
TEKRAR_ESIK = 0.62


def _getir(url: str, zaman: int = 15) -> bytes:
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=zaman).read()


def gunluk_veri(kod: str, m: dict) -> dict:
    """{'tarih', 'durum': basarili|kismen|yapilamadi, 'gundem': [...], 'aramalar': {kelime: [öneriler]}, 'hatalar': [...]}"""
    v = {"tarih": simdi().date().isoformat(), "gundem": [], "aramalar": {}, "hatalar": []}
    try:
        kok = ET.fromstring(_getir("https://trends.google.com/trending/rss?geo=TR"))
        v["gundem"] = [i.findtext("title") for i in kok.iter("item") if i.findtext("title")][:20]
    except Exception as e:  # noqa: BLE001
        v["hatalar"].append(f"google trends: {type(e).__name__}")
    for kelime in (m.get("anahtar_kelimeler") or [])[:5]:
        try:
            j = json.loads(_getir("https://suggestqueries.google.com/complete/search?client=firefox&hl=tr&gl=tr&q="
                                  + urllib.parse.quote(kelime)).decode("utf-8", "replace"))
            oneriler = [o for o in (j[1] if len(j) > 1 else []) if o and o.lower() != kelime.lower()][:8]
            if oneriler:
                v["aramalar"][kelime] = oneriler
        except Exception as e:  # noqa: BLE001
            v["hatalar"].append(f"otomatik tamamlama ({kelime}): {type(e).__name__}")
    v["durum"] = ("basarili" if v["gundem"] and v["aramalar"] else "kismen" if (v["gundem"] or v["aramalar"]) else "yapilamadi")
    log(f"{kod} günlük veri: {v['durum']} — gündem {len(v['gundem'])} başlık, arama önerisi {sum(map(len, v['aramalar'].values()))}"
        + (f"; hatalar: {v['hatalar']}" if v["hatalar"] else ""))
    return v


def _norm(s: str) -> str:
    return re.sub(r"[^\wçğıöşü ]+", " ", (s or "").lower()).split("\n")[0].strip()


def son_acilislar(kod: str, n: int = 20) -> list[str]:
    out = []
    for k in [k for k in gecmis(kod) if k.get("tur") == "reels"][-n:]:
        for a in ((k.get("anlatim") or [None])[0], k.get("baslik")):
            if a:
                out.append(str(a))
    return out


def tekrar_mi(acilis: str, onceki: list[str]) -> str | None:
    a = _norm(acilis)
    if not a:
        return None
    for o in onceki:
        b = _norm(o)
        if not b:
            continue
        if difflib.SequenceMatcher(None, a, b).ratio() >= TEKRAR_ESIK or a.split()[:4] == b.split()[:4]:
            return o
    return None


def _kelime_siniri(sh: dict) -> int:
    return max(4, min(13, round(sh.get("sure", 3) * 2.3)))


def tazele(kod: str, m: dict, hazir: dict) -> dict | None:
    from . import ses, strateji
    senaryo = hazir["senaryo"]
    veri = gunluk_veri(kod, m)
    onceki = son_acilislar(kod)
    d = beyin.slotlar(senaryo)
    sahneler = [{"no": i + 1, "tip": sh.get("tip") or sh.get("tur"), "en_cok_kelime": _kelime_siniri(sh),
                 "ekranda": ses._sahne_yazilari(sh)} for i, sh in enumerate(senaryo["sahneler"])]
    istem_tabani = {
        "gorev": ("Bugünün Reels içeriğini BUGÜNÜN koşullarına göre baştan, özgün biçimde yaz. Aynı format ve sahne yapısını koru "
                  "(slot anahtarları AYNEN), ama ekran yazılarını, anlatımı ve açıklamayı yeniden kur. Tek gerçek kaynak OLGULAR'dır."),
        "bugun": veri["tarih"], "format": senaryo.get("format") or hazir.get("format"), "konu": senaryo.get("konu"),
        "anahtar_kelime": senaryo.get("anahtar_kelime"), "OLGULAR": senaryo.get("olgular", []),
        "slotlar": {k: {"metin": v, "en_fazla": beyin.slot_sinir(k)} for k, v in d.items()},
        "sahneler_anlatim_icin": sahneler,
        "gunluk_veri": {"durum": veri["durum"], "turkiye_gundemi_bugun": veri["gundem"], "insanlarin_aradiklari": veri["aramalar"],
                        "kural": ("Bu veriler bugün gerçekten ölçüldü. YALNIZ markanın alanıyla doğrudan ilgiliyse kullan (ör. insanların aradığı "
                                  "bir soruya cevap vermek). İlgisizse KULLANMA ve veri_kullanimi='yok' yaz. Veride olmayan trend, olay, "
                                  "rakam UYDURMA." if veri["durum"] != "yapilamadi" else
                                  "Bugün güncel veri ALINAMADI: trend/gündem iddiası YAZMA, yalnız OLGULAR ve marka bilgisiyle yaz.")},
        "kanca_kurali": ("En az 5 FARKLI tipte açılış kancası düşün (merak boşluğu, beklenmedik gerçek, doğrudan soru, sonucu başta "
                         "gösterme, hata/uyarı, somut sahne); içeriğin gerçekten karşıladığı en güçlüsünü s0 slotunda ve anlatımın 1. "
                         "satırında kullan. Selam/giriş yok. son_acilislar_tekrar_etme listesine BENZEYEN açılış kullanma."),
        "son_acilislar_tekrar_etme": onceki,
        "anlatim_kurali": (f"anlatim: TAM {len(sahneler)} satır, her sahneye bir; satır kelime sayısı o sahnenin en_cok_kelime sınırını "
                           f"geçmesin; ekrandakini kelimesi kelimesine okuma; 'siz' hitabı; son satır harekete çağrı ({m['cta']}). "
                           "Web adresi, emoji, etiket yok. Rakam yalnız OLGULAR'da ya da ekranda varsa."),
        "cikti_bicimi": {"slotlar": {"<aynı anahtar>": "<yeni metin>"}, "anlatim": ["<satır>"], "aciklama": "<caption>",
                         "kanca_adaylari": ["<5 farklı tipte aday>"], "secilen_kanca_neden": "<1 cümle>",
                         "veri_kullanimi": "<hangi günlük veriyi nasıl kullandın ya da 'yok'>"},
    }
    sistem = beyin._sistem(m) + "\n" + strateji.baglam(kod, m)
    denemeler = []
    for ad, f in (("gemini", llm._gemini), ("groq", llm._groq)):
        geri = ""
        for tur in range(2):
            istem = json.dumps(istem_tabani, ensure_ascii=False) + (f"\n\nÖNCEKİ YANIT REDDEDİLDİ, şunları düzelt: {geri}" if geri else "")
            try:
                ham = f(sistem, istem)
            except Exception as e:  # noqa: BLE001
                ham, geri = None, ""
                denemeler.append({"saglayici": ad, "tur": tur + 1, "sonuc": f"istisna {type(e).__name__}"})
            if not ham:
                denemeler.append({"saglayici": ad, "tur": tur + 1, "sonuc": "yanıt yok"})
                break   # bu sağlayıcı yanıt vermiyor → sıradaki sağlayıcı
            try:
                y = llm._json_ayikla(ham)
            except Exception:  # noqa: BLE001
                y = None
            if not isinstance(y, dict) or not isinstance(y.get("slotlar"), dict) or not isinstance(y.get("anlatim"), list):
                geri = "Yanıt istenen JSON biçiminde değildi (slotlar nesne, anlatim liste olmalı)."
                denemeler.append({"saglayici": ad, "tur": tur + 1, "sonuc": "biçim hatası"})
                continue
            yeni = {k: str(y["slotlar"].get(k, v)).strip() for k, v in d.items()}
            aday = beyin.slot_yaz(senaryo, yeni)
            aciklama = str(y.get("aciklama", "")).strip()
            anlatim = [ses.konusma_metni(str(s), m) for s in y["anlatim"]]
            hatalar = beyin.metin_denetle(aday, aciklama, m, referans=senaryo) + ses.anlatim_denetle(anlatim, aday, m)
            for i, (s, sh) in enumerate(zip(anlatim, sahneler)):
                if len(s.split()) > sh["en_cok_kelime"] + 3:
                    hatalar.append(f"anlatım {i}: {len(s.split())} kelime (sınır {sh['en_cok_kelime']})")
            for acilis in (anlatim[0] if anlatim else "", yeni.get("s0.baslik") or next(iter(yeni.values()), "")):
                t = tekrar_mi(acilis, onceki)
                if t:
                    hatalar.append(f"açılış son 20 içerikteki şuna çok benziyor: «{t[:60]}»")
                    break
            if hatalar:
                geri = "; ".join(hatalar[:8])
                denemeler.append({"saglayici": ad, "tur": tur + 1, "sonuc": "denetim", "hatalar": hatalar[:8]})
                log(f"{kod} tazeleme {ad} {tur + 1}. tur denetimden geçmedi: {geri[:200]}")
                continue
            rapor = {"durum": "tazelendi", "saglayici": ad, "zaman": simdi().isoformat(timespec="seconds"), "gunluk_veri": veri["durum"],
                     "veri_hatalari": veri["hatalar"], "veri_kullanimi": str(y.get("veri_kullanimi", ""))[:300],
                     "kanca_adaylari": [str(x)[:120] for x in (y.get("kanca_adaylari") or [])][:6],
                     "secilen_kanca_neden": str(y.get("secilen_kanca_neden", ""))[:200], "denemeler": denemeler,
                     "plan_metin_kaynagi": senaryo.get("metin_kaynagi")}
            aday["tazeleme"] = rapor
            aday["anlatim_kaynagi"] = ad
            aday["metin_kaynagi"] = ad
            log(f"{kod} tazelendi ({ad}): «{anlatim[0]}» · veri: {rapor['veri_kullanimi'][:100]}")
            return {"senaryo": aday, "aciklama": aciklama, "anlatim": anlatim, "kaynak": ad, "rapor": rapor}
    log(f"{kod} tazeleme yapılamadı (hiçbir sağlayıcı denetimden geçmedi): {json.dumps(denemeler, ensure_ascii=False)[:400]}; "
        f"planın mevcut metni ({senaryo.get('metin_kaynagi')}) kullanılacak")
    return None


if __name__ == "__main__":   # yerel/CI kuru deneme: python -m otopilot.tazele <kod>  (üretim yapmaz, yayınlamaz)
    import sys
    from . import plan
    kod = sys.argv[1]
    m = beyin.guncel_marka(kod)
    oge = plan.oku(kod).get(simdi().date().isoformat()) or next(iter(plan.oku(kod).values()))
    sonuc = tazele(kod, m, oge)
    print(json.dumps({"plan_metni": {"kaynak": oge["senaryo"].get("metin_kaynagi"), "anlatim": oge.get("anlatim"), "aciklama": oge.get("aciklama")},
                      "tazelenen": sonuc and {"kaynak": sonuc["kaynak"], "anlatim": sonuc["anlatim"], "aciklama": sonuc["aciklama"],
                                              "ekran": beyin.slotlar(sonuc["senaryo"]), "rapor": sonuc["rapor"]}},
                     ensure_ascii=False, indent=1))
