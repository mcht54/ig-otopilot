"""Davetiyeler.TR içerik formatları — gerçek ürün fotoğrafları, gerçek dijital davetiye animasyonları."""
from __future__ import annotations

import re

import datetime as _dt
import json
import subprocess
from pathlib import Path

import requests

from ..ortak import KOK, log
from . import getir, iddia_temizle, temiz

SITE = "https://www.davetiyeler.tr"
API = f"{SITE}/wp-json/wc/store/v1"

# ---- Site erişilemezken önbellek (2026-12-10) ----
# davetiyeler.tr (Güzel Hosting) GitHub Actions adreslerinden çoğu gün "Network is unreachable" veriyor; o günler tüm
# formatlar düşüp yalnız yazılı "yedek" video çıkıyordu (28.11–14.12 arası 11 gün). Site okunabildiği her çalışmada katalog
# ve seçilen ürün görselleri durum/davetiyeler-katalog'a yazılır (iş akışları durum/'u commit'ler); okunamazsa oradan kurulur.
# Görseller "yerel:<KOK'a göre yol>" olarak saklanır; film.kart_klip çizimde dosya adresine çevirir.
ONB = KOK / "durum" / "davetiyeler-katalog"
_KATALOG = ONB / "katalog.json"
_durum = {"canli": None}   # None: henüz denenmedi, True: site okunuyor, False: bu çalışmada erişilemiyor
ERISIM_HATASI = (requests.ConnectionError, requests.Timeout)


def _onb_oku() -> dict:
    try:
        return json.loads(_KATALOG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _onb_yaz(anahtar: str, deger) -> None:
    d = _onb_oku()
    d[anahtar] = deger
    d["guncelleme"] = _dt.datetime.now().isoformat(timespec="seconds")
    ONB.mkdir(parents=True, exist_ok=True)
    _KATALOG.write_text(json.dumps(d, ensure_ascii=False, indent=0), encoding="utf-8")


def _canli_al(anahtar: str, fn):
    """Önce siteden okur (başarıda önbelleğe yazar); site erişilemiyorsa önbellekteki son değeri döndürür (yoksa None)."""
    if _durum["canli"] is not False:
        try:
            v = fn()
            _durum["canli"] = True
            _onb_yaz(anahtar, v)
            return v
        except ERISIM_HATASI as e:
            _durum["canli"] = False
            log(f"davetiyeler: siteye erişilemiyor ({type(e).__name__}); önbellekten kuruluyor")
    return _onb_oku().get(anahtar)


def site_erisilebilir() -> bool:
    return _durum["canli"] is not False


def _yerel_yol(urun_id) -> Path:
    return ONB / "img" / f"{urun_id}.jpg"


def gorsel_hazirla(u: dict) -> str | None:
    """Ürün görselini önbelleğe alır (900 px JPEG) ve 'yerel:' adresini döndürür; alınamıyorsa None."""
    yol = _yerel_yol(u["id"])
    if not yol.exists() and site_erisilebilir():
        try:
            veri = getir(u["gorsel"], timeout=(8, 30)).content
            yol.parent.mkdir(parents=True, exist_ok=True)
            ham = yol.with_suffix(".ham")
            ham.write_bytes(veri)
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(ham), "-vf", "scale='min(900,iw)':-2", "-q:v", "4", str(yol)], check=True)
            ham.unlink(missing_ok=True)
        except ERISIM_HATASI:
            _durum["canli"] = False
        except Exception as e:  # noqa: BLE001 — bozuk görsel: bu ürün atlanır
            log(f"davetiyeler: görsel alınamadı {u['id']}: {type(e).__name__}")
    return f"yerel:{yol.relative_to(KOK).as_posix()}" if yol.exists() else None


def gorselli(urunler_: list[dict], adet: int) -> list[dict]:
    """Görseli hazır (önbellekte ya da indirilebilen) ilk `adet` ürünü, gorsel alanı yerel adresle döndürür."""
    sec = []
    for u in urunler_:
        g = gorsel_hazirla(u)
        if g:
            sec.append({**u, "gorsel": g})
        if len(sec) == adet:
            break
    return sec

# Ay → öne çıkacak kategoriler (sezon mantığı: kış nişan/nikah planı, bahar-yaz düğün/kına, yaz sünnet)
SEZON = {
    1: ["nisan-davetiyeleri", "nikah-davetiyeleri", "luks-davetiyeler"],
    2: ["nisan-davetiyeleri", "dugun-davetiyesi", "seffaf-davetiyeler"],
    3: ["dugun-davetiyesi", "kina-davetiyeleri", "muhurlu-davetiyeler"],
    4: ["dugun-davetiyesi", "kina-davetiyeleri", "yeni-sezon-davetiyeler"],
    5: ["dugun-davetiyesi", "sunnet-davetiyeleri", "kina-davetiyeleri"],
    6: ["sunnet-davetiyeleri", "dugun-davetiyesi", "kina-davetiyeleri"],
    7: ["sunnet-davetiyeleri", "dugun-davetiyesi", "seffaf-davetiyeler"],
    8: ["dugun-davetiyesi", "kina-davetiyeleri", "sunnet-davetiyeleri"],
    9: ["dugun-davetiyesi", "nisan-davetiyeleri", "luks-davetiyeler"],
    10: ["nikah-davetiyeleri", "nisan-davetiyeleri", "kare-davetiyeler"],
    11: ["nikah-davetiyeleri", "minimal-nikah-davetiyesi", "luks-nikah-davetiyesi"],
    12: ["nikah-davetiyeleri", "nisan-davetiyeleri", "yeni-sezon-davetiyeler"],
}

KATEGORI_AD = {
    "dugun-davetiyesi": "Düğün davetiyesi", "nisan-davetiyeleri": "Nişan davetiyesi", "nikah-davetiyeleri": "Nikah davetiyesi",
    "kina-davetiyeleri": "Kına davetiyesi", "sunnet-davetiyeleri": "Sünnet davetiyesi", "luks-davetiyeler": "Lüks davetiye",
    "seffaf-davetiyeler": "Şeffaf davetiye", "muhurlu-davetiyeler": "Mühürlü davetiye", "kare-davetiyeler": "Kare davetiye",
    "yeni-sezon-davetiyeler": "Yeni sezon davetiye", "minimal-nikah-davetiyesi": "Minimal nikah davetiyesi",
    "luks-nikah-davetiyesi": "Lüks nikah davetiyesi", "kampanyali-davetiyeler": "Kampanyalı davetiye",
}


def kategoriler() -> dict[str, dict]:
    def canli():
        return {c["slug"]: {"id": c["id"], "name": c["name"], "count": c["count"], "slug": c["slug"]}
                for c in getir(f"{API}/products/categories", params={"per_page": 100}, timeout=(8, 30)).json()}
    v = _canli_al("kategoriler", canli)
    if not v:
        raise RuntimeError("davetiyeler: kategoriler okunamadı ve önbellek boş")
    return v


def urunler(kategori_id: int, adet: int = 40, sayfa: int = 1) -> list[dict]:
    v = _canli_al(f"urunler:{kategori_id}:{adet}:{sayfa}", lambda: _urunler_canli(kategori_id, adet, sayfa))
    if v is None:  # önbellekte bu sayfa yoksa aynı kategorinin önbellekteki tüm ürünleri
        gorulen, v = set(), []
        for k, liste in _onb_oku().items():
            if k.startswith(f"urunler:{kategori_id}:"):
                for u in liste:
                    if u["id"] not in gorulen:
                        gorulen.add(u["id"])
                        v.append(u)
    return v


def _urunler_canli(kategori_id: int, adet: int, sayfa: int) -> list[dict]:
    veri = getir(f"{API}/products", params={"category": kategori_id, "per_page": adet, "page": sayfa, "orderby": "date"}, timeout=(8, 30)).json()
    sonuc = []
    for p in veri:
        if not p.get("images"):
            continue
        kod = re.search(r"Stok kodu:?\s*([A-Z0-9-]{4,})", temiz(p.get("description", "")))
        sonuc.append({
            "id": p["id"], "ad": temiz(p["name"]), "url": p["permalink"], "gorsel": p["images"][0]["src"],
            "kisa": temiz(p.get("short_description", ""))[:300], "kod": p.get("sku") or (kod.group(1) if kod else ""),
            "fiyat": int(p["prices"]["price"]) / 100 if p["prices"].get("price") else 0,
        })
    return sonuc


def kisa_ad(ad: str, en_fazla: int = 28) -> str:
    ad = re.sub(r"\s*[–-]\s*\d+\s*$", "", ad)
    ad = re.sub(r"\s*\b[Dd]avetiye(si|leri|ler)?\b", "", ad)
    ad = re.sub(r"\s{2,}", " ", ad).strip(" –-")
    return ad if len(ad) <= en_fazla else ad[: en_fazla - 1].rsplit(" ", 1)[0] + "…"


def _kategori_sec(ctx) -> tuple[str, dict]:
    kats = kategoriler()
    ay = ctx["simdi"].month
    secenek = [s for s in SEZON[ay] if s in kats]
    # aynı kategori 2 hafta içinde tekrar etmesin
    taze = [s for s in secenek if not any(k.startswith(f"kategori:{s}:") for k in ctx["kullanilan_yakin"])] or secenek
    slug = ctx["rnd"].choice(taze)
    return slug, kats[slug]


# 2026-12-25 ölçüm (27 video, ilk 3 sn'de geçme): en az geçilenler gerçek ürün fotoğrafı + iki seçenekli soru ("bordo mu,
# siyah mı?" %72), en çok geçilenler "nasıl hazırlanır / 3 adımda" açılışları (%91-94). Örnek az; eğilim olarak uygulanır.
# "kanca_yeni" yayın anında film.kanca_karari ile hem ekrana hem ilk sesli cümleye yazılır; ses üretilemezse eski kanca kalır.
# "krem/beyaz" yok: ürün adında krem yazarken fotoğraf koyu renk çıkabiliyor (30 Aralık kapağında görüldü)
RENKLER = ["lacivert", "siyah", "bordo", "yeşil", "mavi", "pembe", "kahverengi", "kraft", "gri", "lila", "mor", "kırmızı"]
STILLER = ["şeffaf", "mühürlü", "yaldızlı", "çiçekli", "oval", "kare", "minimal", "kadife", "varaklı"]
SIPARIS_KANCA = ["Davetiye kişi başı mı, hane başı mı basılır?", "Davetiyede yedek şart mı, israf mı?",
                 "100 kişiye 100 davetiye mi lazım?", "Davetiye baskıdan önce onaya geliyor mu?"]


def soru_eki(kelime: str) -> str:
    """Ünlü uyumuna göre mı/mi/mu/mü."""
    if kelime.lower().endswith("oval"):   # ince l: "oval mi"
        return "mi"
    unlu = [h for h in kelime.lower() if h in "aıoueiöü"]
    return {"a": "mı", "ı": "mı", "e": "mi", "i": "mi", "o": "mu", "u": "mu", "ö": "mü", "ü": "mü"}[unlu[-1]] if unlu else "mı"


def ikili_kanca(tur: str, sec: list[dict]) -> str | None:
    """Kapaktaki modelle diğerlerinden birinin GERÇEK adındaki farktan iki seçenekli kanca: 'Nişan davetiyesi oval mi,
    kare mi?'. Adlarda ayırt edici renk/stil yoksa None (uydurulmaz)."""
    adlar = [set(re.findall(r"\w+", u["ad"].replace("İ", "i").replace("I", "ı").lower())) for u in sec]
    for liste in (STILLER, RENKLER):
        for a in liste:
            if a not in adlar[0] or a in tur.lower():
                continue
            for diger in adlar[1:]:
                for b in liste:
                    if b != a and b in diger and a not in diger and b not in adlar[0] and b not in tur.lower():
                        return f"{tur} {a} {soru_eki(a)}, {b} {soru_eki(b)}?"
    return None


def model_vitrin(ctx) -> dict | None:
    slug, kat = _kategori_sec(ctx)
    havuz = urunler(kat["id"], 60, sayfa=ctx["rnd"].randint(1, max(1, min(5, kat["count"] // 60))))
    havuz = [u for u in havuz if f"urun:{u['id']}" not in ctx["kullanilan"]] or havuz
    ctx["rnd"].shuffle(havuz)
    sec = gorselli(havuz, 4)
    if len(sec) < 4:
        return None
    tur = KATEGORI_AD.get(slug, kat["name"])
    kanca = ikili_kanca(tur, sec)
    return {
        "anahtar": f"kategori:{slug}:{ctx['tarih']}",
        "ek_anahtarlar": [f"urun:{u['id']}" for u in sec],
        "konu": f"{tur} modelleri",
        "anahtar_kelime": f"{tur.lower()} modelleri",
        "olgular": [f"Kategori: {kat['name']} ({kat['count']} model)", *[f"Model {i+1}: {u['ad']} — {u['kisa'][:140]}" for i, u in enumerate(sec)],
                    "Basılı davetiyede fiyat teklif usulüdür; adet 100-1000 arası seçilir.",
                    "Basılı davetiye alana ₺650+KDV değerinde dijital davetiye hediye (sitede yazıyor)."],
        "sahneler": [
            # 2026-12-10: kapaktaki model "No. 1" olarak işaretli; 2-3-4 tam adlarıyla gelir → "4 model" vaadi karşılanır
            {"tur": "kart", "tip": "kapak", "sure": 2.8, "gorsel": sec[0]["gorsel"], "foto_not": f"No. 1 · {kisa_ad(sec[0]['ad'], 46)}",
             "etiket": tur, "baslik": kanca or "Bu 4 modelden hangisi sizin?", "kanca_yeni": kanca,
             "alt": "Favorinizin numarasını yoruma yazın"},
            {"tur": "kart", "tip": "urun", "sure": 2.4, "no": 2, "gorsel": sec[1]["gorsel"], "etiket": "No. 2", "baslik": kisa_ad(sec[1]["ad"], 62)},
            {"tur": "kart", "tip": "urun", "sure": 2.4, "no": 3, "gorsel": sec[2]["gorsel"], "etiket": "No. 3", "baslik": kisa_ad(sec[2]["ad"], 62)},
            {"tur": "kart", "tip": "urun", "sure": 2.4, "no": 4, "gorsel": sec[3]["gorsel"], "etiket": "No. 4", "baslik": kisa_ad(sec[3]["ad"], 62)},
            {"tur": "kart", "tip": "izgara", "sure": 4.0, "zemin": sec[3]["gorsel"], "gorseller": [u["gorsel"] for u in sec],
             "yazilar": [kisa_ad(u["ad"]) for u in sec], "baslik": "Hangisi sizin tarzınız?", "alt": "Yoruma numarasını yazın"},
            {"tur": "kart", "tip": "cta", "sure": 3.2, "baslik": f"{kat['count']} {tur.lower()} modeli", "alt": "Basılı davetiyeye dijital davetiye hediye"},
        ],
        "hikaye": {"gorsel": sec[0]["gorsel"], "etiket": "Yeni modeller", "baslik": f"{tur} arayanlara 4 öneri", "alt": "Hangisini seçerdiniz?"},
    }


def dijital_modeller() -> list[dict]:
    t = getir(f"{SITE}/urun/dijital-davetiye-paketi/").text
    sluglar = list(dict.fromkeys(re.findall(r"/d/(ornek-[a-z0-9-]+)/", t)))
    return [{"slug": s, "url": f"{SITE}/d/{s}/", "ad": s.removeprefix("ornek-").removeprefix("k-").replace("-", " ").title()} for s in sluglar]


def dijital_davetiye(ctx) -> dict | None:
    kategoriler()  # erişim yoklaması (önbelleği de tazeler)
    if not site_erisilebilir():
        return None  # bu format canlı davetiye sayfasını kaydeder; site erişilemezken kurulmaz
    modeller = dijital_modeller()
    kalan = [m for m in modeller if f"dijital:{m['slug']}" not in ctx["kullanilan"]] or modeller
    if not kalan:
        return None
    m = ctx["rnd"].choice(kalan)
    urun = getir(f"{API}/products", params={"slug": "dijital-davetiye-paketi"}).json()
    fiyat = int(urun[0]["prices"]["price"]) / 100 if urun else 0
    ozellik = temiz(urun[0]["short_description"]) if urun else "Animasyonlu açılışlı, LCV'li, geri sayımlı ve haritalı dijital davetiye."
    sunnet = "sunnet" in m["slug"]
    # 2026-12-24: açılış sürprizi videonun merakıdır; kanca sürprizi sorar, baştan göstermez (kazı-kazan kalp → kazıma sorusu)
    try:
        kazima = "data-dd-kazi" in getir(m["url"]).text
    except Exception:  # noqa: BLE001
        kazima = False
    kanca = "Kalbi kazıyınca ne çıkıyor?" if kazima else "Bu davetiye açılınca ne çıkıyor?"
    return {
        "anahtar": f"dijital:{m['slug']}",
        "konu": f"Dijital davetiye modeli: {m['ad']}",
        "anahtar_kelime": "dijital davetiye",
        "olgular": [f"Model: {m['ad']} ({'sünnet' if sunnet else 'düğün/nişan/kına'})", f"Ürün açıklaması: {ozellik}",
                    f"Fiyat: ₺{fiyat:,.0f}".replace(",", ".") + " (sitedeki fiyat)" if fiyat else "Fiyat sitede",
                    "Oluşturma 4 adım: model seç, bilgiler, müzik ve fotoğraf, katılım (LCV) ve kaydet.",
                    "Davetiye tek bağlantıyla WhatsApp'tan paylaşılır; misafir LCV ile katılımını bildirir.",
                    f"Canlı örnek: {m['url']}"],
        "sahneler": [
            {"tur": "sayfa", "url": m["url"], "sure": 8.5, "ust_yazi": kanca,
             "eylemler": [{"t": 1.6, "tikla": "davetiyeyi aç"}, {"t": 4.8, "ust_yazi": "Animasyonlu açılış + müzik"}]},
            {"tur": "sayfa", "url": m["url"], "sure": 6.5, "once_tikla": ["atla"], "once_js": ["document.querySelectorAll('.__ust').forEach(e=>e.remove())"],
             "kaydir": True, "kaydir_px": 2400, "kaydir_bas": 0.4, "ust_yazi": "Geri sayım, harita, LCV tek linkte"},
            {"tur": "kart", "tip": "liste", "sure": 5.0, "etiket": "4 adımda hazır", "baslik": "Dijital davetiye nasıl oluşturulur?",
             "maddeler": ["Modelinizi seçin", "İsim, tarih ve mekânı yazın", "Müzik ve fotoğraf ekleyin", "Linki WhatsApp'tan gönderin"]},
            {"tur": "kart", "tip": "cta", "sure": 3.2, "baslik": "Kâğıt yok, kargo yok, bekleme yok", "alt": f"Dijital davetiye ₺{fiyat:,.0f}".replace(",", ".") if fiyat else "Hemen oluşturun"},
        ],
        "hikaye": {"gorsel": None, "kayit_url": m["url"], "etiket": "Dijital davetiye", "baslik": "Davetiyeniz telefonda böyle açılsın", "alt": "Modeli profildeki linkte"},
    }


def siparis_nasil(ctx) -> dict | None:
    kats = kategoriler()
    slug, kat = _kategori_sec(ctx)
    havuz = urunler(kat["id"], 30)
    ctx["rnd"].shuffle(havuz)
    sec = gorselli(havuz, 1)
    if not sec:
        return None
    u = sec[0]
    kanca = SIPARIS_KANCA[ctx["simdi"].toordinal() % len(SIPARIS_KANCA)]
    hafta = ctx["simdi"].isocalendar().week
    return {
        "anahtar": f"siparis:{hafta}",
        "konu": "Basılı davetiye nasıl sipariş edilir",
        "anahtar_kelime": "davetiye siparişi",
        "olgular": ["Adet seçilir: 100, 200, 300, 400, 500, 600, 700, 800 veya 1000. Hane başına bir adet + birkaç yedek önerilir.",
                    "Sipariş formuna isimler, tarih, saat ve mekân yazılır.", "Fiyat için teklif istenir; baskı öncesi metin ve yazım kontrolü WhatsApp'tan yapılır.",
                    "Basılı davetiye alana ₺650+KDV değerinde dijital davetiye hediye; kod sipariş onayında e-postaya gelir.",
                    f"Örnek model: {u['ad']}"],
        "sahneler": [
            {"tur": "kart", "tip": "kapak", "sure": 2.8, "gorsel": u["gorsel"], "etiket": "Sipariş rehberi", "baslik": kanca, "kanca_yeni": kanca, "alt": "Doğru adet ve yazım kontrolü"},
            {"tur": "kart", "tip": "urun", "sure": 3.0, "no": 1, "gorsel": u["gorsel"], "etiket": "1. adım", "baslik": "Modeli seçin, adedi belirleyin"},
            {"tur": "kart", "tip": "liste", "sure": 5.4, "gorsel": u["gorsel"], "etiket": "Adım adım", "baslik": "Sonrası çok kolay",
             "maddeler": ["İsim, tarih, saat ve mekânı yazın", "Teklifinizi alın", "Yazım kontrolü WhatsApp'tan, sonra baskı"]},
            {"tur": "kart", "tip": "rakam", "sure": 3.6, "gorsel": u["gorsel"], "etiket": "İpucu", "rakam": "+%10", "baslik": "Hane sayısına yedek ekleyin", "alt": "Son dakika davetlileri unutulmasın"},
            {"tur": "kart", "tip": "cta", "sure": 3.2, "baslik": "Dijital davetiye de hediye", "alt": "Basılı davetiye siparişine ₺650 değerinde"},
        ],
        "hikaye": {"gorsel": u["gorsel"], "etiket": "Sipariş ipucu", "baslik": "Kaç davetiye bastırmalı?", "alt": "Hane sayısı + %10 yedek"},
    }


def hediye_suruyor() -> bool:
    """'Basılı davetiyeye ₺650 dijital davetiye hediye' kampanyası anasayfada hâlâ yazıyor mu? Site erişilemezse son
    okunan değer (önbellek) kullanılır; hiç okunmadıysa False (doğrulanamayan iddia videoya girmez)."""
    def canli():
        t = temiz(getir(f"{SITE}/", timeout=(8, 30)).text)
        return bool(re.search(r"650", t) and re.search(r"hediye", t, re.I))
    return bool(_canli_al("hediye", canli))


def kampanya(ctx) -> dict | None:
    if not hediye_suruyor():
        return None
    kats = kategoriler()
    kat = kats.get("kampanyali-davetiyeler")
    if not kat:
        return None
    havuz = urunler(kat["id"], 30)
    havuz = [u for u in havuz if f"urun:{u['id']}" not in ctx["kullanilan"]] or havuz
    ctx["rnd"].shuffle(havuz)
    sec = gorselli(havuz, 4)
    if len(sec) < 3:
        return None
    hafta = ctx["simdi"].isocalendar().week
    return {
        "anahtar": f"kampanya:{hafta}",
        "ek_anahtarlar": [f"urun:{u['id']}" for u in sec],
        "konu": "Kampanyalı davetiyeler + dijital davetiye hediye",
        "anahtar_kelime": "kampanyalı davetiye",
        "olgular": [f"Kampanyalı davetiyeler kategorisinde {kat['count']} model var.",
                    "Basılı davetiye alana ₺650+KDV değerinde dijital davetiye hediye; kod sipariş onayında e-postaya gelir.",
                    *[f"{u['ad']}: {u['kisa'][:120]}" for u in sec]],
        "sahneler": [
            {"tur": "kart", "tip": "kapak", "sure": 2.8, "gorsel": sec[0]["gorsel"], "etiket": "Kampanya", "baslik": "Basılı davetiyeye dijital davetiye hediye", "alt": "₺650 değerinde, sipariş onayında"},
            {"tur": "kart", "tip": "izgara", "sure": 4.2, "zemin": sec[1]["gorsel"], "gorseller": [u["gorsel"] for u in sec], "yazilar": [kisa_ad(u["ad"]) for u in sec],
             "baslik": "Kampanyalı modellerden", "alt": "Hepsi profildeki linkte"},
            {"tur": "kart", "tip": "liste", "sure": 4.6, "gorsel": sec[2]["gorsel"], "etiket": "Nasıl alırım?", "baslik": "Hediye dijital davetiye",
             "maddeler": ["Basılı davetiyenizi sipariş edin", "Kodunuz e-postanıza gelsin", "Dijital modelinizi seçip paylaşın"]},
            {"tur": "kart", "tip": "cta", "sure": 3.2, "baslik": "İki davetiye, tek sipariş", "alt": "Kampanyalı modeller sitede"},
        ],
        "hikaye": {"gorsel": sec[0]["gorsel"], "etiket": "Kampanya", "baslik": "Dijital davetiye hediye", "alt": "Basılı davetiye siparişine özel"},
    }


def _hediye_kontrollu(f):
    def sar(ctx):
        s = f(ctx)
        return s if hediye_suruyor() else iddia_temizle(s, r"hediye|650\+KDV|650 değerinde", "Tüm modeller sitede")
    return sar


FORMATLAR = {"model_vitrin": _hediye_kontrollu(model_vitrin), "dijital_davetiye": _hediye_kontrollu(dijital_davetiye),
             "siparis_nasil": _hediye_kontrollu(siparis_nasil), "kampanya": kampanya}
