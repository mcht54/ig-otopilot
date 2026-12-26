"""Taraf videosu (2026-12-26, kullanıcı: "bu videolar bilgi veriyor ama taraf tutturmuyor").

İzleyiciyi iki saygın seçenekten birine yerleştiren video: kapakta iki seçenek → A'nın gerekçesi → B'nin gerekçesi →
kararı zorlaştıran gerçek → "yoruma tek kelime yazın". Fikirler elle yazılmış bankadan (taraf_banka/<kod>.json) sırayla
gelir; ekran, anlatım ve açıklama hazır olduğu için yapay zekâ yeniden yazmaz (kaynak: "banka"). Banka bitince aynı
kurallarla yapay zekâ yeni fikir kurar; kuramazsa markanın diğer formatları devreye girer (gün boş kalmaz).

Hangi gün: markalar/<kod>.yaml taraf_gunleri (0=Pazartesi). Kapatma: OTOPILOT_TARAF=kapali."""
from __future__ import annotations

import datetime as dt
import json
import os
import re
from pathlib import Path

from . import ses
from .ortak import log

KOK = Path(__file__).resolve().parents[1]
BANKA = Path(__file__).parent / "taraf_banka"
GORSEL = KOK / "sablon" / "taraf"
ALANLAR = ("id", "kanca", "a", "b", "ga", "gb", "a_ekran", "a_ses", "b_ekran", "b_ses", "dugum", "dugum_ses", "son_ses",
           "aciklama", "anahtar_kelime")
EN_COK_KELIME = 64
# Soru eki (mı/mi/mu/mü) en az bir kez geçer; evet/hayırla cevaplanan ya da izleyiciyi oyalayan kanca taraf tutturmaz
SORU = re.compile(r"(?<!\w)m[ıiuü](?:s[ıiuü]n[ıiuü]z)?(?!\w)", re.I)


def acik() -> bool:
    return os.environ.get("OTOPILOT_TARAF", "acik").strip().lower() not in ("kapali", "0", "false", "hayir")


def gunu_mu(marka: dict, gun: dt.date) -> bool:
    return acik() and gun.weekday() in (marka.get("taraf_gunleri") or [])


def banka(kod: str) -> list[dict]:
    p = BANKA / f"{kod}.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else []


def gorseller(kod: str) -> list[str]:
    return sorted(f.stem for f in (GORSEL / kod).glob("*.jpg"))


def _satirlar(f: dict) -> list[str]:
    return [f["kanca"], f["a_ses"], f["b_ses"], f["dugum_ses"], f["son_ses"]]


def fikir_denetle(f: dict, kod: str, marka: dict) -> list[str]:
    from .beyin import GENEL_YASAK, SINIR
    from .film import oyun_kancasi
    eksik = [a for a in ALANLAR if not str(f.get(a) or "").strip()]
    if eksik:
        return [f"eksik alan: {eksik}"]
    h = []
    if len(f["kanca"].split()) > 7 or not f["kanca"].endswith("?") or not SORU.search(f["kanca"]):
        h.append("kanca en çok 7 kelimelik, iki seçenekli bir soru olmalı")
    if oyun_kancasi(f["kanca"]):
        h.append("oyun kancası")
    if {f["a"].lower(), f["b"].lower()} & {"evet", "hayır"}:
        h.append("seçenekler evet/hayır olamaz")
    if max(len(f["a"]), len(f["b"])) > 16 or f["a"] == f["b"]:
        h.append("seçenek adı en çok 16 harf ve birbirinden farklı")
    for g in ("ga", "gb"):
        if not (GORSEL / kod / f"{f[g]}.jpg").exists():
            h.append(f"görsel yok: {f[g]}")
    if f["ga"] == f["gb"]:
        h.append("iki seçeneğin görseli aynı")
    for a, sinir in (("kanca", SINIR["baslik"]), ("a_ekran", SINIR["baslik"]), ("b_ekran", SINIR["baslik"]),
                     ("dugum", SINIR["baslik"]), ("dugum_alt", SINIR["alt"])):
        if len(f.get(a) or "") > sinir:
            h.append(f"{a} uzun ({len(f[a])}>{sinir})")
    kelime = sum(len(s.split()) for s in _satirlar(f))
    if kelime > EN_COK_KELIME:
        h.append(f"anlatım uzun ({kelime} kelime)")
    metin = " ".join(str(v) for k, v in f.items() if k not in ("id", "ga", "gb")).lower()
    h += [f"yasak ifade: {y}" for y in [*marka["yasak_ifadeler"], *GENEL_YASAK] if re.search(rf"(?<!\w){re.escape(y.lower())}", metin)]
    if re.search(r"\d", metin):   # taraf videosu görüş anlatır; rakam iddiası kaynak ister
        h.append("rakam var")
    return h


def senaryo_kur(f: dict, kod: str, marka: dict, kaynak: str = "banka") -> dict:
    ga, gb = (f"yerel:sablon/taraf/{kod}/{f[g]}.jpg" for g in ("ga", "gb"))
    ak = f["anahtar_kelime"]
    return {
        "format": "taraf", "anahtar": f"taraf:{f['id']}", "konu": f["kanca"], "anahtar_kelime": ak, "sabit": kaynak,
        "olgular": [f["a_ekran"], f["b_ekran"], f["dugum"]],
        "sahneler": [
            {"tur": "kart", "tip": "kapak", "sure": 2.8, "gorsel": ga, "gorsel2": gb, "a_ad": f["a"], "b_ad": f["b"],
             "baslik": f["kanca"], "kanca_yeni": f["kanca"]},
            {"tur": "kart", "tip": "savunma", "sure": 3.4, "gorsel": ga, "yan": "a", "etiket": f["a"], "baslik": f["a_ekran"]},
            {"tur": "kart", "tip": "savunma", "sure": 3.4, "gorsel": gb, "yan": "b", "etiket": f["b"], "baslik": f["b_ekran"]},
            {"tur": "kart", "tip": "dugum", "sure": 3.2, "gorsel": ga, "gorsel2": gb, "etiket": "Bir de şu var",
             "baslik": f["dugum"], **({"alt": f["dugum_alt"]} if f.get("dugum_alt") else {})},
            {"tur": "kart", "tip": "oy", "sure": 3.6, "gorsel": ga, "gorsel2": gb, "a_ad": f["a"], "b_ad": f["b"],
             "baslik": "Siz hangi taraftasınız?", "alt": "Yoruma tek kelime yazın"},
        ],
        "hikaye": {"gorsel": ga, "etiket": f"{f['a']} / {f['b']}"[:26], "baslik": f["kanca"], "alt": "Tarafınızı videonun yorumlarına yazın"},
        "sabit_anlatim": [ses.konusma_metni(s, marka) for s in _satirlar(f)],
        "sabit_aciklama": f["aciklama"], "secenekler": [f["a"], f["b"]],
    }


def aciklama(senaryo: dict, marka: dict, rnd) -> str:
    from .beyin import etiket_sec
    a, b = senaryo["secenekler"]
    return "\n".join([senaryo["konu"], "", senaryo["sabit_aciklama"], "", f"💬 {a} / {b}: tarafınızı yoruma tek kelimeyle yazın.",
                      f"👉 {marka.get('taraf_cta') or marka['cta']}: {marka['site_kisa']}", "", " ".join(etiket_sec(marka, rnd))])


# ---------------- banka bitince ----------------

def _benzer(f: dict, eski: list[dict]) -> bool:
    """Yalnız adı/rakamı değişen fikir yeni fikir değildir: seçenek çifti ya da kancanın anlamlı köklerinin çoğu ortaksa kopya."""
    from .film import _kokler
    k, s = _kokler(f["kanca"]), {f["a"].lower(), f["b"].lower()}
    for e in eski:
        ek = _kokler(e["kanca"])
        if s == {e["a"].lower(), e["b"].lower()} or (k and ek and len(k & ek) / min(len(k), len(ek)) >= 0.67):
            return True
    return False


def yeni_fikir(kod: str, marka: dict, eski_kancalar: list[str]) -> dict | None:
    from . import llm
    if not llm.var_mi():
        return None
    b = banka(kod)
    ornek = {k: v for k, v in (b[0] if b else {}).items()}
    sistem = (f"{marka['ad']} için Instagram'da TARAF videosu fikri yazıyorsun: izleyici iki saygın seçenekten birini savunmak için yorum yazar.\n"
              f"Hedef kitle: {marka['hedef_kitle'].strip()}\nSes tonu: {marka['ses_tonu'].strip()}\n"
              "Önce uyandıracağı tepkiyi seç, sonra 3 AYRI fikir düşün, en çok tartışma çıkaracak olanı yaz. Yalnız ürünü/adı/rakamı "
              "değişmiş eski fikir yeni fikir sayılmaz. KURALLAR: kanca en çok 7 kelime, iki seçenekli soru (evet/hayır değil); iki tarafa da "
              "adil ol, birini aşağılama; rakam, fiyat, istatistik, müşteri hikâyesi, kurum kuralı uydurma, hiç rakam yazma; 5 anlatım satırı "
              f"toplam en çok 58 kelime; konuşur gibi sade Türkçe, 'siz' dili. Yasak: {', '.join(marka['yasak_ifadeler'])}. "
              "ga ve gb yalnız GORSELLER listesinden, seçeneği gerçekten gösteren iki ayrı görsel. Yalnız JSON döndür.")
    istem = json.dumps({"ORNEK_BICIM": ornek, "GORSELLER": gorseller(kod), "KULLANILAN_KANCALAR": eski_kancalar[-40:],
                        "sinirlar": {"a,b": 16, "a_ekran,b_ekran": 62, "dugum": 62, "dugum_alt": 84}}, ensure_ascii=False)
    ek = ""
    for _ in range(3):
        v = llm.json_sor(sistem, istem + ek)
        if not isinstance(v, dict):
            return None
        f = {a: " ".join(str(v.get(a) or "").split()) for a in (*ALANLAR, "dugum_alt")}
        f["id"] = "yz-" + re.sub(r"[^a-z0-9]+", "-", f["kanca"].lower().translate(str.maketrans("çğıöşü", "cgiosu"))).strip("-")[:40]
        h = fikir_denetle(f, kod, marka)
        if not h and _benzer(f, [*b, *({"kanca": k, "a": "", "b": ""} for k in eski_kancalar)]):
            h = ["bu fikir daha önce kullanılan bir fikrin aynısı; konusu başka olsun"]
        if not h:
            return {**f, "_kaynak": v.get("_saglayici", "gemini")}
        log(f"taraf: yapay zekâ fikri geçmedi ({kod}): {h[:3]}")
        ek = "\n\nÖNCEKİ DENEMEN REDDEDİLDİ, düzelt:\n- " + "\n- ".join(h[:5])
    return None


def taraf(ctx: dict) -> dict | None:
    """Kaynak modüllerin FORMATLAR sözlüğündeki kurucu. Banka sırası = en güçlü fikir önce."""
    if not acik():
        return None
    m = ctx["marka"]
    kod = m["kod"]
    for f in banka(kod):
        if f"taraf:{f['id']}" in ctx["kullanilan"]:
            continue
        h = fikir_denetle(f, kod, m)
        if h:   # bankadaki bozuk kayıt günü düşürmesin
            log(f"taraf: {kod}/{f.get('id')} atlandı: {h}")
            continue
        return senaryo_kur(f, kod, m)
    from .ortak import gecmis
    eski = [f["kanca"] for f in banka(kod)] + [k.get("baslik") or k.get("konu") or "" for k in gecmis(kod) if k.get("format") == "taraf"]
    f = yeni_fikir(kod, m, eski)
    return senaryo_kur(f, kod, m, f.pop("_kaynak", "gemini")) if f else None
