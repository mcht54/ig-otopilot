"""2026-12-25: Davetiyeler açılışı iki seçenekli soru + gerçek ürün fotoğrafı."""
import json
import random
from otopilot import beyin, film
from otopilot.kaynak import davetiyeler as dv


def _u(*adlar):
    return [{"ad": a} for a in adlar]


def test_ikili_kanca_urun_adlarindan():
    assert dv.ikili_kanca("Nişan davetiyesi", _u("Krem Zarf Oval Kesim", "Oval Zarf", "Kare Lacivert Zarf")) == "Nişan davetiyesi oval mi, kare mi?"
    assert dv.ikili_kanca("Nişan davetiyesi", _u("Siyah Zarf", "BORDO Kadife")) == "Nişan davetiyesi siyah mı, bordo mu?"
    assert dv.ikili_kanca("Şeffaf davetiye", _u("Şeffaf Kare Model-1", "Şeffaf Kare Model-2")) is None   # fark yoksa uydurulmaz


def test_hazir_kanca_oncelikli_ve_kapak():
    sen = {"sahneler": [{"tur": "kart", "tip": "kapak", "baslik": "Adet nasıl netleşir?", "kanca_yeni": "Davetiyede yedek şart mı, israf mı?"}]}
    m = {"kanca": "merak"}
    assert film.kanca_karari(sen, ["İşte davetiyeniz!"], m) == "Davetiyede yedek şart mı, israf mı?"
    film.kanca_uygula(sen, "Davetiyede yedek şart mı, israf mı?")
    assert film.kanca_karari(sen, ["Davetiyede yedek şart mı, israf mı?"], m) is None
    sen["sahneler"][0]["kanca_yeni"] = None   # hazır kanca yoksa eski davranış
    assert film.kanca_karari(sen, ["Davetiyede yedek şart mı, israf mı?"], m) is None


def test_siparis_kancalari_gecerli():
    for k in dv.SIPARIS_KANCA:
        assert film.kanca_metni(k) == k and not film.oyun_kancasi(k)


def test_plan_kancalari_okunur():
    for g, o in json.loads((dv.KOK / "durum/davetiyeler/plan.json").read_text()).items():
        k = o["senaryo"]["sahneler"][0].get("kanca_yeni")
        assert not k or film.kanca_metni(k) == k


def test_yedek_kapak_gercek_foto():
    m = beyin.marka("davetiyeler") if hasattr(beyin, "marka") else __import__("otopilot.ortak", fromlist=["marka"]).marka("davetiyeler")
    s = beyin.yedek_icerik("davetiyeler", m, {"rnd": random.Random(1), "tarih": "2026-12-25"})
    g = s["sahneler"][0]["gorsel"]
    assert g.startswith("yerel:") and (dv.KOK / g[6:]).exists()
