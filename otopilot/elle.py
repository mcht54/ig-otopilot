"""Elle hazırlanmış tek videoyu markanın kendi hesaplarında paylaşır (elle.yml, yalnız elle tetiklenir).
Günlük plana ve gecmis.json'a dokunmaz. Aynı ad ikinci kez paylaşılmaz: elle/<ad>.json sonucu varsa durur."""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

from . import dagitim, platform_ayar
from .calistir import video_denetle
from .instagram import Instagram
from .ortak import log


def main() -> int:
    kod, ad = os.environ["MARKA"], os.environ["AD"]
    if not re.fullmatch(r"[a-z]+", kod) or not re.fullmatch(r"[a-z0-9-]+", ad):
        raise SystemExit("geçersiz marka/ad")
    metin, video, sonuc_yolu = Path(f"elle/{ad}.txt").read_text(encoding="utf-8").strip(), Path("elle.mp4"), Path(f"elle/{ad}.json")
    if sonuc_yolu.exists():
        raise SystemExit("bu içerik zaten paylaşılmış; ikinci kez paylaşılmaz")
    if h := video_denetle(video):
        raise SystemExit(f"video denetimi: {h}")
    ig, sonuc = Instagram(kod), {}

    def yaz():
        sonuc_yolu.write_text(json.dumps(sonuc, ensure_ascii=False, indent=1), encoding="utf-8")

    if not platform_ayar.acik(kod, "instagram"):
        sonuc["instagram"] = platform_ayar.NOT
    else:
        try:
            b = ig.reels(video, metin, kapak_ms=0)
            sonuc["instagram"] = b.get("permalink") or f"http-ig-medya:{b['id']}"
        except Exception as e:  # noqa: BLE001
            sonuc["instagram"] = f"HATA/BELIRSIZ: {type(e).__name__}: {str(e)[:250]}"
    yaz()
    sonuc.update(dagitim.dagit(kod, video, metin, re.findall(r"#\w+", metin)))
    yaz()
    for p, v in sonuc.items():
        log(f"SONUC {p}: {v}")
    return 0 if str(sonuc["instagram"]).startswith("http") else 1


if __name__ == "__main__":
    sys.exit(main())
