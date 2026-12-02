"""2026-12-02: Gemini metni denetimden geçmezse Groq denenir (MarkaKarnem taslağa düşmüştü); '3 kural' sayımı uydurma rakam değildir."""
import random

from otopilot import beyin, ortak
from tests.test_beyin import gecici_durum, ornek_senaryo  # noqa: F401


def _iyi(m, saglayici):
    return {"slotlar": {"s0.baslik": "Kapora atmadan önce bunu yapın"},
            "aciklama": f"Sapanca bungalov kiralarken kapora tuzağına düşmeyin\n\n{m['cta']}: {m['site_kisa']}\n\n#sapanca #bungalov",
            "_saglayici": saglayici}


def test_gemini_reddedilince_groq_denenir(monkeypatch, gecici_durum):  # noqa: F811
    m = ortak.marka("sgb")
    cagrilar = []

    def sor(sistem, istem, saglayicilar=("gemini", "groq")):
        cagrilar.append((saglayicilar, "REDDEDİLDİ" in istem))
        if saglayicilar[0] == "gemini":
            return {"slotlar": {"s0.baslik": "1000 kişi bu bungalovu seçti"}, "aciklama": "x", "_saglayici": "gemini"}
        return _iyi(m, "groq")
    monkeypatch.setattr(beyin.llm, "var_mi", lambda: True)
    monkeypatch.setattr(beyin.llm, "json_sor", sor)
    monkeypatch.setattr(beyin.strateji if hasattr(beyin, "strateji") else __import__("otopilot.strateji", fromlist=["x"]),
                        "editor", lambda aday, aciklama, *a: (aday, aciklama, {}), raising=False)
    s, aciklama, kaynak = beyin.parlat(ornek_senaryo(), m, "sgb", random.Random(1))
    assert kaynak == "groq" and s["sahneler"][0]["baslik"] == "Kapora atmadan önce bunu yapın"
    assert cagrilar[0] == (("gemini", "groq"), False) and cagrilar[1] == (("groq", "gemini"), True)


def test_uc_tur_da_gecmezse_kural(monkeypatch, gecici_durum):  # noqa: F811
    m = ortak.marka("sgb")
    n = []
    monkeypatch.setattr(beyin.llm, "var_mi", lambda: True)
    monkeypatch.setattr(beyin.llm, "json_sor", lambda *a, **k: n.append(1) or
                        {"slotlar": {"s0.baslik": "1000 kişi bu bungalovu seçti"}, "aciklama": "x", "_saglayici": "groq"})
    s, aciklama, kaynak = beyin.parlat(ornek_senaryo(), m, "sgb", random.Random(1))
    assert kaynak == "kural" and len(n) == 3


def test_sayim_rakami_izinli_istatistik_degil():
    m = ortak.marka("markakarnem")
    s = ornek_senaryo()
    iyi = beyin.slot_yaz(s, {"s0.baslik": "Hesap yaparken yanılmamak için 3 kural"})
    assert not any("kaynaksız rakam" in x for x in beyin.metin_denetle(iyi, "", m, referans=s))
    kotu = beyin.slot_yaz(s, {"s0.baslik": "İşletmelerin yüzde 73'ü bu hatayı yapıyor"})
    assert any("kaynaksız rakam" in x for x in beyin.metin_denetle(kotu, "", m, referans=s))
    abartı = beyin.slot_yaz(s, {"s0.baslik": "Yanılmamak için 12 kural"})
    assert any("kaynaksız rakam" in x for x in beyin.metin_denetle(abartı, "", m, referans=s))
