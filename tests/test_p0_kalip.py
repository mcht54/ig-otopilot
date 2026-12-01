"""P0 2026-12-01: kalıp (kural) metin otomatik yayınlanmaz; yayın anında yapay zekâyla yeniden yazılır, olmazsa TASLAK."""
import json
import pytest
from otopilot import calistir, beyin, plan as plan_mod


def _hazir(kod, metin="kural", anlatim="kural"):
    oge = next(iter(plan_mod.oku(kod).values()))
    oge = json.loads(json.dumps(oge))
    oge["senaryo"]["metin_kaynagi"] = metin
    oge["anlatim_kaynagi"] = anlatim
    oge["senaryo"]["tohum"] = oge["senaryo"].get("tohum") or "t"
    return oge


@pytest.fixture
def ortam(monkeypatch, tmp_path):
    monkeypatch.setenv("TAZELE", "kapali")
    monkeypatch.setattr(beyin, "iddia_kontrol", lambda kod, s: s)
    monkeypatch.setattr(plan_mod, "hazir_ses", lambda oge, k: ["HAZIR-KALIP-SES"])
    film = []
    monkeypatch.setattr(calistir, "film_yap", lambda *a, **k: film.append((a, k)) or (_ for _ in ()).throw(RuntimeError("film-cagrildi")))
    return film, tmp_path


def test_kalip_ve_yapay_zeka_yok_taslak(ortam, monkeypatch):
    film, tmp = ortam
    monkeypatch.setattr(beyin, "parlat", lambda s, m, kod, rnd: (s, "kural açıklama", "kural"))
    from otopilot import ses
    monkeypatch.setattr(ses, "anlatim_yaz", lambda s, m, kod=None: (["a"] * len(s["sahneler"]), "kural"))
    with pytest.raises(calistir.SesYok, match="^TASLAK"):
        calistir.uret("sgb", None, tmp, _hazir("sgb"))
    assert film == []   # video hiç üretilmedi, yayın yok


def test_kalip_yapay_zekayla_yeniden_yazilir_hazir_ses_kullanilmaz(ortam, monkeypatch):
    film, tmp = ortam
    monkeypatch.setattr(beyin, "parlat", lambda s, m, kod, rnd: (s, "yeni açıklama #a", "gemini"))
    monkeypatch.setattr(beyin, "metin_denetle", lambda *a, **k: [])
    from otopilot import ses
    monkeypatch.setattr(ses, "anlatim_yaz", lambda s, m, kod=None: (["yeni satır"] * len(s["sahneler"]), "groq"))
    gelen = {}
    def sahte(kod, m, tr, kl, s, aciklama, kaynak, anlatim=None, hazir_parcalar=None):
        gelen.update(kaynak=kaynak, anlatim=anlatim, parca=hazir_parcalar, aciklama=aciklama, ak=s.get("anlatim_kaynagi"))
        return {"ok": True}
    monkeypatch.setattr(calistir, "_uret_bir", sahte)
    assert calistir.uret("sgb", None, tmp, _hazir("sgb")) == {"ok": True}
    assert gelen["kaynak"] == "gemini" and gelen["ak"] == "groq" and gelen["parca"] is None
    assert gelen["anlatim"][0] == "yeni satır" and gelen["aciklama"] == "yeni açıklama #a"


def test_panel_metni_etkilenmez(ortam, monkeypatch):
    film, tmp = ortam
    monkeypatch.setattr(beyin, "parlat", lambda *a: pytest.fail("panel metni yeniden yazılmamalı"))
    gelen = {}
    monkeypatch.setattr(calistir, "_uret_bir", lambda kod, m, tr, kl, s, ac, kaynak, anlatim=None, hazir_parcalar=None:
                        gelen.update(kaynak=kaynak, parca=hazir_parcalar) or {"ok": True})
    calistir.uret("sgb", None, tmp, _hazir("sgb", metin="panel", anlatim="panel"))
    assert gelen["kaynak"] == "panel" and gelen["parca"] == ["HAZIR-KALIP-SES"]


def test_son_kapi_kalip_metin_filme_gecmez(ortam, monkeypatch):
    film, tmp = ortam
    oge = _hazir("sgb")
    with pytest.raises(calistir.SesYok, match="^TASLAK"):
        calistir._uret_bir("sgb", beyin.guncel_marka("sgb"), None, tmp, oge["senaryo"], "x", "kural",
                           ["a"] * len(oge["senaryo"]["sahneler"]), hazir_parcalar=None)
    assert film == []


def test_iyi_anlatim_bosuna_yeniden_yazilmaz(ortam, monkeypatch):
    film, tmp = ortam
    monkeypatch.setattr(beyin, "parlat", lambda s, m, kod, rnd: (s, "kural", "kural"))   # ekran yeniden yazılamadı
    from otopilot import ses
    monkeypatch.setattr(ses, "anlatim_yaz", lambda *a, **k: pytest.fail("gemini anlatımı yeniden yazılmamalı"))
    with pytest.raises(calistir.SesYok, match="^TASLAK"):   # ekran kalıp kaldığı için yine taslak
        calistir.uret("sgb", None, tmp, _hazir("sgb", metin="kural", anlatim="gemini"))
