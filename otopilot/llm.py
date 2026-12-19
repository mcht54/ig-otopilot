"""Ücretsiz LLM katmanı: önce Gemini (ücretsiz katman), olmazsa Groq; ikisi de yoksa None döner
ve çağıran taraf kural motoruna düşer. Hiçbir ücretli servis kullanılmaz."""
from __future__ import annotations

import json
import os
import re
import subprocess
import time

import requests

from . import gemini_havuz as _gh
from . import ortak as _ortak
from .ortak import log

# Model adları sabit yazılmaz: Google eski modelleri emekliye ayırınca (404) otomasyon kural metnine düşüyordu.
# GEMINI_MODELLER verilirse önce onlar denenir; ardından hesabın erişebildiği en yeni "flash" modeller kendiliğinden bulunur.
GEMINI_MODELLER = [m for m in os.environ.get("GEMINI_MODELLER", "").split(",") if m]
_ATLA = ("image", "tts", "audio", "live", "embed", "vision", "thinking", "learnlm", "robotics", "computer")
_kesif: list[str] | None = None


def model_sirala(adlar: list[str]) -> list[str]:
    """Kararlı modeller önce (önizlemeler habersiz kalkabiliyor), sonra en yeni sürüm, tam > lite."""
    def puan(ad: str):
        m = re.search(r"gemini-(\d+(?:\.\d+)?)", ad)
        surum = float(m.group(1)) if m else 0.0
        return (not re.search(r"preview|exp", ad), surum, "lite" not in ad, -len(ad))
    secilen = [a for a in adlar if "flash" in a and not any(x in a for x in _ATLA)]
    return sorted(dict.fromkeys(secilen), key=puan, reverse=True)


def model_listesi() -> list[dict]:
    """Hesabın erişebildiği modeller (ilk anahtar geçersizse sıradakiyle). Olmazsa []."""
    son = None
    for k in gemini_anahtarlari()[:3]:
        try:
            r = requests.get("https://generativelanguage.googleapis.com/v1beta/models", params={"pageSize": 200},
                             headers={"x-goog-api-key": k}, timeout=30)
            r.raise_for_status()
            return r.json().get("models", [])
        except Exception as e:
            son = e
            log(f"gemini model listesi alınamadı [{_gh.parmak(k)}]: {str(e)[:120]}")
    if son is None:
        log("gemini model listesi alınamadı: anahtar yok")
    return []


def _gemini_modelleri(anahtar: str | None = None) -> list[str]:
    global _kesif
    if _kesif is None:
        adlar = [m["name"].removeprefix("models/") for m in model_listesi()
                 if "generateContent" in m.get("supportedGenerationMethods", [])]
        _kesif = model_sirala(adlar)[:4]
        log(f"gemini modelleri: {', '.join(_kesif) or 'yok'}")
    return list(dict.fromkeys(GEMINI_MODELLER + _kesif))


# ---- Anahtar havuzu (2026-11-28): GEMINI_API_KEY, GEMINI_API_KEY_2 … _9 (ayrı Gmail hesaplarının ücretsiz projeleri).
# Günlük kotası dolan anahtar o model için o Google günü (TR 11:00'e kadar) atlanır: durum/gemini-havuz.json (yalnız
# sha256[:8] parmak izi; durum/ commit'lendiği için çalıştırmalar arası da geçerli). Hepsi doluysa kural metni / Groq.
class TavanDoldu(Exception):
    """Bu çalıştırmanın istek tavanı doldu (izin() False)."""


def gemini_anahtarlari() -> list[str]:
    return _gh.anahtarlar()


def havuz(etiket: str = "gemini") -> "_gh.Havuz":
    def gonder(model, govde, anahtar, zaman, yol="generateContent"):
        if not izin(etiket):
            raise TavanDoldu(etiket)
        r = requests.post(f"{_gh.API}/models/{model}:{yol}", headers={"x-goog-api-key": anahtar}, json=govde, timeout=zaman)
        return r.status_code, (getattr(r, "text", "") or "")
    return _gh.Havuz(_ortak.DURUM / "gemini-havuz.json", gemini_anahtarlari, gunluk=log, gonder=gonder)


def gemini_cagir(model: str, govde: dict, etiket: str = "gemini", zaman: float = 90, deneme: int = 2) -> dict | None:
    """Havuzla tek model çağrısı. Yanıt JSON'u ya da None (bu model olmadı → sıradaki model).
    Bütün anahtarların günlük kotası doluysa kota_doldu(f"{etiket}:{model}"). İstek tavanı dolarsa TavanDoldu fırlar."""
    try:
        return havuz(etiket).cagir(model, govde, zaman=zaman, deneme=deneme)
    except _gh.GunlukKota:
        kota_doldu(f"{etiket}:{model}")
    except _gh.AnahtarYok:
        pass
    except _gh.GeminiHatasi as e:
        log(f"{etiket} {model} hata: {str(e)[:160]}")
    return None
# 2026-11-26: llama-3.3-70b-versatile Groq'tan kaldırıldı; sıra = Türkçesi en doğal olan önce. Kaldırılan model atlanır.
GROQ_MODELLER = [m for m in (os.environ.get("GROQ_MODEL", ""), "qwen/qwen3.8-27b", "openai/gpt-oss-120b") if m]
GROQ_MODEL = GROQ_MODELLER[0]

# ÜCRET FRENİ: yalnız ücretsiz katman. Gemini projelerine ödeme hesabı BAĞLANMAZ (bağlı değilken kota dolunca Google
# ücret yazmaz, 429 döner). Ek güvence: çalıştırma başına istek tavanı + günlük kota dolunca o çalıştırmada bir daha denenmez.
ISTEK_TAVANI = int(os.environ.get("YZ_ISTEK_TAVANI", "80"))
_sayac = {"istek": 0}
_kota_doldu: set[str] = set()


def izin(saglayici: str) -> bool:
    """Bu çalıştırmada bu sağlayıcıya istek atılabilir mi (tavan / kota freni)."""
    if saglayici in _kota_doldu:
        return False
    if _sayac["istek"] >= ISTEK_TAVANI:
        if "tavan" not in _kota_doldu:
            log(f"yapay zekâ istek tavanı ({ISTEK_TAVANI}) doldu; bu çalıştırmada kural metni/yedek ses kullanılacak")
            _kota_doldu.add("tavan")
        return False
    _sayac["istek"] += 1
    return True


def kota_doldu(saglayici: str, yanit_metni: str = "") -> None:
    if saglayici not in _kota_doldu:
        log(f"{saglayici}: günlük ücretsiz kota doldu; bu çalıştırmada bir daha denenmeyecek (ücretli katmana geçilmez)")
    _kota_doldu.add(saglayici)
    try:  # panel "Yapay zekâ" rozeti (2026-11-27): durum/kota.json (rakam/anahtar yok)
        import pathlib
        from .kota_kaydi import kaydet
        tur = "groq" if saglayici == "groq" else ("_ses" if saglayici.startswith("gemini-ses") else
                                                    ("_ara" if saglayici.startswith("gemini-ara") else "gemini_metin"))
        if not tur.startswith("_"):
            kaydet(pathlib.Path(__file__).resolve().parent.parent / "durum", tur)
    except Exception:  # noqa: BLE001
        pass


def kota_ayrinti(r) -> tuple[str, bool]:
    """429 yanıtından yalnız quotaId ve retryDelay alanları (gövde/anahtar loglanmaz). (log metni, günlük kota mı) döner.
    JSON çözülemezse ya da alan yoksa metindeki 'PerDay' / 'per day' ifadesine bakılır."""
    kimlikler, gecikme = [], ""
    try:
        j = r.json()
        hata = j.get("error") if isinstance(j, dict) else None
        ayrintilar = (hata.get("details") or []) if isinstance(hata, dict) else []
        for d in ayrintilar:
            tur = str(d.get("@type", ""))
            if tur.endswith("QuotaFailure"):
                kimlikler += [str(v.get("quotaId", ""))[:120] for v in d.get("violations", []) if v.get("quotaId")]
            elif tur.endswith("RetryInfo"):
                gecikme = str(d.get("retryDelay", ""))[:20]
    except Exception:
        pass
    metin = getattr(r, "text", "") or ""
    gunluk = any("PerDay" in k for k in kimlikler) or "PerDay" in metin or "per day" in metin.lower()
    parca = [f"quotaId={','.join(kimlikler)}"] if kimlikler else []
    if gecikme:
        parca.append(f"retryDelay={gecikme}")
    return " ".join(parca) or "ayrıntı yok", gunluk


def _json_ayikla(metin: str):
    metin = metin.strip()
    metin = re.sub(r"^```(?:json)?\s*|\s*```$", "", metin)
    try:
        return json.loads(metin)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", metin, re.S)
        if m:
            return json.loads(m.group(0))
        raise


def _gemini(sistem: str, istem: str) -> str | None:
    if not gemini_anahtarlari():
        return None
    govde = {"systemInstruction": {"parts": [{"text": sistem}]},
             "contents": [{"role": "user", "parts": [{"text": istem}]}],
             "generationConfig": {"temperature": 0.9, "responseMimeType": "application/json"}}
    for model in _gemini_modelleri():
        if f"gemini:{model}" in _kota_doldu:
            continue
        try:
            j = gemini_cagir(model, govde, "gemini", zaman=90, deneme=2)
        except TavanDoldu:
            return None
        if j is None:
            continue
        try:
            return j["candidates"][0]["content"]["parts"][0]["text"]
        except Exception as e:  # beklenmeyen yanıt
            log(f"gemini {model} hata: {str(e)[:160]}")
    return None


_groq_bekleme = 0  # bir çalıştırmada en çok 3 dakikalık-sınır beklemesi


def _groq(sistem: str, istem: str) -> str | None:
    anahtar = os.environ.get("GROQ_API_KEY")
    if not anahtar or not izin("groq"):
        return None
    for model in dict.fromkeys(GROQ_MODELLER):
        try:
            r = requests.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers={"Authorization": f"Bearer {anahtar}"},
                json={
                    "model": model,
                    "temperature": 0.9,
                    "response_format": {"type": "json_object"},
                    "messages": [{"role": "system", "content": sistem}, {"role": "user", "content": istem}],
                },
                timeout=90,
            )
            if r.status_code == 429:
                # Ücretsiz katmanda iki tür sınır var: dakikalık (TPM/RPM, birkaç saniye sonra açılır) ve günlük.
                # Kısa bekleme isteniyorsa bekleyip AYNI ücretsiz anahtarla bir kez daha denenir; günlükse durulur. Ücretliye asla geçilmez.
                try:
                    bekle = float(r.headers.get("retry-after") or 0)
                except ValueError:
                    bekle = 0
                gunluk_mu = "per day" in r.text.lower() or "tpd" in r.text.lower() or "rpd" in r.text.lower() or bekle > 120
                if not gunluk_mu and _groq_bekleme < 3:
                    globals()["_groq_bekleme"] = _groq_bekleme + 1
                    log(f"groq dakikalık sınır; {int(bekle or 20)} sn bekleniyor (ücretsiz katman)")
                    time.sleep(min(max(bekle, 5), 65))
                    r = requests.post("https://api.groq.com/openai/v1/chat/completions", headers={"Authorization": f"Bearer {anahtar}"},
                                      json={"model": model, "temperature": 0.9, "response_format": {"type": "json_object"},
                                            "messages": [{"role": "system", "content": sistem}, {"role": "user", "content": istem}]}, timeout=90)
                    if r.ok:
                        return r.json()["choices"][0]["message"]["content"]
                if r.status_code == 429:
                    kota_doldu("groq", r.text)
                    return None
            if r.status_code in (400, 404) and "model" in r.text.lower():  # model kaldırılmış/desteklenmiyor → sıradaki
                log(f"groq {model} kullanılamıyor ({r.status_code}); sıradaki model")
                continue
            r.raise_for_status()
            return r.json()["choices"][0]["message"]["content"]
        except Exception as e:
            log(f"groq {model} hata: {str(e)[:160]}")
    return None


# ---- Claude (2026-12-19): YALNIZ Mac'te, kullanıcının kendi Claude aboneliğiyle (`claude -p`). GitHub Actions'ta
# OTOPILOT_CLAUDE tanımlı değildir → bu yol hiç çalışmaz, davranış eskisiyle aynı. API anahtarı kullanılmaz (ücret yok):
# ortamda ANTHROPIC_API_KEY varsa CLI ücretli API'ye geçeceği için çağrı yapılmaz.
CLAUDE_CLI = os.environ.get("OTOPILOT_CLAUDE", "")
CLAUDE_TAVAN = int(os.environ.get("OTOPILOT_CLAUDE_TAVAN", "40"))
_claude_sayac = {"istek": 0, "hata": 0}


def _claude(sistem: str, istem: str) -> str | None:
    if not CLAUDE_CLI or os.environ.get("ANTHROPIC_API_KEY") or "claude" in _kota_doldu:
        return None
    if _claude_sayac["istek"] >= CLAUDE_TAVAN or _claude_sayac["hata"] >= 3:
        return None
    _claude_sayac["istek"] += 1
    try:
        r = subprocess.run([CLAUDE_CLI, "-p", istem, "--system-prompt", sistem + "\nYalnız istenen JSON nesnesini döndür; açıklama, kod çiti yok.",
                            "--tools", "", "--strict-mcp-config", "--no-session-persistence", "--output-format", "json",
                            "--max-turns", "1"], capture_output=True, text=True, timeout=300)
        j = json.loads(r.stdout or "{}")
        if r.returncode != 0 or j.get("is_error"):
            metin = (j.get("result") or r.stderr or "")[:200]
            _claude_sayac["hata"] += 1
            if re.search(r"limit|quota|kullan", metin, re.I):
                kota_doldu("claude")
            log(f"claude hata: {metin}")
            return None
        return j.get("result") or None
    except Exception as e:  # noqa: BLE001
        _claude_sayac["hata"] += 1
        log(f"claude çağrılamadı: {type(e).__name__}: {str(e)[:160]}")
        return None


def json_sor(sistem: str, istem: str, saglayicilar: tuple[str, ...] = ("gemini", "groq")) -> dict | None:
    """JSON nesnesi döndürür; hiçbir sağlayıcı çalışmazsa None. `saglayicilar` sırayı/alt kümeyi seçer.
    Mac'te OTOPILOT_CLAUDE tanımlıysa Claude her zaman önce denenir (ücretsiz katman yedekte kalır)."""
    tablo = {"gemini": _gemini, "groq": _groq, "claude": _claude}
    if CLAUDE_CLI:
        saglayicilar = ("claude",) + tuple(a for a in saglayicilar if a != "claude")
    for ad, f in ((a, tablo[a]) for a in saglayicilar):
        yanit = f(sistem, istem)
        if not yanit:
            continue
        try:
            veri = _json_ayikla(yanit)
            if isinstance(veri, dict):
                veri["_saglayici"] = ad
                return veri
        except Exception as e:
            log(f"{ad} JSON çözülemedi: {e}")
    return None


def ara(istem: str) -> dict | None:
    """Google Arama destekli Gemini çağrısı (ücretsiz katman). {"metin", "kaynaklar": [{uri, baslik}]} ya da None."""
    if not gemini_anahtarlari():
        return None
    govde = {"contents": [{"parts": [{"text": istem}]}], "tools": [{"google_search": {}}],
             "generationConfig": {"temperature": 0.4}}
    for model in _gemini_modelleri():
        if f"gemini-ara:{model}" in _kota_doldu:
            continue
        try:
            j = gemini_cagir(model, govde, "gemini-ara", zaman=120, deneme=2)
        except TavanDoldu:
            return None
        if j is None:
            continue
        try:
            c = j["candidates"][0]
            gm = c.get("groundingMetadata") or {}
            return {"metin": "".join(p.get("text", "") for p in c["content"]["parts"]),
                    "kaynaklar": [{"uri": ch.get("web", {}).get("uri", ""), "baslik": ch.get("web", {}).get("title", "")}
                                  for ch in gm.get("groundingChunks", [])]}
        except Exception as e:
            log(f"gemini arama {model} hata: {str(e)[:160]}")
    return None


def var_mi() -> bool:
    return bool(CLAUDE_CLI or gemini_anahtarlari() or os.environ.get("GROQ_API_KEY"))
