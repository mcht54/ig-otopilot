"""Günlük tazeleme (2026-11-30): sağlayıcı zinciri, tekrar engeli, veri yoksa uydurmama, hepsi düşerse plan metni."""
import json
import pytest
from otopilot import tazele, beyin


@pytest.fixture
def ortam(monkeypatch):
    m = beyin.guncel_marka("sgb")
    from otopilot import plan
    oge = next(iter(plan.oku("sgb").values()))
    monkeypatch.setattr(tazele, "gunluk_veri", lambda kod, m: {"tarih": "2026-12-01", "durum": "yapilamadi", "gundem": [], "aramalar": {},
                                                                 "hatalar": ["test: ağ yok"]})
    monkeypatch.setattr(tazele, "son_acilislar", lambda kod, n=20: ["Sapanca'da bungalov tutmadan önce belgeyi sorun"])
    return m, oge


def _yanit(oge, ilk="Kaporayı göndermeden önce şu tek soruyu sorun", aciklama=None, m=None):
    d = beyin.slotlar(oge["senaryo"])
    sl = dict(d)
    sl[next(iter(d))] = d[next(iter(d))]
    n = len(oge["senaryo"]["sahneler"])
    return json.dumps({"slotlar": sl, "anlatim": [ilk] + ["Belgeyi sorun"] * (n - 2) + ["Belgeli bungalovlar profildeki linkte"],
                       "aciklama": aciklama or (f"Kaporayı göndermeden önce\nBelge sorun.\nBelgeli bungalovlar profildeki linkte: "
                                                f"{m['site_kisa']}\n#sapanca #bungalov #sapancabungalov"),
                       "kanca_adaylari": ["a", "b", "c", "d", "e"], "veri_kullanimi": "yok"}, ensure_ascii=False)


def test_gemini_denetimden_gecmezse_groqa_gecer(ortam, monkeypatch):
    m, oge = ortam
    monkeypatch.setattr(tazele.llm, "_gemini", lambda s, i: _yanit(oge, aciklama="site yok, yasak: garanti", m=m))
    monkeypatch.setattr(tazele.llm, "_groq", lambda s, i: _yanit(oge, m=m))
    r = tazele.tazele("sgb", m, oge)
    assert r and r["kaynak"] == "groq"
    assert [d["saglayici"] for d in r["rapor"]["denemeler"]] == ["gemini", "gemini"]
    assert r["rapor"]["gunluk_veri"] == "yapilamadi" and r["rapor"]["veri_hatalari"]


def test_son_20_acilisa_benzeyen_reddedilir(ortam, monkeypatch):
    m, oge = ortam
    monkeypatch.setattr(tazele.llm, "_gemini", lambda s, i: _yanit(oge, ilk="Sapanca'da bungalov tutmadan önce belgeyi sorun", m=m))
    monkeypatch.setattr(tazele.llm, "_groq", lambda s, i: None)
    assert tazele.tazele("sgb", m, oge) is None


def test_hicbiri_yoksa_none_plan_metni_kullanilir(ortam, monkeypatch):
    m, oge = ortam
    monkeypatch.setattr(tazele.llm, "_gemini", lambda s, i: None)
    monkeypatch.setattr(tazele.llm, "_groq", lambda s, i: None)
    assert tazele.tazele("sgb", m, oge) is None


def test_tekrar_mi():
    assert tazele.tekrar_mi("Sapanca'da bungalov tutmadan önce belgeyi sorun!", ["sapanca da bungalov tutmadan önce belgeyi sorun"])
    assert tazele.tekrar_mi("Kaporayı göndermeden önce şu soruyu sorun", ["Belgeli tesisinizi listelemek dört adım"]) is None
