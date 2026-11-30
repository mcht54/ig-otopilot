"""Açılış (kanca) güvenliği — 2026-12-01.

Sorun: uzun başlıklar karakter sınırına `beyin._kisalt` ile "…" eklenerek kesiliyordu; MarkaKarnem'de ekranda
"…internette nasıl…" ve seste "…internette nasıl!" gibi yarım cümle çıktı. Eski plan metnine dönüldüğünde de bu kesik
cümle yayınlanabilir durumda kalıyordu.

Kural: ilk ekran yazısı ve ilk ses cümlesi asla kesik olmaz. Önce yalnız GÜVENLİ kurallarla tam cümle kurulur
(ad listesinden bir öğeyi çıkarmak, yan cümleyi atmak). Kurulamazsa üretim durur ve içerik incelemeye bırakılır.
"""
from __future__ import annotations

import re

KESIK = ("…", "...")
_COGUL = re.compile(r"(lar|ler|ları|leri|ları|lerı)$", re.I)


def kesik_mi(metin: str | None) -> bool:
    return bool(metin) and metin.strip().endswith(KESIK)


def _kelime(s: str) -> int:
    return len(s.split())


def tam_kisalt(metin: str, sinir: int) -> str | None:
    """Sınıra sığan TAM bir cümle döndürür; güvenli kural yoksa None (asla '…' ile kesmez)."""
    v = re.sub(r"\s+", " ", (metin or "").strip())
    if not v or kesik_mi(v):
        return None
    if len(v) <= sinir:
        return v
    son = v[-1] if v[-1] in "?!." else ""
    adaylar: list[str] = []
    # 1) parantez içini at
    p = re.sub(r"\s*\([^)]*\)", "", v).strip()
    if p != v:
        adaylar.append(p)
    # 2) ad listesi: "A-lar ve B-ler …" → "A-lar …" (iki öğe de çoğul ad; tek kelimelik ikinci öğe çıkarılır)
    k = v.split(" ")
    for i in range(1, len(k) - 2):
        if k[i] in ("ve", "ile", "veya") and _COGUL.search(k[i - 1]) and _COGUL.search(k[i + 1].strip(",")):
            adaylar.append(" ".join(k[:i] + k[i + 2:]))
            adaylar.append(" ".join(k[:i - 1] + [k[i + 1][:1].upper() + k[i + 1][1:]] + k[i + 2:]) if i == 1 else "")
    # 3) yan cümle: ilk ":" / " — " / " - " / ", " öncesi ya da sonrası (en az 3 kelime)
    for ayrac in (": ", " — ", " - ", ", "):
        if ayrac in v:
            sol, sag = v.split(ayrac, 1)
            for parca in (sol, sag):
                parca = parca.strip().rstrip(",;:")
                if _kelime(parca) >= 3:
                    if parca[-1] not in "?!.":
                        parca += son if son == "?" and ayrac != ", " else ""
                    adaylar.append(parca[:1].upper() + parca[1:])
    for a in adaylar:
        if a and len(a) <= sinir and _kelime(a) >= 3 and not kesik_mi(a):
            return a
    return None


class IncelemeGerekli(Exception):
    """Güvenli tam cümle kurulamadı: üretim durur, içerik incelemeye bırakılır."""


def acilis_onar(senaryo: dict, anlatim: list[str] | None, sinir: int) -> tuple[bool, str]:
    """Senaryodaki ilk sahne başlığı ve ilk anlatım cümlesi kesikse yerinde onarır.
    Dönüş: (degisti, not). Onarılamazsa IncelemeGerekli fırlar."""
    sahne = senaryo["sahneler"][0]
    baslik = (sahne.get("baslik") or "").strip()
    if not kesik_mi(baslik):
        if anlatim and kesik_mi(anlatim[0]):
            raise IncelemeGerekli(f"ilk ses cümlesi kesik: «{anlatim[0][:80]}»")
        return False, ""
    kok = baslik.rstrip("…").rstrip(".").strip()
    # Kesilmemiş hâli: senaryonun konusu bu kökle başlıyorsa o (ör. MarkaKarnem sayfa başlığı), yoksa yok
    tam = next((c for c in (senaryo.get("konu"), senaryo.get("tam_baslik")) if c and c.strip().startswith(kok)), None)
    yeni = tam_kisalt(tam, sinir) if tam else None
    if not yeni:
        raise IncelemeGerekli(f"açılış kesik («{baslik}») ve güvenli tam cümle kurulamadı")
    sahne["baslik"] = yeni
    if senaryo.get("hikaye", {}).get("baslik", "").strip() == baslik:
        senaryo["hikaye"]["baslik"] = yeni
    if anlatim:
        ilk = anlatim[0]
        if kok in ilk:
            anlatim[0] = re.sub(re.escape(kok) + r"[\s…!.?]*", yeni.rstrip() + " ", ilk, count=1).strip()
        elif kesik_mi(ilk) or " ".join(kok.split()[:3]).lower() in ilk.lower():
            raise IncelemeGerekli(f"ilk ses cümlesi kesik başlığı içeriyor ve onarılamadı: «{ilk[:80]}»")
    return True, f"kesik açılış onarıldı: «{baslik}» → «{yeni}»"
