"""2026-12-19: Mac'te Claude (abonelik, `claude -p`) plan günlerini yeniden yazar; GitHub'da hiç devreye girmez."""
import datetime as dt
import json
import subprocess

from otopilot import llm, ortak, plan
from tests.test_plan import _oge, durum  # noqa: F401


def test_claude_tanimsizsa_cagrilmaz(monkeypatch):
    monkeypatch.setattr(llm, "CLAUDE_CLI", "")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("çağrılmamalı")))
    assert llm._claude("s", "i") is None


def test_api_anahtari_varsa_ucretli_yola_gitmez(monkeypatch):
    monkeypatch.setattr(llm, "CLAUDE_CLI", "/x/claude")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("çağrılmamalı")))
    assert llm._claude("s", "i") is None


def test_claude_once_denenir_ve_kaynak_isaretlenir(monkeypatch):
    monkeypatch.setattr(llm, "CLAUDE_CLI", "/x/claude")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(llm, "_claude_sayac", {"istek": 0, "hata": 0})
    sira = []

    class R:
        returncode, stderr = 0, ""
        stdout = json.dumps({"is_error": False, "result": '{"slotlar": {"a": "b"}}'})
    monkeypatch.setattr(subprocess, "run", lambda komut, **k: sira.append(komut[0]) or R())
    monkeypatch.setattr(llm, "_gemini", lambda *a: (_ for _ in ()).throw(AssertionError("gemini'ye gerek yok")))
    v = llm.json_sor("s", "i")
    assert v["_saglayici"] == "claude" and sira == ["/x/claude"]


def test_parlatma_elle_ve_sesi_hazir_gune_dokunmaz(durum, monkeypatch):  # noqa: F811
    monkeypatch.setattr(llm, "CLAUDE_CLI", "/x/claude")
    yarin = (dt.date.today() + dt.timedelta(days=1))
    g1, g2, g3 = (yarin + dt.timedelta(days=i) for i in range(3))
    elle = {**_oge("sgb", g1.isoformat()), "elle": True}
    sesli = {**_oge("sgb", g2.isoformat())}
    sesli["ses"] = plan.ses_imza(sesli["anlatim"])
    acik = _oge("sgb", g3.isoformat())
    plan.yaz("sgb", {g1.isoformat(): elle, g2.isoformat(): sesli, g3.isoformat(): acik})
    monkeypatch.setattr(plan, "simdi", lambda: dt.datetime.combine(dt.date.today(), dt.time(9)))
    monkeypatch.setattr(plan.beyin, "guncel_marka", lambda kod: ortak.marka(kod))
    yazilan = []

    def parlat(s, m, kod, rnd):
        yazilan.append(s["anahtar"])
        return {**s, "sahneler": s["sahneler"]}, "yeni açıklama", "claude"
    monkeypatch.setattr(plan.beyin, "parlat", parlat)
    monkeypatch.setattr(plan.beyin, "metin_denetle", lambda *a, **k: [])
    monkeypatch.setattr(plan.ses, "anlatim_yaz", lambda *a, **k: (["Yeni bir!", "Yeni iki."], "claude"))
    assert plan.claude_parlat(["sgb"]) == 1
    assert yazilan == [acik["anahtar"]]
    p = plan.oku("sgb")
    assert p[g3.isoformat()]["claude_v1"] and "ses" not in p[g3.isoformat()] and p[g3.isoformat()]["aciklama"] == "yeni açıklama"
    assert p[g2.isoformat()]["ses"] and "claude_v1" not in p[g1.isoformat()]
    assert plan.claude_parlat(["sgb"]) == 0   # her gün bir kez


def test_panel_duzenlemesi_elle_isaretler():
    o = _oge("sgb", "2030-01-01")
    plan._duzenleme_uygula(o, {"k.baslik": "Yeni"})
    assert o["elle"] is True
