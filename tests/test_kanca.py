import pytest

from otopilot import kanca

MK = "Sağlık kuruluşları ve muayenehaneler internette nasıl görünüyor?"


def test_markakarnem_kesik_acilis_tam_cumleye_doner():
    s = {"konu": MK, "sahneler": [{"baslik": "Sağlık kuruluşları ve muayenehaneler internette nasıl…"}],
         "hikaye": {"baslik": "Sağlık kuruluşları ve muayenehaneler internette nasıl…"}}
    an = ["Sağlık kuruluşları ve muayenehaneler internette nasıl! Cevabı on beş saniyede!", "ikinci"]
    degisti, _ = kanca.acilis_onar(s, an, 62)
    assert degisti
    assert s["sahneler"][0]["baslik"] == "Sağlık kuruluşları internette nasıl görünüyor?"
    assert s["hikaye"]["baslik"] == s["sahneler"][0]["baslik"]
    assert an[0] == "Sağlık kuruluşları internette nasıl görünüyor? Cevabı on beş saniyede!"
    assert "…" not in an[0] and "nasıl!" not in an[0]


def test_tam_kisalt_asla_uc_nokta_koymaz():
    assert kanca.tam_kisalt(MK, 62) == "Sağlık kuruluşları internette nasıl görünüyor?"
    assert kanca.tam_kisalt("Kısa başlık", 62) == "Kısa başlık"
    assert kanca.tam_kisalt("Bu çok uzun ve bölünemeyen tek parça bir cümledir ki sınırı açıkça aşmaktadır gerçekten", 40) is None


def test_onarilamazsa_inceleme():
    s = {"konu": "", "sahneler": [{"baslik": "Bölünemeyen uzun bir başlık parçası…"}]}
    with pytest.raises(kanca.IncelemeGerekli):
        kanca.acilis_onar(s, ["Bölünemeyen uzun bir başlık parçası!"], 62)


def test_kesik_ses_cumlesi_de_yakalanir():
    s = {"sahneler": [{"baslik": "Tam başlık"}]}
    with pytest.raises(kanca.IncelemeGerekli):
        kanca.acilis_onar(s, ["Yarım kalan cümle…"], 62)


def test_saglam_acilisa_dokunmaz():
    s = {"sahneler": [{"baslik": "Siteniz yoksa yapay zekâ sizi önermez"}]}
    an = ["Siteniz yoksa yapay zekâ sizi önermez!"]
    assert kanca.acilis_onar(s, an, 62) == (False, "")
    assert an[0] == "Siteniz yoksa yapay zekâ sizi önermez!"
