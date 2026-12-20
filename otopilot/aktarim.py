"""Instagram → Facebook sayfası aktarımı.

Kullanıcı isteği (2026-12-20): kaynak Instagram hesaplarında yeni bir paylaşım çıkınca aynı
video/görsel, hedef Facebook sayfalarına da otomatik paylaşılsın.

- Yalnız İLK ÇALIŞMADAN SONRAKİ paylaşımlar taşınır (eski arşiv basılmaz): durum dosyası
  ilk çalışmada başlangıç zamanını yazar.
- Her (hedef, medya) çifti bir kez denenir. Meta "yayımlandı mı" yanıtını vermezse
  yeniden denenmez (çift paylaşım riski) ve not düşülür.
- Hedef sayfaya erişim IG_TOKEN (IG-Otopilot sistem kullanıcısı) ile alınan sayfa anahtarıyla.

Ayarlar: aktarim/ayar.yaml   Durum: aktarim/durum.json
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

import requests
import yaml

GRAPH = "https://graph.facebook.com/v25.0"
KOK = Path(__file__).resolve().parent.parent / "aktarim"
AYAR = KOK / "ayar.yaml"
DURUM = KOK / "durum.json"
MEDYA_ALAN = "id,caption,media_type,media_product_type,media_url,permalink,timestamp,username,children{media_type,media_url}"
GECMIS_TUT = 400  # hedef başına saklanan son medya kimliği


def log(m: str) -> None:
    print(m, flush=True)


def _tok() -> str:
    t = os.environ.get("IG_TOKEN", "")
    if not t:
        sys.exit("IG_TOKEN yok")
    return t


def _get(yol: str, **p) -> dict:
    p.setdefault("access_token", _tok())
    r = requests.get(f"{GRAPH}/{yol}", params=p, timeout=60)
    j = r.json() if r.headers.get("content-type", "").startswith(("application/json", "text/javascript")) else {}
    if not r.ok:
        raise RuntimeError(f"GET {yol.split('?')[0]} {r.status_code}: {str(j.get('error', {}).get('message', r.text))[:200]}")
    return j


_sayfa_anahtar: dict[str, str] = {}


def sayfa_anahtari(sayfa: str) -> str:
    if sayfa not in _sayfa_anahtar:
        j = _get(sayfa, fields="access_token")
        if "access_token" not in j:
            raise RuntimeError(f"sayfa {sayfa}: anahtar yok (sistem kullanıcısı sayfaya atanmamış)")
        _sayfa_anahtar[sayfa] = j["access_token"]
    return _sayfa_anahtar[sayfa]


def ig_hesabi(kaynak: dict) -> tuple[str, str]:
    """Kaynak: {ig_id} ya da {sayfa} (sayfaya bağlı IG). Döner: (ig_id, kullanıcı adı)."""
    if kaynak.get("ig_id"):
        j = _get(str(kaynak["ig_id"]), fields="username")
        return str(kaynak["ig_id"]), j.get("username", "")
    j = _get(str(kaynak["sayfa"]), fields="instagram_business_account{id,username}")
    ig = j.get("instagram_business_account")
    if not ig:
        raise RuntimeError(f"sayfa {kaynak['sayfa']}: bağlı Instagram hesabı yok")
    return ig["id"], ig.get("username", "")


def son_medya(ig_id: str, adet: int = 12) -> list[dict]:
    return _get(f"{ig_id}/media", fields=MEDYA_ALAN, limit=adet).get("data", [])


# ---------------- yayınlama
class Belirsiz(Exception):
    """Yayımlanmış olabilir; yeniden denenmez."""


def _indir(url: str, uzanti: str) -> Path:
    r = requests.get(url, timeout=300, stream=True)
    r.raise_for_status()
    f = Path(tempfile.mkstemp(suffix=uzanti)[1])
    with f.open("wb") as h:
        for p in r.iter_content(1 << 20):
            h.write(p)
    return f


def _video_reels(sayfa: str, t: str, dosya: Path, metin: str) -> str:
    r = requests.post(f"{GRAPH}/{sayfa}/video_reels", data={"upload_phase": "start", "access_token": t}, timeout=60)
    if not r.ok:
        raise RuntimeError(f"reels başlat {r.status_code}: {r.text[:200]}")
    vid = r.json()["video_id"]
    veri = dosya.read_bytes()
    u = requests.post(f"https://rupload.facebook.com/video-upload/v25.0/{vid}", data=veri, timeout=900,
                      headers={"Authorization": f"OAuth {t}", "offset": "0", "file_size": str(len(veri))})
    if not u.ok:
        raise RuntimeError(f"reels yükle {u.status_code}: {u.text[:200]}")
    try:
        s = requests.post(f"{GRAPH}/{sayfa}/video_reels", timeout=90, data={
            "upload_phase": "finish", "video_id": vid, "video_state": "PUBLISHED", "description": metin, "access_token": t})
    except requests.RequestException as e:
        raise Belirsiz(f"reels finish yanıtı yok ({type(e).__name__}) video {vid}") from e
    if not s.ok:
        raise RuntimeError(f"reels finish {s.status_code}: {s.text[:200]}")
    if s.json().get("success") is not True:
        raise Belirsiz(f"reels finish belirsiz: {s.text[:200]}")
    return vid


def _video_feed(sayfa: str, t: str, dosya: Path, metin: str) -> str:
    """Kare/yatay videolar Reels kuralına uymayabilir: normal sayfa videosu."""
    with dosya.open("rb") as h:
        try:
            r = requests.post(f"https://graph-video.facebook.com/v25.0/{sayfa}/videos", timeout=900,
                              data={"description": metin, "access_token": t}, files={"source": h})
        except requests.RequestException as e:
            raise Belirsiz(f"video yanıtı yok ({type(e).__name__})") from e
    if not r.ok:
        raise RuntimeError(f"video {r.status_code}: {r.text[:200]}")
    return r.json().get("id", "")


def _foto(sayfa: str, t: str, url: str, metin: str | None, yayin: bool) -> str:
    d = {"url": url, "access_token": t, "published": "true" if yayin else "false"}
    if metin is not None:
        d["caption"] = metin
    try:
        r = requests.post(f"{GRAPH}/{sayfa}/photos", data=d, timeout=120)
    except requests.RequestException as e:
        if yayin:
            raise Belirsiz(f"foto yanıtı yok ({type(e).__name__})") from e
        raise
    if not r.ok:
        raise RuntimeError(f"foto {r.status_code}: {r.text[:200]}")
    return r.json().get("post_id") or r.json().get("id", "")


def _album(sayfa: str, t: str, urller: list[str], metin: str) -> str:
    ids = [_foto(sayfa, t, u, None, False) for u in urller[:10]]
    d = {"message": metin, "access_token": t}
    for i, x in enumerate(ids):
        d[f"attached_media[{i}]"] = json.dumps({"media_fbid": x})
    try:
        r = requests.post(f"{GRAPH}/{sayfa}/feed", data=d, timeout=120)
    except requests.RequestException as e:
        raise Belirsiz(f"albüm yanıtı yok ({type(e).__name__})") from e
    if not r.ok:
        raise RuntimeError(f"albüm {r.status_code}: {r.text[:200]}")
    return r.json().get("id", "")


def metin_yap(m: dict, kaynak_adi: str, imza: bool) -> str:
    c = (m.get("caption") or "").strip()
    if imza and kaynak_adi:
        c = (c + "\n\n" if c else "") + f"📷 Instagram: @{kaynak_adi}"
    return c[:5000]


def yayinla(sayfa: str, m: dict, metin: str) -> str:
    t = sayfa_anahtari(sayfa)
    tur = m.get("media_type")
    if tur == "VIDEO":
        if not m.get("media_url"):
            raise RuntimeError("video adresi yok (telifli müzik olabilir)")
        f = _indir(m["media_url"], ".mp4")
        try:
            try:
                return "reel:" + _video_reels(sayfa, t, f, metin)
            except RuntimeError as e:  # Reels kuralına uymayan (yatay/uzun) video
                log(f"  reels olmadı, normal video deneniyor: {e}")
                return "video:" + _video_feed(sayfa, t, f, metin)
        finally:
            f.unlink(missing_ok=True)
    if tur == "IMAGE":
        return "foto:" + _foto(sayfa, t, m["media_url"], metin, True)
    if tur == "CAROUSEL_ALBUM":
        cocuk = (m.get("children") or {}).get("data", [])
        gorsel = [c["media_url"] for c in cocuk if c.get("media_type") == "IMAGE" and c.get("media_url")]
        if not gorsel:
            video = next((c for c in cocuk if c.get("media_type") == "VIDEO" and c.get("media_url")), None)
            if not video:
                raise RuntimeError("albümde paylaşılabilir öğe yok")
            return yayinla(sayfa, {**video, "media_type": "VIDEO"}, metin)
        return "albüm:" + _album(sayfa, t, gorsel, metin)
    raise RuntimeError(f"desteklenmeyen tür {tur}")


# ---------------- ana akış
def durum_oku() -> dict:
    if DURUM.exists():
        return json.loads(DURUM.read_text(encoding="utf-8"))
    return {}


def durum_yaz(d: dict) -> None:
    DURUM.write_text(json.dumps(d, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def calistir(kuru: bool = False) -> int:
    ayar = yaml.safe_load(AYAR.read_text(encoding="utf-8"))
    d = durum_oku()
    simdi = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+0000")
    yeni_is = 0
    hata_say = 0
    for hedef in ayar["hedefler"]:
        ad, sayfa = hedef["ad"], str(hedef["sayfa"])
        hd = d.setdefault(ad, {"baslangic": simdi, "giden": {}})
        giden: dict = hd["giden"]
        try:
            sayfa_anahtari(sayfa)
        except Exception as e:
            log(f"[{ad}] HEDEF ERİŞİLEMİYOR: {e}")
            hata_say += 1
            continue
        for kaynak in hedef["kaynaklar"]:
            try:
                ig, kadi = ig_hesabi(kaynak)
                medya = son_medya(ig)
            except Exception as e:
                log(f"[{ad}] kaynak {kaynak} okunamadı: {e}")
                hata_say += 1
                continue
            for m in sorted(medya, key=lambda x: x["timestamp"]):
                onceki = giden.get(m["id"])
                if m["timestamp"] <= hd["baslangic"] or (onceki and "z" in onceki):
                    continue
                metin = metin_yap(m, kadi, hedef.get("imza", False))
                log(f"[{ad}] @{kadi} {m['media_type']} {m['timestamp']} → sayfa {sayfa}")
                if kuru:
                    continue
                try:
                    sonuc = yayinla(sayfa, m, metin)
                    giden[m["id"]] = {"z": simdi, "k": kadi, "s": sonuc}
                    log(f"  ✓ {sonuc}")
                except Belirsiz as e:
                    giden[m["id"]] = {"z": simdi, "k": kadi, "belirsiz": str(e)[:200]}
                    log(f"  ? belirsiz, yeniden denenmeyecek: {e}")
                except Exception as e:
                    n = (onceki or {}).get("deneme", 0) + 1
                    # Açık hata (yayımlanmadı): sonraki turlarda en fazla 3 kez denenir
                    giden[m["id"]] = ({"z": simdi, "k": kadi, "hata": str(e)[:200]} if n >= 3
                                      else {"deneme": n, "k": kadi, "son_hata": str(e)[:200]})
                    log(f"  ✗ ({n}/3) {e}")
                    hata_say += 1
                yeni_is += 1
                time.sleep(5)
        if len(giden) > GECMIS_TUT:
            for k in sorted(giden, key=lambda k: giden[k].get("z", ""))[: len(giden) - GECMIS_TUT]:
                giden.pop(k)
    if not kuru:
        durum_yaz(d)
    log(f"bitti: {yeni_is} iş, {hata_say} hata")
    return 0


def kesif() -> None:
    """Anahtarın gördüğü sayfalar ve bağlı Instagram hesapları (kimlik + ad, gizli değer yok)."""
    j = _get("me/accounts", fields="id,name,tasks,instagram_business_account{id,username}", limit=100)
    for p in j.get("data", []):
        ig = p.get("instagram_business_account") or {}
        log(f"{p['id']} | {p['name']} | IG: {ig.get('username', '-')} {ig.get('id', '')} | {','.join(p.get('tasks', []))}")


if __name__ == "__main__":
    k = sys.argv[1] if len(sys.argv) > 1 else "calistir"
    if k == "kesif":
        kesif()
    else:
        sys.exit(calistir(kuru=(k == "kuru")))
