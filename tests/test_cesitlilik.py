"""2026-12-09: anlatım açılış/kapanış çeşitliliği (Site Mucidi hep 'Müşteriniz … mı?' + 'profildeki linkten … yedi gün')."""
from otopilot import ses

SON = [["Müşteriniz sizi Google'da buluyor mu?", "x", "Profildeki linkten yedi gün ücretsiz deneyin."],
       ["Müşterileriniz yapay zekâya soruyor mu?", "x", "Sitenizi kurun, yedi gün ücretsiz deneyin."],
       ["Nakliye firmanız var ama internette yok musunuz?", "x", "Profildeki linkten hemen deneyin."]]
M = {"yasak_acilislar": [r"\bvar ama\b.*\bm[ıiuü](s[ıiuü]n[ıiuü]z)?\b", "sakın kaçırmayın"]}


def test_tekrar_eden_acilis_ve_kapanis_yakalanir():
    h = ses.cesit_sorunu(["Müşteriniz telefonda ne görüyor?", "x", "Profildeki linkten yedi gün deneyin."], SON, M)
    assert any("Müşteri" in x for x in h) and any("soru" in x for x in h)
    assert any("kapanış" in x for x in h) and any("yedi gün" in x for x in h)
    assert ses.cesit_sorunu(["Kuaför firmanız var ama siteniz yok mu?", "x", "y"], [], M)


def test_farkli_acilis_gecer():
    assert ses.cesit_sorunu(["Ajans üç hafta dedi, biz üç dakikada kurduk.", "x", "Esnaf bir dostunuza gönderin."], SON, M) == []
