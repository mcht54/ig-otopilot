"""2026-12-24 açılış standardı: ekran kancası = ilk sesli cümle, sayfa kaydıyla başlayan videoya açılış kartı,
kalite denetimi yayını asla durdurmaz."""
from pathlib import Path

from otopilot import calistir, film, ses


def test_kanca_uyumu_kok_eslesir():
    assert film.kanca_uyumu("İnşaat müşterisi teklif istemeden referans arar.",
                            "İnşaat müşterisi tekliften önce referans projeyi arar") >= film.KANCA_ESIK
    assert film.kanca_uyumu("Her bungalov ilanı resmi kayıtlı değildir.",
                            "Bungalovun Bakanlık belgesi nasıl sorgulanır?") < film.KANCA_ESIK
    assert film.kanca_uyumu("", "x") == 0.0


def test_kanca_metni_bekletme_oneki_ve_tirnak():
    assert film.kanca_metni("Sonuna kadar bakın, yorum butonunu yakalayabilecek misiniz?") == "Yorum butonunu yakalayabilecek misiniz?"
    assert film.kanca_metni('"Davetiyemiz telefonda müzikle açılır mı?"') == "Davetiyemiz telefonda müzikle açılır mı?"
    assert film.kanca_metni("sonuna kadar izleyin: ilanların yarısı belgesiz") == "İlanların yarısı belgesiz"
    assert film.kanca_metni(" ".join(["kelime"] * 14)) is None


def test_acilis_kancasi_yalniz_farkli_mesajda_degisir(monkeypatch):
    s = [{"tur": "kart", "tip": "kapak", "baslik": "Bungalovun Bakanlık belgesi nasıl sorgulanır?"}]
    assert film.acilis_kancasi(s, ["Her bungalov ilanı resmi kayıtlı değildir."]) == "Her bungalov ilanı resmi kayıtlı değildir."
    assert s[0]["kanca_eski"] == "Bungalovun Bakanlık belgesi nasıl sorgulanır?"
    ayni = [{"tur": "kart", "tip": "kapak", "baslik": "İnşaat müşterisi tekliften önce referans projeyi arar"}]
    film.acilis_kancasi(ayni, ["İnşaat müşterisi teklif istemeden referans arar."])
    assert "kanca_eski" not in ayni[0]
    monkeypatch.setenv("ACILIS_KANCA_ESLE", "kapali")
    kapali = [{"tur": "kart", "tip": "kapak", "baslik": "Bungalovun Bakanlık belgesi nasıl sorgulanır?"}]
    film.acilis_kancasi(kapali, ["Her bungalov ilanı resmi kayıtlı değildir."])
    assert kapali[0]["baslik"] == "Bungalovun Bakanlık belgesi nasıl sorgulanır?"


def test_sayfa_basi_kisalir_eylemler_kayar():
    sh = {"tur": "sayfa", "sure": 8.5, "eylemler": [{"t": 1.6, "tikla": "davetiyeyi aç"}, {"t": 4.8, "ust_yazi": "x"}]}
    film._sayfa_basini_kisalt(sh, film.ACILIS_SURE)
    assert sh["eylemler"][0]["t"] == 0.3 and abs(sh["eylemler"][1]["t"] - 3.5) < 1e-6 and sh["sure"] == 7.2
    kart = {"tur": "kart", "sure": 3}
    film._sayfa_basini_kisalt(kart, film.ACILIS_SURE)
    assert kart == {"tur": "kart", "sure": 3}


def test_acilis_sahnesi_gorsel_yoksa_eklenmez(monkeypatch, tmp_path):
    monkeypatch.setattr(film, "_acilis_gorseli", lambda *a: (None, False))
    assert film.acilis_sahnesi(None, [{"tur": "sayfa", "url": "https://x"}], ["Kanca burada"], tmp_path, "reel") is None
    monkeypatch.setattr(film, "_acilis_gorseli", lambda *a: ("file:///x.png", True))
    on = film.acilis_sahnesi(None, [{"tur": "sayfa", "url": "https://x", "etiket": "E"}], ['"Kanca burada?"'], tmp_path, "reel")
    assert on["baslik"] == "Kanca burada?" and on["ilk"] and on["acilis"] and on["ekran"] and on["sure"] == film.ACILIS_SURE


def test_kanca_sorunu_yumusak():
    sen = {"sahneler": [{"tur": "kart", "tip": "kapak", "baslik": "Bungalovun Bakanlık belgesi nasıl sorgulanır?"}]}
    assert ses.kanca_sorunu(["Her ilan resmi kayıtlı değildir."], sen)
    assert not ses.kanca_sorunu(["Bungalov belgesi Bakanlık sisteminde nasıl sorgulanır?"], sen)


def test_kalite_denetimi_yayini_durdurmaz(monkeypatch, tmp_path):
    from otopilot import video_kalite
    reel = tmp_path / "reel.mp4"
    reel.write_bytes(b"x")
    sen = {"sahneler": [{"tur": "kart", "tip": "kapak"}], "tohum": "t"}

    def patla(*a, **k):
        raise RuntimeError("ffmpeg yok")
    monkeypatch.setattr(video_kalite, "denetle", patla)
    assert calistir.acilis_kalite(None, reel, sen, {}, tmp_path, ["a"], {}) == reel and "kalite" not in sen

    monkeypatch.setattr(video_kalite, "denetle", lambda *a, **k: {"gecti": False, "puan": 55, "sorunlar": ["x"],
                                                                  "sorun_kodlari": ["ilk_kare_bos"], "olcum": {}, "olculemedi": []})
    cagri = []
    monkeypatch.setattr(calistir, "film_yap", lambda *a, **k: cagri.append(1))
    # ilk sahne kapak: açılış kartı eklenemez → yeniden üretim yok, yalnız kayıt
    assert calistir.acilis_kalite(None, reel, sen, {}, tmp_path, ["a"], {"parcalar": [1]}) == reel
    assert sen["kalite"]["puan"] == 55 and not sen["kalite"]["yeniden"] and not cagri
    assert (tmp_path / "kalite.json").exists()


def test_kalite_yeniden_uretim_daha_iyiyse_kullanilir(monkeypatch, tmp_path):
    from otopilot import video_kalite
    reel = tmp_path / "reel.mp4"
    reel.write_bytes(b"eski")
    sen = {"sahneler": [{"tur": "kart", "tip": "liste"}], "tohum": "t"}
    puanlar = iter([55, 90])
    monkeypatch.setattr(video_kalite, "denetle", lambda *a, **k: {"gecti": False, "puan": next(puanlar), "sorunlar": [],
                                                                  "sorun_kodlari": ["ilk_kare_bos"], "olcum": {}, "olculemedi": []})

    def yeni_film(tar, sahneler, m, klasor, ad, tohum, **k):
        assert k["duzelt"] and k["hazir_parcalar"] == [1]
        k["bilgi"]["acilis_karti"] = True
        y = Path(klasor) / f"{ad}.mp4"
        y.write_bytes(b"yeni")
        return y, "plan-hazir"
    monkeypatch.setattr(calistir, "film_yap", yeni_film)
    monkeypatch.setattr(calistir, "video_denetle", lambda y, **k: [])
    assert calistir.acilis_kalite(None, reel, sen, {}, tmp_path, ["a"], {"parcalar": [1]}) == reel
    assert reel.read_bytes() == b"yeni" and sen["kalite"]["yeniden"] and sen["kalite"]["ilk_puan"] == 55

    monkeypatch.setenv("VIDEO_KALITE_YENIDEN", "kapali")
    sen2 = {"sahneler": [{"tur": "kart", "tip": "liste"}], "tohum": "t"}
    puanlar = iter([55])
    assert calistir.acilis_kalite(None, reel, sen2, {}, tmp_path, ["a"], {"parcalar": [1]}) == reel
    assert not sen2["kalite"]["yeniden"]


def test_kalite_bayrakla_kapanir(monkeypatch, tmp_path):
    monkeypatch.setenv("VIDEO_KALITE", "kapali")
    sen = {"sahneler": []}
    assert calistir.acilis_kalite(None, tmp_path / "r.mp4", sen, {}, tmp_path, None, {}) == tmp_path / "r.mp4"
    assert "kalite" not in sen


# ---- 2026-12-24 canlıya alma turu: marka bazında açılış, oyun kancası, kanca onarımı, kazıma, geçiş ----

def test_marka_bazinda_acilis(monkeypatch):
    monkeypatch.delenv("ACILIS", raising=False)
    monkeypatch.delenv("ACILIS_MARKALAR", raising=False)
    assert film.acilis_acik({"kod": "sgb"}) and film.acilis_acik()
    assert not film.acilis_acik({"kod": "davetiyeler", "acilis": False})
    monkeypatch.setenv("ACILIS_MARKALAR", "sgb, sitemucidi")
    assert film.acilis_acik({"kod": "sgb"}) and not film.acilis_acik({"kod": "markakarnem"})
    monkeypatch.setenv("ACILIS_MARKALAR", "yok")
    assert not film.acilis_acik({"kod": "sgb"})
    monkeypatch.setenv("ACILIS_MARKALAR", "hepsi")
    monkeypatch.setenv("ACILIS", "kapali")
    assert not film.acilis_acik({"kod": "sgb"}) and not film.acilis_acik()


def test_oyun_kancasi():
    for t in ["Sonuna kadar bakın, yorum butonunu yakalayabilecek misiniz?", "Kuaför sahipleri, videonun son cümlesine dikkat!",
              "Sitenizdeki o gizli hatayı hemen bulun.", "Kaç adet bastıracağını doğru tahmin edebilecek misin, dikkatle izle!"]:
        assert film.oyun_kancasi(t), t
    for t in ["Müşteriden Google yorumu istemek zor mu?", "Kapora göndermeden önce nelere bakmalısınız?",
              "Kalbi kazıyınca ne çıkıyor?", "Her bungalov ilanı resmi kayıtlı değildir.", ""]:
        assert not film.oyun_kancasi(t), t


def test_acilis_kancasi_oyun_cumlesini_ekrana_yazmaz():
    s = [{"tur": "kart", "tip": "kapak", "baslik": "Müşteriden Google yorumu istemek zor mu?"}]
    assert film.acilis_kancasi(s, ["Sonuna kadar bakın, yorum butonunu yakalayabilecek misiniz?"]) == "Müşteriden Google yorumu istemek zor mu?"
    assert "kanca_eski" not in s[0]


def test_kanca_karari(monkeypatch):
    sm = {"sahneler": [{"tur": "kart", "tip": "kapak", "baslik": "Müşteriden Google yorumu istemek zor mu?"}]}
    assert film.kanca_karari(sm, ["Sonuna kadar bakın, yorum butonunu yakalayabilecek misiniz?", "x"], {}) == sm["sahneler"][0]["baslik"]
    assert film.kanca_karari(sm, ["Müşteriden Google yorumu istemek zor mu?", "x"], {}) is None
    sgb = {"sahneler": [{"tur": "kart", "tip": "kapak", "baslik": "Bungalovun Bakanlık belgesi nasıl sorgulanır?"}]}
    assert film.kanca_karari(sgb, ["Her bungalov ilanı resmi kayıtlı değildir.", "x"], {}) is None   # onaylı davranış değişmez
    mk = {"sahneler": [{"tur": "kart", "tip": "kapak", "baslik": "İnşaat müşterisi tekliften önce referans projeyi arar"}]}
    monkeypatch.setattr(film, "_merak_yaz", lambda e, s, m: "İnşaat müşteriniz teklif istemeden önce nereye bakar?")
    assert film.kanca_karari(mk, ["İnşaat müşterisi teklif istemeden referans arar.", "x"], {"kanca": "merak"}).endswith("bakar?")
    assert film.kanca_karari(mk, ["İnşaat müşterisi teklif istemeden referans arar.", "x"], {}) is None
    soru = {"sahneler": [{"tur": "kart", "tip": "kapak", "baslik": "Nişanınız için bu 4 modeli gördünüz mü?"}]}
    assert film.kanca_karari(soru, ["Akşam kahvesinde nişan davetiyesi seçmek zorlaştı.", "x"], {"kanca": "merak"}) == soru["sahneler"][0]["baslik"]
    assert film.kanca_karari(soru, ["Akşam kahvesinde nişan davetiyesi seçmek zorlaştı.", "x"], {}) is None
    assert film.kanca_karari(soru, ["Nişanınız için bu dört modeli gördünüz mü?", "x"], {"kanca": "merak"}) is None
    dv = {"sahneler": [{"tur": "sayfa", "url": "https://www.davetiyeler.tr/d/ornek-ortanca/", "ust_yazi": "Ortanca modeli böyle açılır"}]}
    monkeypatch.setattr(film, "_davetiye_kancasi", lambda u: "Kalbi kazıyınca ne çıkıyor?")
    assert film.kanca_karari(dv, ['"Davetiyemiz telefonda müzikle açılır mı?"', "x"], {"kanca": "merak"}) == "Kalbi kazıyınca ne çıkıyor?"
    film.kanca_uygula(dv, "Kalbi kazıyınca ne çıkıyor?")
    assert dv["sahneler"][0]["ust_yazi"] == "Kalbi kazıyınca ne çıkıyor?" and dv["sahneler"][0]["kanca_eski"] == "Ortanca modeli böyle açılır"


def test_merak_yaz_denetimi(monkeypatch):
    from otopilot import llm
    sen = {"sahneler": [{}, {"tur": "kart", "tip": "liste", "baslik": "Müşteri teklif vermeden önce üç yere bakar", "maddeler": ["Web sitesi"]}],
           "olgular": ["x"]}
    for oneri, beklenen in [("İnşaat müşteriniz teklif istemeden önce nereye bakar?", True),
                            ("Sonuna kadar izleyin, inşaat müşteriniz nereye bakar?", False),   # oyun
                            ("İnşaat müşterilerinin yüzde 87'si nereye bakar?", False),          # uydurma rakam
                            ("Kahve nasıl demlenir?", False)]:                                     # konu dışı
        monkeypatch.setattr(llm, "json_sor", lambda si, i, o=oneri: {"kanca": o})
        r = film._merak_yaz("İnşaat müşterisi tekliften önce referans projeyi arar", sen, {"yasak_ifadeler": ["garanti"]})
        assert bool(r) == beklenen, oneri


def test_kanca_onar_ses_yoksa_hicbir_sey_degismez(monkeypatch):
    sen = {"sahneler": [{"tur": "kart", "tip": "kapak", "baslik": "Müşteriden Google yorumu istemek zor mu?"}, {"tur": "kart"}]}
    an = ["Sonuna kadar bakın, yorum butonunu yakalayabilecek misiniz?", "İkinci satır."]
    eski_ses = ["a", "b"]
    monkeypatch.setattr(ses, "seslendir", lambda s, m: (None, "yok"))
    from otopilot.ortak import marka
    m = marka("sitemucidi")
    a2, p2 = calistir.kanca_onar(sen, an, eski_ses, m)
    assert a2 == an and p2 is eski_ses and "kanca_onarimi" not in sen
    monkeypatch.setattr(ses, "seslendir", lambda s, m: (["y1", "y2"], "gemini"))
    a3, p3 = calistir.kanca_onar(sen, an, eski_ses, m)
    assert a3[0] == "Müşteriden Google yorumu istemek zor mu?" and p3 == ["y1", "y2"] and sen["kanca_onarimi"]["eski_ses"] == an[0]
    monkeypatch.setenv("ACILIS_KANCA_ONAR", "kapali")
    assert calistir.kanca_onar(sen, an, eski_ses, m) == (an, eski_ses)


def test_sayfa_acilisi_kart_yerine_buyuk_kanca():
    ilk = {"tur": "sayfa", "sure": 8.5, "ust_yazi": "Kalbi kazıyınca ne çıkıyor?",
           "eylemler": [{"t": 1.6, "tikla": "davetiyeyi aç"}, {"t": 4.8, "ust_yazi": "Animasyonlu açılış + müzik"}]}
    assert film._sayfa_acilisi(ilk, None) == "Kalbi kazıyınca ne çıkıyor?"
    assert ilk["kanca_buyuk"] == "Kalbi kazıyınca ne çıkıyor?" and ilk["kazi_oto"] and ilk["sure"] == film.SAYFA_ACILIS_SURE
    assert ilk["eylemler"][1]["t"] == round(film.SAYFA_ACILIS_SURE - 1.6, 2)


def test_kazima_eylemleri():
    ey = film.kazima_eylemleri([100, 200, 160, 150])
    t = sorted(ey)
    assert t[0] >= film.KAZI_BAS and t[0] < 0.3 and abs(t[-1] - (film.KAZI_BIT + 0.04)) < 1e-6 and len(ey) > 40


def test_gecis_turu():
    assert film.GECIS_TURLERI["koyu"] == "fadeblack"
