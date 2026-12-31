"""Yeni yıl hikâyeleri 2027: tek seferlik. `kontrol` yalnız okur; `paylas` saati bekler, onaylı listeyi birer kez paylaşır.
Sonuç sonuc.json'a yazılır; orada kaydı olan hesap ikinci kez denenmez (belirsiz olanlar dahil)."""
import datetime as dt, json, os, sys, time
from pathlib import Path
from otopilot.instagram import Instagram, InstagramHatasi

SAAT = dt.datetime.fromisoformat("2026-12-31T20:00:00+03:00")
SON = dt.datetime.fromisoformat("2027-01-01T03:00:00+03:00")
SAYFA = {"site-mucidi": ("1375567352317461", "sitemucidi"), "markakarnem": ("1414375391764304", "markakarnem.com.tr"),
         "davetiyeler": ("1454073184459043", "davetiyeler.tr"), "sapanca-bungalov": ("1436390906229601", "sapancaguvenilirbungalov"),
         "dijital-cirak": ("1476239155572931", "dijitalciragim"), "muhit-sakarya": ("1395082450364223", "muhitsakarya"),
         "kartvizitci": ("1447799135087040", "kartvizitci.tr"), "siteci-abi": ("1529709613552826", "siteci.abi"),
         "cuzdan-hocasi": ("1443321028870812", "cuzdanhocasi")}
ONAYLI = ["site-mucidi", "markakarnem", "davetiyeler", "sapanca-bungalov", "dijital-cirak",
          "muhit-sakarya", "kartvizitci", "siteci-abi", "cuzdan-hocasi"]
KAYIT = Path("sonuc.json")


def log(m): print(m, flush=True)


def hesap(ad):
    sayfa, beklenen = SAYFA[ad]
    ig = Instagram("yok")
    h = ig._istek("GET", sayfa, fields="instagram_business_account{id,username}").get("instagram_business_account") or {}
    if h.get("username") != beklenen:
        raise InstagramHatasi(f"beklenen @{beklenen}, bulunan @{h.get('username')}")
    ig.kimlik = h["id"]
    return ig


def kontrol():
    hata = 0
    for ad in SAYFA:
        try:
            ig = hesap(ad); ig.yayin_izni()
            log(f"TAMAM {ad} @{SAYFA[ad][1]}")
        except Exception as e:  # noqa: BLE001
            log(f"SORUN {ad}: {str(e)[:200]}"); hata |= ad in ONAYLI
    for ad in ONAYLI:
        if not Path(f"video/{ad}.mp4").is_file():
            log(f"SORUN video yok: {ad}"); hata = 1
    return int(hata)


def paylas():
    while (k := (SAAT - dt.datetime.now(dt.timezone.utc)).total_seconds()) > 0:
        time.sleep(min(k, 300))
    if dt.datetime.now(dt.timezone.utc) > SON:
        log("süre geçti, paylaşılmadı"); return 1
    kayit = json.loads(KAYIT.read_text()) if KAYIT.exists() else {}
    for ad in ONAYLI:
        if ad in kayit:
            log(f"{ad}: kaydı var, atlandı"); continue
        for deneme in range(3):
            try:
                ig = hesap(ad); b = ig.hikaye(Path(f"video/{ad}.mp4"))
                kayit[ad] = {"durum": "yayinlandi", "id": b["id"], "link": b.get("permalink"), "zaman": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
                time.sleep(5)
                kayit[ad]["hesapta_goruldu"] = any(x.get("id") == b["id"] for x in ig._istek("GET", f"{ig.kimlik}/stories", fields="id").get("data", []))
                break
            except InstagramHatasi as e:
                if ad in kayit: break  # yayımlandı, yalnız doğrulama okunamadı
                log(f"{ad}: {str(e)[:250]}")  # yayından önce kesin hata: yeniden denenebilir
                time.sleep(60 * (deneme + 1))
            except Exception as e:  # noqa: BLE001  belirsiz: yayımlanmış olabilir, yeniden denenmez
                kayit.setdefault(ad, {"durum": "belirsiz", "hata": f"{type(e).__name__}: {str(e)[:200]}"}); break
        KAYIT.write_text(json.dumps(kayit, ensure_ascii=False, indent=1))
        log(f"SONUC {ad}: {kayit.get(ad, 'PAYLASILAMADI')}")
    return int(any(kayit.get(a, {}).get("durum") != "yayinlandi" for a in ONAYLI))


if __name__ == "__main__":
    sys.exit({"kontrol": kontrol, "paylas": paylas}[sys.argv[1]]())
