"""Üretim anında günlük tazeleme (2026-11-30/12-01, kullanıcı onayı: "o günün verilerine göre yaratıcı ve özgün içerik").

Sorun (ölçüldü): plan 7 gün önceden kuruluyor; metin o gece kota doluysa kalıptan (kural) yazılıp sesiyle birlikte
kilitleniyordu → son 36 videonun 32'si kalıp metin. Gemini yanıtı denetimden geçemeyince Groq hiç denenmiyordu.

Akış (yayın altyapısına DOKUNMAZ; yalnız metni yeniden yazar):
 1) günlük gerçek veri: Google Trends TR günlük RSS + markanın anahtar kelimeleri için Google otomatik tamamlama (anahtarsız).
    Alınamazsa açıkça kaydedilir; trend UYDURULMAZ.
 2) planın doğrulanmış OLGULAR'ı + marka kimliği/üslubu + günlük veri → aynı sahne yapısında yeni ekran yazıları, anlatım, açıklama.
    İlk anlatım cümlesi = ilk ekran yazısı (birebir). Uygun bir gerçek arama sorusu açılışta ya da ana cevapta kullanılır.
 3) denetim: beyin.metin_denetle + ses.anlatim_denetle + kelime sınırı + akıcılık (noktalamasız uzun cümle, kopuk parçalar,
    kelime tekrarı, klişe açılış, doğrudan hitap) + son 20 açılışla tekrar.
 4) sağlayıcılar: Gemini (kısa süre bütçesi, varsayılan 40 sn) → Groq; her biri denetimden geçemezse geri bildirimle bir tur daha.
 5) HAKEM: eski plan metni ile yeni metin aynı 7 ölçütle 100 üzerinden puanlanır; yeni metin YALNIZ daha yüksekse seçilir
    (eşitlikte eski). Hakem yanıt vermezse aynı ölçütlerin kural tabanlı sürümü kullanılır. Gerekçeler kaydedilir.
Testler için (yalnız tazele dalında): kök dizinde tazele-test.json → {"<kod>": {"saglayici": "groq", "veri": "kapali",
"gizli_onceki": ["..."]}} (dosya yoksa hiçbir etkisi yok).
"""
from __future__ import annotations

import difflib
import json
import os
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

from . import beyin, llm
from .ortak import gecmis, log, simdi

UA = {"User-Agent": "Mozilla/5.0 (compatible; mcht-otopilot/1.0)"}
TEKRAR_ESIK = 0.62
GEMINI_BUTCE_SN = float(os.environ.get("TAZELE_GEMINI_SN", "75"))   # 2026-12-01 2. tur: 40 sn akşam saatlerinde yetmiyordu
KLISE = ("yeni sezon", "hemen keşfedin", "bugün sizlere", "merhaba", "mutlaka göz atın", "kaçırmayın", "inanılmaz", "harika bir",
         "herkesin merak ettiği", "bu videoda", "şimdi gerçek ekranda", "sizin için hazırladık")
USLUP = {  # kullanıcı (2026-12-01): her marka kendi üslubu
    "davetiyeler": "zarif, duygusal, sıcak; düğün/nişan heyecanını hissettiren, şiirsel ama abartısız cümleler",
    "sgb": "güven veren, sakin, net; tesis sahibine saygılı, kanıta dayalı, abartısız",
    "sitemucidi": "eğlenceli, merak uyandırıcı, esprili; esnafın diliyle konuşan, teknik terimsiz",
    "markakarnem": "somut, karşılaştırmalı, meraklandırıcı; esnafa yakın, rakamı olgudan alan, öğretmen değil dost gibi",
}
CIKTI_KAYIT = Path(__file__).resolve().parent.parent / "cikti" / "tazele-kayit"


def _test(kod: str) -> dict:
    p = Path(__file__).resolve().parent.parent / "tazele-test.json"
    try:
        return (json.loads(p.read_text()) or {}).get(kod, {}) if p.exists() else {}
    except Exception:  # noqa: BLE001
        return {}


def _getir(url: str, zaman: int = 15) -> bytes:
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=zaman).read()


def gunluk_veri(kod: str, m: dict) -> dict:
    """{'tarih', 'durum': basarili|kismen|yapilamadi, 'gundem': [...], 'aramalar': {kelime: [öneriler]}, 'hatalar': [...]}"""
    v = {"tarih": simdi().date().isoformat(), "gundem": [], "aramalar": {}, "hatalar": []}
    if _test(kod).get("veri") == "kapali":
        v.update(durum="yapilamadi", hatalar=["test: günlük veri bilerek kapatıldı (tazele-test.json)"])
        log(f"{kod} günlük veri: yapilamadi — {v['hatalar'][0]}")
        return v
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
        if b and (difflib.SequenceMatcher(None, a, b).ratio() >= TEKRAR_ESIK or a.split()[:4] == b.split()[:4]):
            return o
    return None


KONUSMA_HIZI = 2.4   # Türkçe anlatım, kelime/sn (Gemini sesi ölçümü ~2.3–2.6)


def _kelime_siniri(sh: dict, ilk: bool = False) -> int:
    """2026-12-01 2. tur: sahne süresi konuşmaya göre uzar (film.py, en çok 8 sn) → sınır planlanan süreden değil, sahnenin
    alabileceği konuşma süresinden: (süre − açılış/kapanış payı) × konuşma hızı. Kanca sahnesi kısa kalır (≤ 9 kelime)."""
    hedef = min(8.0, max(float(sh.get("sure", 3)), 4.5)) - 0.7
    sinir = max(5, min(16, round(hedef * KONUSMA_HIZI)))
    return min(sinir, 9) if ilk else sinir


OLAY_IDDIA = {"sorduk": "sor", "sorduğumuzda": "sor", "denedik": "dene", "test ettik": "test", "ölçtük": "ölç",
              "inceledik": "incele", "konuştuk": "konuş", "araştırdık": "araştır", "anket yaptık": "anket"}


def uydurma_olay(metinler: list[str], olgular: list[str]) -> list[str]:
    """2026-12-01 2. tur: gerçekleşmemiş olay ("ChatGPT'ye sorduk") reddedilir — OLGULAR'da dayanağı yoksa."""
    m = " ".join(str(x) for x in metinler).lower()
    o = " ".join(str(x) for x in olgular).lower()
    return [f"gerçekleşmemiş olay iddiası: «{k}» (OLGULAR'da dayanağı yok)" for k, kok in OLAY_IDDIA.items()
            if re.search(r"\b" + k + r"\b", m) and kok not in o]


_HITAP = re.compile(r"\b(siz|sizin|size|sizi)\b|(nız|niz|nuz|nüz|ınız|iniz|unuz|ünüz|sınız|siniz|sunuz|sünüz|yın|yin|yun|yün)\b", re.I)


def akicilik_denetle(anlatim: list[str], kod: str) -> list[str]:
    """Kullanıcı (2026-12-01): noktalamasız tek nefes cümle, kopuk parça, robotik tekrar, klişe açılış RED; açılış doğrudan hitap."""
    h = []
    ilk = (anlatim[0] if anlatim else "").strip()
    if any(k in ilk.lower() for k in KLISE):
        h.append(f"açılış klişe: «{ilk}»")
    if not (ilk.endswith("?") or _HITAP.search(ilk) or re.search(r"\d", ilk)):
        h.append("açılış izleyiciye doğrudan hitap etmiyor (siz/-niz, soru ya da somut rakam yok)")
    for i, s in enumerate(anlatim):
        w = s.split()
        ic = s.rstrip(".!?…").strip()
        if len(w) >= 10 and not re.search(r"[,;:—–]|\b(ve|ama|çünkü|ki|ya da|ise|diye)\b", ic):
            h.append(f"anlatım {i}: {len(w)} kelime noktalamasız/bağlaçsız tek nefes")
    kisa = [i for i, s in enumerate(anlatim[:-1]) if len(s.split()) < 5]
    if any(b - a == 1 for a, b in zip(kisa, kisa[1:])):
        h.append("art arda kopuk kısa parçalar (yüklemsiz/bağlantısız satırlar)")
    sayac: dict[str, int] = {}
    for kelime in re.findall(r"[a-zçğıöşü]{5,}", " ".join(anlatim).lower()):
        sayac[kelime] = sayac.get(kelime, 0) + 1
    tekrar = [k for k, n in sayac.items() if n >= 3 and k not in ("profildeki", "ücretsiz")]
    if tekrar:
        h.append(f"gereksiz kelime tekrarı: {tekrar[:3]}")
    return h


# ---------------- sağlayıcılar (hızlı geçiş) ----------------

def _gemini_hizli(sistem: str, istem: str, butce: float) -> tuple[str | None, list[str]]:
    """Gemini modellerini toplam `butce` saniye içinde dener (her çağrı en çok 25 sn, tek deneme); süre dolunca bırakır."""
    if not llm.gemini_anahtarlari():
        return None, ["gemini anahtarı yok"]
    govde = {"systemInstruction": {"parts": [{"text": sistem}]}, "contents": [{"role": "user", "parts": [{"text": istem}]}],
             "generationConfig": {"temperature": 0.9, "responseMimeType": "application/json"}}
    bas, notlar = time.time(), []
    for model in llm._gemini_modelleri():
        kalan = butce - (time.time() - bas)
        if kalan < 8:
            notlar.append(f"süre bütçesi ({butce:.0f} sn) doldu")
            break
        if f"gemini:{model}" in llm._kota_doldu:
            continue
        t0 = time.time()
        try:
            j = llm.gemini_cagir(model, govde, "gemini", zaman=min(45, kalan), deneme=1)
        except llm.TavanDoldu:
            notlar.append("gemini tavanı doldu")
            break
        except Exception as e:  # noqa: BLE001
            j = None
            notlar.append(f"{model}: {type(e).__name__}")
        if j:
            try:
                notlar.append(f"{model}: yanıt {time.time() - t0:.0f} sn")
                return j["candidates"][0]["content"]["parts"][0]["text"], notlar
            except Exception:  # noqa: BLE001
                notlar.append(f"{model}: beklenmeyen yanıt")
        else:
            notlar.append(f"{model}: yanıt yok ({time.time() - t0:.0f} sn)")
    return None, notlar


def _sor(saglayici: str, sistem: str, istem: str) -> tuple[str | None, list[str], float]:
    t0 = time.time()
    if saglayici == "gemini":
        ham, notlar = _gemini_hizli(sistem, istem, GEMINI_BUTCE_SN)
    else:
        ham = llm._groq(sistem, istem)
        notlar = ["groq: yanıt" if ham else "groq: yanıt yok"]
    return ham, notlar, round(time.time() - t0, 1)


def _saglayicilar(kod: str) -> tuple[str, ...]:
    zorla = _test(kod).get("saglayici")
    return (zorla,) if zorla in ("gemini", "groq") else ("gemini", "groq")


def kota_yokla(saglayicilar: tuple[str, ...]) -> dict:
    """2026-12-01: tazelemeden ÖNCE her sağlayıcının ücretsiz kotası var mı — tek kelimelik (1 token) yoklama isteğiyle.
    Kotası olmayan sağlayıcıya asıl istem hiç gönderilmez (gereksiz deneme ve süre yok). Ücretli katmana geçilmez.
    durum: 'var' | 'yok' (günlük ücretsiz kota dolu / anahtar yok) | 'belirsiz' (geçici hata; asıl denemede süre bütçesiyle denenir)"""
    import requests
    s: dict = {}
    if "gemini" in saglayicilar:
        if not llm.gemini_anahtarlari():
            s["gemini"] = {"durum": "yok", "neden": "anahtar yok"}
        else:
            govde = {"contents": [{"role": "user", "parts": [{"text": "1"}]}], "generationConfig": {"maxOutputTokens": 1}}
            modeller, notlar = llm._gemini_modelleri(), []
            s["gemini"] = {"durum": "belirsiz"}
            for model in modeller:
                if f"gemini:{model}" in llm._kota_doldu:
                    notlar.append(f"{model}: günlük kota dolu"); continue
                try:
                    j = llm.gemini_cagir(model, govde, "gemini", zaman=12, deneme=1)
                except llm.TavanDoldu:
                    notlar.append("istek tavanı"); break
                if j is not None:
                    s["gemini"] = {"durum": "var", "model": model}
                    break
                notlar.append(f"{model}: {'günlük kota dolu' if f'gemini:{model}' in llm._kota_doldu else 'geçici hata'}")
            if s["gemini"]["durum"] != "var" and all(f"gemini:{x}" in llm._kota_doldu for x in modeller):
                s["gemini"] = {"durum": "yok", "neden": "tüm anahtar ve modellerde günlük ücretsiz kota dolu"}
            s["gemini"]["notlar"] = notlar
    if "groq" in saglayicilar:
        anahtar = os.environ.get("GROQ_API_KEY")
        if not anahtar:
            s["groq"] = {"durum": "yok", "neden": "anahtar yok"}
        elif "groq" in llm._kota_doldu or not llm.izin("groq"):
            s["groq"] = {"durum": "yok", "neden": "bu çalıştırmada günlük kota dolu"}
        else:
            try:
                r = requests.post("https://api.groq.com/openai/v1/chat/completions", headers={"Authorization": f"Bearer {anahtar}"},
                                  json={"model": llm.GROQ_MODELLER[0], "max_tokens": 1, "messages": [{"role": "user", "content": "1"}]},
                                  timeout=20)
                kalan = {k: r.headers.get(f"x-ratelimit-remaining-{k}") for k in ("requests", "tokens")}
                if r.ok:
                    s["groq"] = {"durum": "var", "kalan": kalan}
                elif r.status_code == 429:
                    gunluk = any(x in r.text.lower() for x in ("per day", "tpd", "rpd"))
                    if gunluk:
                        llm.kota_doldu("groq", r.text)
                    s["groq"] = {"durum": "yok" if gunluk else "var", "neden": "günlük ücretsiz kota dolu" if gunluk else "dakikalık sınır",
                                 "kalan": kalan}
                else:
                    s["groq"] = {"durum": "belirsiz", "neden": f"HTTP {r.status_code}"}
            except Exception as e:  # noqa: BLE001
                s["groq"] = {"durum": "belirsiz", "neden": type(e).__name__}
    return s


# ---------------- hakem ----------------

OLCUTLER = {"ilk_3_saniye": 25, "tutma": 20, "paylasim_yorum": 15, "marka_uyumu": 15, "ozgunluk": 10, "arama_verisi": 10, "akicilik": 5}


def _kural_puan(metin: dict, kod: str, onceki: list[str], aramalar: list[str]) -> dict:
    """Hakem yanıt vermezse aynı ölçütlerin kural tabanlı sürümü (kaba ama tarafsız: iki sürüme aynı kural uygulanır)."""
    an = metin["anlatim"]
    ilk = an[0] if an else ""
    p = {"ilk_3_saniye": 10 + (6 if ilk.endswith("?") else 0) + (5 if _HITAP.search(ilk) else 0) + (4 if not any(k in ilk.lower() for k in KLISE) else 0),
         "tutma": 8 + min(12, 4 * len([s for s in an if 5 <= len(s.split()) <= 14])),
         "paylasim_yorum": 5 + (10 if any(s.strip().endswith("?") for s in an[1:]) else 0),
         "marka_uyumu": 11, "ozgunluk": 10 - (6 if tekrar_mi(ilk, onceki) else 0) - (3 if "şimdi gerçek ekranda" in " ".join(an).lower() else 0),
         "arama_verisi": 10 if any(all(w in " ".join(an).lower() for w in a.lower().split()[:3]) for a in aramalar) else 2,
         "akicilik": max(0, 5 - len(akicilik_denetle(an, kod)))}
    p = {k: max(0, min(OLCUTLER[k], v)) for k, v in p.items()}
    return {"puanlar": p, "toplam": sum(p.values()), "gerekce": "kural tabanlı puan (hakem modeli yanıt vermedi)"}


def hakem(kod: str, m: dict, eski: dict, yeni: dict, veri: dict, onceki: list[str]) -> dict:
    """{'eski': {...}, 'yeni': {...}, 'secilen': 'eski'|'yeni', 'yontem': 'gemini'|'groq'|'kural'}"""
    aramalar = [o for v in veri.get("aramalar", {}).values() for o in v]
    istem = json.dumps({
        "gorev": ("Aynı Reels için iki metin sürümünü TARAFSIZ değerlendir. Hangisinin yeni olduğunu bilmiyorsun; 'A' ve 'B' diye "
                  "verildi. Her birini aynı ölçütlerle puanla (tam sayılar, ölçüt üst sınırını aşma) ve her ölçüte kısa gerekçe yaz."),
        "marka": m["ad"], "uslup": USLUP.get(kod, m.get("ses_tonu", "")), "hedef_kitle": m.get("hedef_kitle", "").strip(),
        "olcutler": {"ilk_3_saniye (25)": "ilk cümle durduruyor mu, merak/soru/şaşırtma var mı, klişe değil mi",
                     "tutma (20)": "her satır yeni bir şey veriyor mu, akış izleyiciyi sona taşıyor mu",
                     "paylasim_yorum (15)": "yorum/paylaşım/kaydetme isteği uyandırıyor mu",
                     "marka_uyumu (15)": "markanın üslubuna ve gerçeklerine uygun mu",
                     "ozgunluk (10)": "son açılışlarla benzer değil mi, kalıp ifade yok mu",
                     "arama_verisi (10)": "insanların gerçekten aradığı bir soruyu cevaplıyor mu",
                     "akicilik (5)": "doğal, akıcı, yüksek sesle okunabilir mi"},
        "son_acilislar": onceki[-10:], "insanlarin_aradiklari": aramalar[:20],
        "A": {"anlatim": eski["anlatim"], "aciklama_ilk_satir": (eski.get("aciklama") or "").split("\n")[0]},
        "B": {"anlatim": yeni["anlatim"], "aciklama_ilk_satir": (yeni.get("aciklama") or "").split("\n")[0]},
        "cikti_bicimi": {"A": {"puanlar": {k: 0 for k in OLCUTLER}, "gerekce": "<2-3 cümle>"},
                         "B": {"puanlar": {k: 0 for k in OLCUTLER}, "gerekce": "<2-3 cümle>"}},
    }, ensure_ascii=False)
    sistem = "Sen tarafsız, sert bir sosyal medya içerik editörüsün. Yalnız JSON döndür."
    for ad in _saglayicilar(kod):
        ham, notlar, sure = _sor(ad, sistem, istem)
        try:
            y = llm._json_ayikla(ham) if ham else None
            a, b = y["A"], y["B"]
            def temiz(x):
                p = {k: max(0, min(OLCUTLER[k], int(round(float((x.get("puanlar") or {}).get(k, 0)))))) for k in OLCUTLER}
                return {"puanlar": p, "toplam": sum(p.values()), "gerekce": str(x.get("gerekce", ""))[:400]}
            e, n = temiz(a), temiz(b)
            if e["toplam"] == 0 and n["toplam"] == 0:
                raise ValueError("boş puan")
            secilen = "yeni" if n["toplam"] > e["toplam"] else "eski"
            log(f"{kod} hakem ({ad}, {sure} sn): eski {e['toplam']} / yeni {n['toplam']} → {secilen}")
            return {"eski": e, "yeni": n, "secilen": secilen, "yontem": ad, "sure_sn": sure}
        except Exception as ex:  # noqa: BLE001
            log(f"{kod} hakem {ad} kullanılamadı ({type(ex).__name__}; {notlar})")
    e, n = _kural_puan(eski, kod, onceki, aramalar), _kural_puan(yeni, kod, onceki, aramalar)
    secilen = "yeni" if n["toplam"] > e["toplam"] else "eski"
    log(f"{kod} hakem (kural): eski {e['toplam']} / yeni {n['toplam']} → {secilen}")
    return {"eski": e, "yeni": n, "secilen": secilen, "yontem": "kural"}


# ---------------- ana akış ----------------

def tazele(kod: str, m: dict, hazir: dict) -> dict | None:
    """Döner: {"secim": "yeni", senaryo, aciklama, anlatim, kaynak, rapor} | {"secim": "eski", rapor} | None (hiç yazılamadı)."""
    from . import ses, strateji
    bas = time.time()
    senaryo = hazir["senaryo"]
    t = _test(kod)
    veri = gunluk_veri(kod, m)
    onceki = son_acilislar(kod)
    gizli = [str(x) for x in t.get("gizli_onceki", [])]   # test: modele GÖSTERİLMEYEN önceki açılışlar → tekrar reddi canlı sınanır
    d = beyin.slotlar(senaryo)
    ilk_slot = "s0.baslik" if "s0.baslik" in d else next(iter(d))
    sahneler = [{"no": i + 1, "tip": sh.get("tip") or sh.get("tur"), "en_cok_kelime": _kelime_siniri(sh, ilk=(i == 0)),
                 "ekranda": ses._sahne_yazilari(sh)} for i, sh in enumerate(senaryo["sahneler"])]
    aramalar = {k: v for k, v in veri["aramalar"].items()}
    istem_tabani = {
        "gorev": ("Bugünün Reels içeriğini BUGÜNÜN koşullarına göre baştan, özgün biçimde yaz. Aynı sahne yapısını koru (slot anahtarları "
                  "AYNEN). Tek gerçek kaynak OLGULAR'dır."),
        "bugun": veri["tarih"], "format": senaryo.get("format") or hazir.get("format"), "konu": senaryo.get("konu"),
        "marka_uslubu": USLUP.get(kod, m.get("ses_tonu", "")),
        "OLGULAR": senaryo.get("olgular", []),
        "slotlar": {k: {"metin": v, "en_fazla": beyin.slot_sinir(k)} for k, v in d.items()},
        "sahneler_anlatim_icin": sahneler,
        "gunluk_veri": {"durum": veri["durum"], "turkiye_gundemi_bugun": veri["gundem"], "insanlarin_aradiklari": aramalar,
                        "kural": ("Bunlar bugün gerçekten ölçüldü. KULLANMAK ZORUNLU DEĞİL: insanlarin_aradiklari içinde bu konuya gerçekten uyan bir soru "
                                  "varsa onu açılışta ya da ana cevapta DOĞAL biçimde işle ve cevabını ver (anahtar kelime serpiştirmek yetmez). "
                                  "Uyan yoksa ya da metni zorlayacaksa kullanilan_arama='yok' yaz; bu bir eksik sayılmaz. Gündem başlıkları ilgisizse KULLANMA. "
                                  "Veride olmayan trend, olay, rakam UYDURMA." if veri["durum"] != "yapilamadi" else
                                  "Bugün güncel veri ALINAMADI: trend/gündem/arama iddiası YAZMA, kullanilan_arama='yok'.")},
        "kanca_kurali": (f"En az 5 FARKLI tipte açılış kancası düşün (merak boşluğu, beklenmedik gerçek, doğrudan soru, problem, iddialı giriş, "
                         f"somut sahne). En güçlüsünü seç: izleyiciye DOĞRUDAN hitap etsin (siz/-niz ya da soru), genel/klişe olmasın "
                         f"(yasak örnekler: {', '.join(KLISE)}). anlatim[0] ile slotlar['{ilk_slot}'] BİREBİR AYNI cümle olsun "
                         f"(en çok {beyin.slot_sinir(ilk_slot)} karakter). son_acilislar_tekrar_etme'ye benzeme."),
        "son_acilislar_tekrar_etme": onceki,
        "anlatim_kurali": (f"anlatim: TAM {len(sahneler)} satır, her sahneye bir; her satır tam, noktalı, yüksek sesle tek nefeste okunabilir bir "
                           f"cümle (10+ kelimeyse virgülle böl); art arda iki kopuk parça yazma; aynı kelimeyi tekrar etme; kelime sayısı o sahnenin "
                           f"en_cok_kelime sınırını geçmesin; 'siz' hitabı; son satır harekete çağrı ({m['cta']}). Web adresi, emoji, etiket yok. "
                           "Rakam yalnız OLGULAR'da ya da ekranda varsa."),
        "cikti_bicimi": {"slotlar": {"<aynı anahtar>": "<yeni metin>"}, "anlatim": ["<satır>"], "aciklama": "<caption>",
                         "kanca_adaylari": ["<5 farklı tipte aday>"], "secilen_kanca_neden": "<1 cümle>",
                         "kullanilan_arama": "<insanlarin_aradiklari listesinden BİREBİR bir öneri ya da 'yok'>",
                         "arama_nasil_kullanildi": "<1 cümle>"},
    }
    sistem = beyin._sistem(m) + "\n" + strateji.baglam(kod, m)
    tum_aramalar = [o for v in aramalar.values() for o in v]
    denemeler, yeni = [], None
    sira = _saglayicilar(kod)
    kota = kota_yokla(sira[:1])   # Groq kotası korunur: yalnız ilk sağlayıcı şimdi yoklanır, Groq gerekince
    aktif = [a for a in sira if a not in kota or kota[a].get("durum") != "yok"]
    log(f"{kod} kota ön kontrolü: " + "; ".join(f"{a}={v.get('durum')}" + (f" ({v.get('neden') or v.get('model') or ''})") for a, v in kota.items())
        + (f" → denenecek: {', '.join(aktif)}" if aktif else " → hiçbir sağlayıcıda kota yok, yeni metin denenmeyecek"))
    if not aktif:
        rapor = {"zaman": simdi().isoformat(timespec="seconds"), "gunluk_veri": veri["durum"], "kota_on_kontrol": kota, "denemeler": [],
                 "durum": "saglayici_kotasi_yok", "test_sonucu": "sağlayıcı kotası nedeniyle test edilemedi (hakem çalıştırılmadı)",
                 "plan_metin_kaynagi": senaryo.get("metin_kaynagi"), "test": t or None, "sure_sn": round(time.time() - bas, 1)}
        _kaydet(kod, {"rapor": rapor})
        return {"secim": "eski", "rapor": rapor}
    for ad in aktif:
        if ad not in kota:   # Groq: ancak Gemini metin getiremediyse yoklanır (gereksiz çağrı yok)
            kota.update(kota_yokla((ad,)))
            log(f"{kod} kota ön kontrolü ({ad}): {kota[ad].get('durum')} {kota[ad].get('neden') or ''}")
            if kota[ad].get("durum") == "yok":
                continue
        geri = ""
        for tur in range(2):
            istem = json.dumps(istem_tabani, ensure_ascii=False) + (f"\n\nÖNCEKİ YANIT REDDEDİLDİ, şunları düzelt: {geri}" if geri else "")
            ham, notlar, sure = _sor(ad, sistem, istem)
            if not ham:
                denemeler.append({"saglayici": ad, "tur": tur + 1, "sonuc": "yanıt yok", "sure_sn": sure, "notlar": notlar})
                log(f"{kod} tazeleme {ad}: yanıt yok ({sure} sn; {notlar}) → sıradaki sağlayıcı")
                break
            try:
                y = llm._json_ayikla(ham)
            except Exception:  # noqa: BLE001
                y = None
            if not isinstance(y, dict) or not isinstance(y.get("slotlar"), dict) or not isinstance(y.get("anlatim"), list):
                geri = "Yanıt istenen JSON biçiminde değildi (slotlar nesne, anlatim liste olmalı)."
                denemeler.append({"saglayici": ad, "tur": tur + 1, "sonuc": "biçim hatası", "sure_sn": sure})
                continue
            yeni_sl = {k: str(y["slotlar"].get(k, v)).strip() for k, v in d.items()}
            anlatim = [ses.konusma_metni(str(s), m) for s in y["anlatim"]]
            if anlatim and len(anlatim[0]) <= beyin.slot_sinir(ilk_slot):
                yeni_sl[ilk_slot] = y["anlatim"][0].strip()   # ilk ekran yazısı = ilk ses cümlesi (birebir)
            aday = beyin.slot_yaz(senaryo, yeni_sl)
            aciklama = str(y.get("aciklama", "")).strip()
            hatalar = beyin.metin_denetle(aday, aciklama, m, referans=senaryo) + ses.anlatim_denetle(anlatim, aday, m)
            # 2026-12-01 2. tur hata düzeltmesi: ekran yazısı ham metin, ses cümlesi konuşma metnine çevrilmiş ("4" → "dört");
            # ikisi de aynı dönüşümden geçirilip karşılaştırılır. Mesaj gerçek nedeni söyler.
            if anlatim and _norm(ses.konusma_metni(yeni_sl[ilk_slot], m)) != _norm(anlatim[0]):
                ham0 = str(y["anlatim"][0]).strip()
                if len(ham0) > beyin.slot_sinir(ilk_slot):
                    hatalar.append(f"ilk anlatım cümlesi ekrana birebir yazılacak ama {len(ham0)} karakter; en çok "
                                   f"{beyin.slot_sinir(ilk_slot)} karakterlik tek cümle yaz ve slotlar['{ilk_slot}'] ile aynı olsun")
                else:
                    hatalar.append(f"ekran kancası (slotlar['{ilk_slot}']) ile ilk ses cümlesi aynı mesaj değil; ikisini birebir aynı yaz")
            for i, (s, sh) in enumerate(zip(anlatim, sahneler)):
                if len(s.split()) > sh["en_cok_kelime"] + 2:
                    hatalar.append(f"anlatım {i}: {len(s.split())} kelime (sınır {sh['en_cok_kelime']})")
            hatalar += akicilik_denetle(anlatim, kod)
            ka = str(y.get("kullanilan_arama", "yok")).strip()
            if veri["durum"] == "yapilamadi" and ka.lower() != "yok":
                hatalar.append("veri alınamadığı hâlde arama verisi kullanılmış gibi yazılmış")
            elif ka.lower() != "yok":
                if ka not in tum_aramalar:
                    hatalar.append(f"kullanilan_arama listede yok (uydurma olabilir): «{ka}»")
                else:
                    oz = [w for w in re.findall(r"[a-zçğıöşü]{4,}", ka.lower()) if w not in ("nasıl", "neden", "nedir")]
                    metin_k = " ".join(anlatim).lower()
                    if not any(w[:5] in metin_k for w in oz):
                        # zorunlu değil: metin reddedilmez, yalnız "aramayı kullandım" iddiası düşürülür (raporda görünür)
                        y["arama_dusuldu"] = ka
                        y["kullanilan_arama"] = ka = "yok"
            hatalar += uydurma_olay(anlatim + [aciklama], senaryo.get("olgular", []))
            t_ilk = tekrar_mi(anlatim[0] if anlatim else "", onceki + gizli)
            if t_ilk:
                hatalar.append(f"açılış son içeriklerdeki şuna çok benziyor: «{t_ilk[:60]}»")
            if hatalar:
                geri = "; ".join(hatalar[:8])
                denemeler.append({"saglayici": ad, "tur": tur + 1, "sonuc": "denetim", "sure_sn": sure, "hatalar": hatalar[:8],
                                  "tekrar_reddi": bool(t_ilk), "acilis": anlatim[0] if anlatim else ""})
                log(f"{kod} tazeleme {ad} {tur + 1}. tur denetimden geçmedi ({sure} sn): {geri[:220]}")
                continue
            denemeler.append({"saglayici": ad, "tur": tur + 1, "sonuc": "gecti", "sure_sn": sure})
            yeni = {"senaryo": aday, "aciklama": aciklama, "anlatim": anlatim, "kaynak": ad, "y": y}
            break
        if yeni:
            break
    rapor = {"zaman": simdi().isoformat(timespec="seconds"), "gunluk_veri": veri["durum"], "veri_hatalari": veri["hatalar"],
             "denemeler": denemeler, "plan_metin_kaynagi": senaryo.get("metin_kaynagi"),
             "plan_anlatim_kaynagi": hazir.get("anlatim_kaynagi"), "test": t or None, "kota_on_kontrol": kota}
    if not yeni:
        uretildi = any(x["sonuc"] in ("denetim", "biçim hatası") for x in denemeler)
        if not denemeler and kota and all(v.get("durum") == "yok" for v in kota.values()):
            rapor.update(durum="saglayici_kotasi_yok", test_sonucu="sağlayıcı kotası nedeniyle test edilemedi (hakem çalıştırılmadı)",
                         sure_sn=round(time.time() - bas, 1))
            log(f"{kod} tazeleme: hiçbir sağlayıcıda kota yok → yeni metin denenmedi, planın metni")
            _kaydet(kod, {"rapor": rapor})
            return {"secim": "eski", "rapor": rapor}
        rapor.update(durum="denetimden_gecmedi" if uretildi else "saglayici_yanit_vermedi",
                     test_sonucu=("yeni metin üretildi ama denetimden geçmedi — içerik testi BAŞARISIZ (hakem çalıştırılmadı)" if uretildi
                                  else "sağlayıcı kotası/yanıtı nedeniyle test edilemedi (hakem çalıştırılmadı)"),
                     sure_sn=round(time.time() - bas, 1))
        log(f"{kod} tazeleme yazılamadı (denetimden geçen metin yok) → planın metni ({senaryo.get('metin_kaynagi')}) kullanılacak")
        _kaydet(kod, {"rapor": rapor})
        return {"secim": "eski", "rapor": rapor}
    y = yeni.pop("y")
    eski_metin = {"anlatim": hazir.get("anlatim") or [], "aciklama": hazir.get("aciklama") or ""}
    hk = hakem(kod, m, eski_metin, {"anlatim": yeni["anlatim"], "aciklama": yeni["aciklama"]}, veri, onceki)
    rapor.update(hakem=hk, kullanilan_arama=str(y.get("kullanilan_arama", "yok"))[:160],
                 arama_kaynagi=("Google otomatik tamamlama (" + next((k for k, v in aramalar.items() if y.get("kullanilan_arama") in v), "-") + ")")
                 if y.get("kullanilan_arama") in tum_aramalar else None,
                 arama_nasil=str(y.get("arama_nasil_kullanildi", ""))[:240], arama_dusuldu=y.get("arama_dusuldu"),
                 kanca_adaylari=[str(x)[:120] for x in (y.get("kanca_adaylari") or [])][:6],
                 secilen_kanca_neden=str(y.get("secilen_kanca_neden", ""))[:200],
                 yeni_anlatim=yeni["anlatim"], yeni_aciklama=yeni["aciklama"], eski_anlatim=eski_metin["anlatim"],
                 sure_sn=round(time.time() - bas, 1))
    if hk.get("yontem") == "kural":
        rapor.update(durum="hakem_calismadi", test_sonucu="yeni metin denetimden geçti ama hakem modeli yanıt vermedi — başarılı sayılmaz, "
                                                          "plan metni korunuyor (kural puanı yalnız bilgi için)")
        log(f"{kod}: hakem modeli yanıt vermedi → yeni metin başarılı sayılmadı, plan metni korunuyor")
        _kaydet(kod, {"rapor": rapor})
        return {"secim": "eski", "rapor": rapor}
    rapor["test_sonucu"] = f"iki gerçek metin karşılaştırıldı ({hk.get('yontem')}): eski {hk['eski']['toplam']} / yeni {hk['yeni']['toplam']}"
    if hk["secilen"] != "yeni":
        rapor["durum"] = "eski_secildi"
        log(f"{kod}: hakem eski metni seçti ({hk['eski']['toplam']} ≥ {hk['yeni']['toplam']}) → planın metni korunuyor")
        _kaydet(kod, {"rapor": rapor})
        return {"secim": "eski", "rapor": rapor}
    rapor["durum"] = "tazelendi"
    yeni["senaryo"]["tazeleme"] = rapor
    yeni["senaryo"]["anlatim_kaynagi"] = yeni["kaynak"]
    yeni["senaryo"]["metin_kaynagi"] = yeni["kaynak"]
    log(f"{kod} tazelendi ({yeni['kaynak']}, {rapor['sure_sn']} sn): «{yeni['anlatim'][0]}» · arama: {rapor['kullanilan_arama']}")
    _kaydet(kod, {"rapor": rapor})
    return {"secim": "yeni", **yeni, "rapor": rapor}


def _kaydet(kod: str, veri: dict) -> None:
    try:
        CIKTI_KAYIT.mkdir(parents=True, exist_ok=True)
        (CIKTI_KAYIT / f"{kod}.json").write_text(json.dumps(veri, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass


if __name__ == "__main__":   # kuru deneme: python -m otopilot.tazele <kod>  (video üretmez, yayınlamaz)
    import sys
    from . import plan
    kod = sys.argv[1]
    m = beyin.guncel_marka(kod)
    oge = plan.oku(kod).get(simdi().date().isoformat()) or next(iter(plan.oku(kod).values()))
    print(json.dumps(tazele(kod, m, oge), ensure_ascii=False, indent=1, default=str)[:6000])
