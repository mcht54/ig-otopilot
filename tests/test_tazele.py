"""Günlük tazeleme (2026-12-01 ikinci aşama): sağlayıcı geçişi, hakem, akıcılık, arama kullanımı, tekrar, veri yok."""
import json
import pytest
from otopilot import tazele, beyin

VERI = {"tarih": "2026-12-01", "durum": "basarili", "gundem": ["maç"], "hatalar": [],
        "aramalar": {"güvenilir bungalov": ["güvenilir bungalov nasıl anlaşılır", "güvenilir bungalov siteleri"]}}


@pytest.fixture
def ortam(monkeypatch):
    m = beyin.guncel_marka("sgb")
    from otopilot import plan
    oge = next(iter(plan.oku("sgb").values()))
    monkeypatch.setattr(tazele, "gunluk_veri", lambda kod, m: dict(VERI))
    monkeypatch.setattr(tazele, "son_acilislar", lambda kod, n=20: ["Belgeli tesisinizi listelemek dört adım"])
    monkeypatch.setattr(tazele, "_test", lambda kod: {})
    monkeypatch.setattr(tazele, "_kaydet", lambda kod, v: None)
    monkeypatch.setattr(tazele, "kota_yokla", lambda sag: {a: {"durum": "var"} for a in sag})
    return m, oge


def _yanit(oge, m, ilk="Güvenilir bungalov nasıl anlaşılır, biliyor musunuz?", arama="güvenilir bungalov nasıl anlaşılır", aciklama=None):
    d = beyin.slotlar(oge["senaryo"])
    n = len(oge["senaryo"]["sahneler"])
    orta = ["Belgeli tesisler bakanlık kaydıyla doğrulanır, bunu sorun."] + ["Misafir sizi telefonla doğrudan arar, aracı yok."] * (n - 3)
    return json.dumps({"slotlar": dict(d), "anlatim": [ilk] + orta + ["Tesisinizi ücretsiz ekleyin: başvuru profildeki linkte."],
                       "aciklama": aciklama or f"Güvenilir bungalov nasıl anlaşılır?\nBelge sorun.\n{m['cta']}: {m['site_kisa']}\n#sapanca #bungalov",
                       "kanca_adaylari": list("abcde"), "kullanilan_arama": arama, "arama_nasil_kullanildi": "açılış sorusu"}, ensure_ascii=False)


def _hakem(eski, yeni):
    return lambda kod, m, e, y, v, o: {"eski": {"toplam": eski}, "yeni": {"toplam": yeni}, "secilen": "yeni" if yeni > eski else "eski",
                                       "yontem": "test"}


def test_gemini_denetimden_gecmezse_groqa_gecer(ortam, monkeypatch):
    m, oge = ortam
    cevap = {"gemini": _yanit(oge, m, aciklama="site yok garanti"), "groq": _yanit(oge, m)}
    monkeypatch.setattr(tazele, "_sor", lambda ad, s, i: (cevap[ad], [ad], 1.0))
    monkeypatch.setattr(tazele, "hakem", _hakem(50, 70))
    r = tazele.tazele("sgb", m, oge)
    assert r["secim"] == "yeni" and r["kaynak"] == "groq"
    assert [d["saglayici"] for d in r["rapor"]["denemeler"]] == ["gemini", "gemini", "groq"]


def test_ilk_ekran_yazisi_ilk_ses_cumlesi(ortam, monkeypatch):
    m, oge = ortam
    monkeypatch.setattr(tazele, "_sor", lambda ad, s, i: (_yanit(oge, m), [ad], 1.0))
    monkeypatch.setattr(tazele, "hakem", _hakem(50, 70))
    r = tazele.tazele("sgb", m, oge)
    ilk_slot = "s0.baslik" if "s0.baslik" in beyin.slotlar(oge["senaryo"]) else next(iter(beyin.slotlar(oge["senaryo"])))
    assert beyin.slotlar(r["senaryo"])[ilk_slot] == r["anlatim"][0]


def test_hakem_eskiyi_secerse_ve_esitlikte_eski(ortam, monkeypatch):
    m, oge = ortam
    monkeypatch.setattr(tazele, "_sor", lambda ad, s, i: (_yanit(oge, m), [ad], 1.0))
    for e, y in ((80, 60), (70, 70)):
        monkeypatch.setattr(tazele, "hakem", _hakem(e, y))
        assert tazele.tazele("sgb", m, oge)["secim"] == "eski"


def test_gizli_onceki_tekrar_reddi(ortam, monkeypatch):
    m, oge = ortam
    monkeypatch.setattr(tazele, "_test", lambda kod: {"gizli_onceki": ["Güvenilir bungalov nasıl anlaşılır biliyor musunuz"]})
    monkeypatch.setattr(tazele, "_sor", lambda ad, s, i: (_yanit(oge, m), [ad], 1.0))
    r = tazele.tazele("sgb", m, oge)
    assert r["secim"] == "eski" and any(d.get("tekrar_reddi") for d in r["rapor"]["denemeler"])


def test_veri_yokken_arama_iddiasi_reddedilir(ortam, monkeypatch):
    m, oge = ortam
    monkeypatch.setattr(tazele, "gunluk_veri", lambda kod, m: {**VERI, "durum": "yapilamadi", "aramalar": {}, "gundem": []})
    monkeypatch.setattr(tazele, "_sor", lambda ad, s, i: (_yanit(oge, m), [ad], 1.0))
    r = tazele.tazele("sgb", m, oge)
    assert r["secim"] == "eski" and any("veri alınamadığı" in " ".join(d.get("hatalar", [])) for d in r["rapor"]["denemeler"])


def test_uydurma_arama_reddedilir(ortam, monkeypatch):
    m, oge = ortam
    monkeypatch.setattr(tazele, "_sor", lambda ad, s, i: (_yanit(oge, m, arama="sapanca en ucuz bungalov 2027"), [ad], 1.0))
    r = tazele.tazele("sgb", m, oge)
    assert r["secim"] == "eski" and any("listede yok" in " ".join(d.get("hatalar", [])) for d in r["rapor"]["denemeler"])


def test_akicilik():
    h = tazele.akicilik_denetle(["Yeni sezon modellerine göz atın", "Beyaz zarf.", "Siyah zarf.",
                                 "Misafir telefonla doğrudan ulaşır kurucu tesisler ücretsiz listelenir panelde istatistik görürsünüz",
                                 "Tesisinizi ekleyin"], "sgb")
    assert any("klişe" in x for x in h) and any("kopuk" in x for x in h) and any("tek nefes" in x for x in h)
    assert tazele.akicilik_denetle(["Kaporayı göndermeden önce belgeyi sordunuz mu?", "Belgeli tesis, bakanlık kaydıyla doğrulanır.",
                                    "Tesisinizi ücretsiz ekleyin: başvuru profildeki linkte."], "sgb") == []


def test_tekrar_mi():
    assert tazele.tekrar_mi("Sapanca'da bungalov tutmadan önce belgeyi sorun!", ["sapanca da bungalov tutmadan önce belgeyi sorun"])
    assert tazele.tekrar_mi("Kaporayı göndermeden önce şu soruyu sorun", ["Belgeli tesisinizi listelemek dört adım"]) is None


def test_kural_hakem_tarafsiz():
    eski = {"anlatim": ["Şimdi gerçek ekranda bakalım: başvuru dört adım.", "Tesisinizi ekleyin."]}
    yeni = {"anlatim": ["Güvenilir bungalov nasıl anlaşılır, biliyor musunuz?", "Belgeli tesis, bakanlık kaydıyla doğrulanır.",
                        "Tesisinizi ücretsiz ekleyin: başvuru profildeki linkte."]}
    a = ["güvenilir bungalov nasıl anlaşılır"]
    assert tazele._kural_puan(yeni, "sgb", [], a)["toplam"] > tazele._kural_puan(eski, "sgb", [], a)["toplam"]


def test_kota_yoksa_hic_denenmez_hakem_puan_uretmez(ortam, monkeypatch):
    m, oge = ortam
    monkeypatch.setattr(tazele, "kota_yokla", lambda sag: {a: {"durum": "yok", "neden": "günlük kota dolu"} for a in sag})
    cagri = []
    monkeypatch.setattr(tazele, "_sor", lambda ad, s, i: cagri.append(ad) or (None, [], 0))
    monkeypatch.setattr(tazele, "hakem", lambda *a: pytest.fail("yeni metin yokken hakem çalışmamalı"))
    r = tazele.tazele("sgb", m, oge)
    assert r["secim"] == "eski" and cagri == []
    assert r["rapor"]["durum"] == "saglayici_kotasi_yok"
    assert "test edilemedi" in r["rapor"]["test_sonucu"] and "hakem" not in r["rapor"]


def test_yalniz_kotasi_olan_saglayici_denenir(ortam, monkeypatch):
    m, oge = ortam
    monkeypatch.setattr(tazele, "kota_yokla", lambda sag: {"gemini": {"durum": "yok"}, "groq": {"durum": "var"}})
    cagri = []
    monkeypatch.setattr(tazele, "_sor", lambda ad, s, i: cagri.append(ad) or (_yanit(oge, m), [ad], 1.0))
    monkeypatch.setattr(tazele, "hakem", _hakem(50, 70))
    r = tazele.tazele("sgb", m, oge)
    assert cagri == ["groq"] and r["secim"] == "yeni"


def test_denetimden_gecmeyen_metin_basarili_sayilmaz(ortam, monkeypatch):
    m, oge = ortam
    monkeypatch.setattr(tazele, "_sor", lambda ad, s, i: (_yanit(oge, m, aciklama="site yok garanti"), [ad], 1.0))
    monkeypatch.setattr(tazele, "hakem", lambda *a: pytest.fail("denetimden geçmeyen metin hakeme gitmemeli"))
    r = tazele.tazele("sgb", m, oge)
    assert r["secim"] == "eski" and r["rapor"]["durum"] == "denetimden_gecmedi"
    assert "BAŞARISIZ" in r["rapor"]["test_sonucu"]


# ---- 2026-12-01 2. tur düzeltmeleri ----

def test_rakamli_ilk_cumle_haksiz_reddedilmez(ortam, monkeypatch):
    m, oge = ortam
    monkeypatch.setattr(tazele, "_sor", lambda ad, s, i: (_yanit(oge, m, ilk="Sapanca'da 4 belgeli tesisten biri misiniz?"), [ad], 1.0))
    monkeypatch.setattr(tazele, "hakem", _hakem(50, 70))
    r = tazele.tazele("sgb", m, oge)
    hatalar = [h for d in r["rapor"]["denemeler"] for h in d.get("hatalar", [])]
    assert not any("ekran kancası" in h or "karakter" in h for h in hatalar), hatalar


def test_islenmemis_arama_metni_reddettirmez_iddia_duser(ortam, monkeypatch):
    m, oge = ortam
    v = dict(VERI); v["aramalar"] = {**VERI["aramalar"], "sapanca": ["sapanca kahvaltı mekanları"]}
    monkeypatch.setattr(tazele, "gunluk_veri", lambda kod, m: v)
    monkeypatch.setattr(tazele, "_sor", lambda ad, s, i: (_yanit(oge, m, arama="sapanca kahvaltı mekanları"), [ad], 1.0))
    monkeypatch.setattr(tazele, "hakem", _hakem(50, 70))
    r = tazele.tazele("sgb", m, oge)
    assert r["secim"] == "yeni"
    assert r["rapor"]["kullanilan_arama"] == "yok" and r["rapor"]["arama_dusuldu"] == "sapanca kahvaltı mekanları"


def test_gerceklesmemis_olay_reddedilir():
    assert tazele.uydurma_olay(["ChatGPT'ye sorduk, siz önerildiniz mi?"], ["Asistanlar web sitelerinden derler."])
    assert not tazele.uydurma_olay(["Sakarya'da kuaförleri ölçtük."], ["9 kuaför salonu ölçüldü (MarkaKarnem)"])


def test_hakem_modeli_calismazsa_yeni_basarili_sayilmaz(ortam, monkeypatch):
    m, oge = ortam
    monkeypatch.setattr(tazele, "_sor", lambda ad, s, i: (_yanit(oge, m), [ad], 1.0))
    monkeypatch.setattr(tazele, "hakem", lambda *a: {"eski": {"toplam": 40}, "yeni": {"toplam": 80}, "secilen": "yeni", "yontem": "kural"})
    r = tazele.tazele("sgb", m, oge)
    assert r["secim"] == "eski" and r["rapor"]["durum"] == "hakem_calismadi"


def test_groq_yalniz_gerekince_yoklanir(ortam, monkeypatch):
    m, oge = ortam
    yoklanan = []
    monkeypatch.setattr(tazele, "kota_yokla", lambda sag: yoklanan.extend(sag) or {a: {"durum": "var"} for a in sag})
    monkeypatch.setattr(tazele, "_sor", lambda ad, s, i: (_yanit(oge, m), [ad], 1.0))
    monkeypatch.setattr(tazele, "hakem", _hakem(50, 70))
    assert tazele.tazele("sgb", m, oge)["secim"] == "yeni"
    assert yoklanan == ["gemini"]   # Gemini metni geçti → Groq'a hiç dokunulmadı


def test_kelime_siniri_dinamik():
    assert tazele._kelime_siniri({"sure": 2.8}, ilk=True) == 9
    assert tazele._kelime_siniri({"sure": 6.5}) == 14
    assert tazele._kelime_siniri({"sure": 3.2}) == 9
