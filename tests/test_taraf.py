"""Taraf videosu (2026-12-26): banka denetimi, sabit metin, gün seçimi, plan yenileme."""
import datetime as dt
import random

import pytest

from otopilot import beyin, llm, plan, ses, taraf
from otopilot.film import kanca_karari
from otopilot.ortak import marka

KODLAR = ("davetiyeler", "sgb", "sitemucidi", "markakarnem")


def _ctx(kod, kullanilan=()):
    return {"marka": beyin.guncel_marka(kod) if kod != "sgb" else marka(kod), "kullanilan": set(kullanilan)}


@pytest.mark.parametrize("kod", KODLAR)
def test_banka_temiz(kod):
    m, b = marka(kod), taraf.banka(kod)
    assert len(b) >= 10 and len({f["id"] for f in b}) == len(b) and len({f["kanca"] for f in b}) == len(b)
    for f in b:
        assert taraf.fikir_denetle(f, kod, m) == [], f["id"]
        s = beyin.taslak_kur(kod, m, "taraf", {"marka": m, "kullanilan": {f"taraf:{x['id']}" for x in b if x is not f}})
        assert s["anahtar"] == f"taraf:{f['id']}"
        assert not any("…" in v for v in beyin.slotlar(s).values()), f["id"]   # kesik ekran yazısı yok
        s2, ac, kaynak = beyin.parlat(s, m, kod, random.Random(1))
        an, ak = ses.anlatim_yaz(s2, m)
        assert (kaynak, ak) == ("banka", "banka")
        assert beyin.metin_denetle(s2, ac, m) == [], f["id"]
        assert ses.anlatim_denetle(an, s2, m) == [], f["id"]
        assert kanca_karari(s2, an, m) is None, f["id"]   # ekran kancası = ilk sesli cümle; yayın anında yeniden seslendirme yok
        assert max(ac.count(e) for e in "💬👉") == 1


def test_sira_ve_tukenince(monkeypatch):
    m = marka("sgb")
    b = taraf.banka("sgb")
    assert taraf.taraf({"marka": m, "kullanilan": set()})["anahtar"] == f"taraf:{b[0]['id']}"
    assert taraf.taraf({"marka": m, "kullanilan": {f"taraf:{b[0]['id']}"}})["anahtar"] == f"taraf:{b[1]['id']}"
    hepsi = {f"taraf:{f['id']}" for f in b}
    monkeypatch.setattr(llm, "var_mi", lambda: False)
    assert taraf.taraf({"marka": m, "kullanilan": hepsi}) is None
    # yapay zekâ: kopya fikir reddedilir, özgün fikir geçer
    yeni = {**b[0], "kanca": "Bungalova arabayla mı gidilir, trenle mi?", "a": "Araba", "b": "Tren", "_saglayici": "groq"}
    yanit = iter([dict(b[0]), yeni])
    monkeypatch.setattr(llm, "var_mi", lambda: True)
    monkeypatch.setattr(llm, "json_sor", lambda *a, **k: next(yanit))
    s = taraf.taraf({"marka": m, "kullanilan": hepsi})
    assert s["konu"] == yeni["kanca"] and s["sabit"] == "groq" and s["anahtar"].startswith("taraf:yz-")


def test_gun_ve_kapatma(monkeypatch):
    m = marka("davetiyeler")
    pzt = dt.date(2026, 12, 28)
    assert taraf.gunu_mu(m, pzt) and not taraf.gunu_mu(m, pzt + dt.timedelta(days=1))
    monkeypatch.setenv("OTOPILOT_TARAF", "kapali")
    assert not taraf.gunu_mu(m, pzt) and taraf.taraf({"marka": m, "kullanilan": set()}) is None


def _plan_ortami(monkeypatch, tmp_path, ogeler, kurulan):
    monkeypatch.setattr(plan, "DURUM", tmp_path)
    monkeypatch.setattr(plan, "CIKTI", tmp_path / "cikti")
    monkeypatch.setattr(plan, "simdi", lambda: dt.datetime(2026, 12, 26, 19, 0))
    monkeypatch.setattr(beyin, "guncel_marka", marka)
    monkeypatch.setattr(plan, "_kur_otomatik", kurulan)
    monkeypatch.setattr(plan, "_tamamla", lambda kod, m, oge, gun, t, k: {"id": f"{gun}-{kod}", "gun": gun.isoformat(), "kod": kod, "format": oge["senaryo"]["format"],
                                                                          "konu": "", "anahtar": oge["senaryo"]["anahtar"], "kaynak": "otomatik"})
    plan.yaz("sgb", ogeler)


def _dolu(**ek):
    p = {}
    for i in range(1, 8):
        g = (dt.date(2026, 12, 26) + dt.timedelta(days=i)).isoformat()
        p[g] = {"id": f"{g}-sgb", "gun": g, "kod": "sgb", "format": f"f{i}", "konu": "", "anahtar": f"a{i}", "kaynak": "otomatik", **ek.get(g, {})}
    return p


def test_plan_taraf_gunleri_yenilenir(monkeypatch, tmp_path):
    say = iter(range(99))
    _plan_ortami(monkeypatch, tmp_path, _dolu(**{"2026-12-30": {"elle": True}}),
                 lambda *a, **k: {"senaryo": {"format": "taraf", "anahtar": f"taraf:{next(say)}"}})
    assert plan.hafta_plani(None, ["sgb"]) == 2
    p = plan.oku("sgb")
    assert [g for g, x in p.items() if x["format"] == "taraf"] == ["2026-12-28", "2027-01-02"]   # elle düzeltilen gün durur
    assert plan.hafta_plani(None, ["sgb"]) == 0


def test_taraf_kurulamazsa_eski_gun_kalir(monkeypatch, tmp_path):
    cagri = []
    _plan_ortami(monkeypatch, tmp_path, _dolu(), lambda *a, **k: cagri.append(1) or {"senaryo": {"format": "rehber", "anahtar": "x"}})
    assert plan.hafta_plani(None, ["sgb"]) == 0 and len(cagri) == 3
    p = plan.oku("sgb")
    assert p["2026-12-28"]["format"] == "f2" and p["2026-12-28"]["taraf_denendi"]
    plan.hafta_plani(None, ["sgb"])
    assert len(cagri) == 3   # aynı gün tekrar tekrar denenmez
