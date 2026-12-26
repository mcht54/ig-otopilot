"""Taraf videolarının örnek kartlarını üretir (kare, 1080×1080 jpg). Elle çalıştırılır; hat hazır jpg'leri kullanır.
Kullanım (depo kökünden):  python sablon/taraf/uret_gorsel.py [marka/ad ...]
Kartlardaki yorum, puan, ad ve mesajlar uydurma örnektir; bu yüzden her kartta "ÖRNEK" etiketi vardır (kaldırmayın).
Önemli içerik karenin %33–60 yüksekliğinde durur: kapakta üst yarının altı ve alt yarının başı soru bandıyla örtülür."""
from __future__ import annotations

import base64
import html
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

KOK = Path(__file__).resolve().parents[2]
BURA = KOK / "sablon" / "taraf"
e = html.escape


def veri(yol: Path, tur: str = "image/jpeg") -> str:
    return f"data:{tur};base64," + base64.b64encode(yol.read_bytes()).decode()


def foto(ad: str) -> str:
    return veri(BURA / ad)


CSS = """
@font-face{font-family:M;src:url(%s);font-weight:100 900}@font-face{font-family:C;src:url(%s)}@font-face{font-family:V;src:url(%s)}
*{box-sizing:border-box;margin:0}body{width:540px;height:540px;overflow:hidden;font-family:M;color:#16181d;position:relative;background:#e9ecef}
.zemin{position:absolute;inset:-14px;background-size:cover;background-position:center;filter:blur(5px) brightness(.72)}
.orta{position:absolute;left:34px;right:34px;top:252px;transform:translateY(-50%%)}
.ornek{position:absolute;right:16px;top:calc(100%% + 10px);font-size:12px;font-weight:700;letter-spacing:.08em;background:rgba(255,255,255,.85);color:#444;padding:4px 9px;border-radius:7px}
.k{background:#fff;border-radius:22px;padding:24px 26px;box-shadow:0 18px 50px rgba(0,0,0,.28)}
.yildiz{color:#f5a800;font-size:40px;letter-spacing:2px;line-height:1}.yildiz i{color:#d5d8dd;font-style:normal}
.kisi{display:flex;gap:14px;align-items:center;font-weight:700;font-size:21px;margin-bottom:10px}
.av{width:50px;height:50px;border-radius:50%%;display:grid;place-items:center;color:#fff;font-weight:800;font-size:22px;background:#5c6b7a}
.yorum{font-size:25px;line-height:1.32;font-weight:500;margin-top:10px}
.cevap{margin-top:16px;border-left:5px solid #C8102E;background:#f6f7f9;border-radius:0 12px 12px 0;padding:13px 16px;font-size:21px;line-height:1.32;font-weight:500}.cevap b{display:block;font-size:17px;margin-bottom:3px}
.kagit{background:linear-gradient(180deg,#fffdf8,#f8f0e2);border:1px solid #d9bf8a;outline:1px solid #e6d3ab;outline-offset:-10px;padding:42px 34px;text-align:center;font-family:C;box-shadow:0 20px 50px rgba(20,8,4,.45);color:#4a2a22}
.kagit{font-feature-settings:'lnum' 1}.kagit p{font-size:38px;line-height:1.16}.kagit .kucuk{font-size:27px;opacity:.8;margin-top:10px}.kagit .imza{font-family:V;font-size:66px;line-height:1.1;color:#7A1F2B}
.bal{max-width:88%%;padding:15px 19px 12px;border-radius:20px;font-size:27px;line-height:1.28;font-weight:500;margin-bottom:13px;box-shadow:0 2px 5px rgba(0,0,0,.14);width:fit-content}
.bal small{display:block;text-align:right;font-size:15px;opacity:.55;margin-top:3px}.gel{background:#fff;border-bottom-left-radius:5px}.git{background:#d6f5c6;margin-left:auto;border-bottom-right-radius:5px}
.puan{display:flex;align-items:center;gap:22px}.puan b{font-size:92px;line-height:.95;font-weight:800;letter-spacing:-.03em}.puan span{font-size:28px;font-weight:700;display:block;margin-top:8px}
.tel{position:absolute;left:50%%;transform:translateX(-50%%);border:9px solid #15161a;border-radius:38px;overflow:hidden;box-shadow:0 22px 60px rgba(0,0,0,.4);background:#15161a}.tel img{display:block;width:100%%}
.satir{display:flex;justify-content:space-between;gap:14px;font-size:27px;font-weight:600;padding:13px 0;border-bottom:1px solid #e6e8ec}.satir:last-child{border:0}
h3{font-size:27px;font-weight:800;margin-bottom:8px}.dugme{display:inline-block;margin-top:14px;background:#1b6fd8;color:#fff;font-weight:700;font-size:23px;border-radius:999px;padding:11px 22px}
.tabela{font-weight:900;text-align:center;line-height:1.05;padding:34px 20px;border-radius:14px}
""" % (veri(KOK / "fontlar/Montserrat.ttf", "font/ttf"), veri(KOK / "fontlar/CormorantGaramond-SemiBold.ttf", "font/ttf"), veri(KOK / "fontlar/GreatVibes-Regular.ttf", "font/ttf"))


def z(ad: str) -> str:
    return f'<div class="zemin" style="background-image:url({foto(ad)})"></div>'


def yil(n: int) -> str:
    return f'<div class="yildiz">{"★" * n}<i>{"★" * (5 - n)}</i></div>'


def yorum(ad, n, metin, cevap=None, renk="#5c6b7a", zemin="kaynak/mutfak.jpg", isaret=""):
    c = f'<div class="cevap"><b>İşletmenin yanıtı</b>{e(cevap)}</div>' if cevap else ""
    return z(zemin) + f'<div class="orta"><div class="k"><div class="kisi"><div class="av" style="background:{renk}">{ad[0]}</div>{e(ad)}{isaret}</div>{yil(n)}<div class="yorum">{e(metin)}</div>{c}</div></div>'


def puan(isletme, p, adet, zemin):
    return z(zemin) + f'<div class="orta"><div class="k"><h3>{e(isletme)}</h3><div class="puan"><b>{p}</b><div>{yil(round(float(p.replace(",", "."))))}<span>{e(adet)}</span></div></div></div></div>'


def not_(zemin, *satir, imza=None, kucuk=None):
    ic = (f'<div class="imza">{e(imza)}</div>' if imza else "") + "".join(f"<p>{e(s)}</p>" for s in satir) + (f'<p class="kucuk">{e(kucuk)}</p>' if kucuk else "")
    return z(zemin) + f'<div class="orta"><div class="kagit">{ic}</div></div>'


def sohbet(*m, zemin=None, renk="#e6ddd2"):
    ic = "".join(f'<div class="bal {y}">{e(t)}<small>{s}</small></div>' for y, t, s in m)
    return (z(zemin) if zemin else f'<div style="position:absolute;inset:0;background:{renk}"></div>') + f'<div class="orta">{ic}</div>'


def telefon(ekran, zemin, ust=70, en=300):
    return z(zemin) + f'<div class="tel" style="top:{ust}px;width:{en}px"><img src="{foto(ekran)}"></div>'


def kart(zemin, ic):
    return z(zemin) + f'<div class="orta"><div class="k">{ic}</div></div>'


def tabela(metin, alt, stil, zemin="kaynak/usta.jpg"):
    return z(zemin) + f'<div class="orta"><div class="tabela" style="{stil}">{e(metin)}<div style="font-size:26px;font-weight:700;margin-top:10px;opacity:.9">{e(alt)}</div></div></div>'


def izgara(ad, takipci, fotolar):
    k = "".join(f'<i style="aspect-ratio:1;background:url({foto(f)}) center/cover"></i>' for f in fotolar)
    return f'<div style="position:absolute;inset:0;background:#fff"></div><div style="position:absolute;left:0;right:0;top:112px;padding:0 24px"><div style="display:flex;gap:18px;align-items:center;margin-bottom:16px"><div class="av" style="width:78px;height:78px;font-size:34px;background:linear-gradient(45deg,#f0a13a,#c62f6e)">{ad[0].upper()}</div><div><b style="font-size:27px">{e(ad)}</b><div style="font-size:25px;font-weight:700;margin-top:3px">{e(takipci)}</div></div></div></div><div style="position:absolute;left:0;right:0;top:214px;display:grid;grid-template-columns:repeat(3,1fr);gap:4px">{k}</div>'


D, S = "davetiyeler/", "sgb/"
TAKVIM = "".join(f'<span style="padding:11px 0;text-align:center;border-radius:12px;font-weight:700;font-size:23px;{st}">{t}</span>' for t, st in
                 [("10.00", "background:#eee;color:#aaa"), ("11.30", "background:#eee;color:#aaa"), ("13.00", "background:#fde8dc;color:#b84300"), ("14.30", "background:#C60001;color:#fff"), ("16.00", "background:#fde8dc;color:#b84300"), ("17.30", "background:#eee;color:#aaa")])
KARTLAR = {
    # Davetiyeler
    "davetiyeler/not-cocuksuz": lambda: not_(D + "bordo.jpg", "Gecemizi yetişkin misafirlerimizle kutlayacağız.", kucuk="Anlayışınız için teşekkür ederiz"),
    "davetiyeler/not-iban": lambda: not_(D + "yesil.jpg", "Hediye için", "IBAN: TR00 0000 0000…", kucuk="Zeynep ve Ali"),
    "davetiyeler/not-aile": lambda: not_(D + "siyah-altin.jpg", kucuk="Fatma ve Hasan'ın kızı   ·   Emine ve Osman'ın oğlu", imza="Zeynep & Ali"),
    "davetiyeler/not-cift": lambda: not_(D + "pudra.jpg", imza="Zeynep & Ali", kucuk="evleniyoruz"),
    "davetiyeler/not-klasik": lambda: not_(D + "bordo2.jpg", "Bu mutlu günümüzde sizleri de aramızda görmekten onur duyarız."),
    "davetiyeler/not-esprili": lambda: not_(D + "cicekli.jpg", "Yemek bizden, oyun havası sizden.", kucuk="Topuklu yerine yedek ayakkabı getirin"),
    "davetiyeler/not-pano": lambda: not_(D + "lacivert.jpg", "Tüm mesai arkadaşlarımız davetlidir", kucuk="Pazarlama katı, pano"),
    "davetiyeler/sohbet-nisan": lambda: sohbet(("git", "Teyzecim cumartesi nişanımız var, bekliyoruz 😊", "19:42"), ("gel", "Ay çok sevindim, geliriz tabii!", "19:44")),
    "davetiyeler/dijital": lambda: telefon("kaynak/ekran-dijital.jpg", D + "pudra.jpg", 36, 292),
    # Sapanca Güvenilir Bungalov
    "sgb/sohbet-kapora": lambda: sohbet(("gel", "Yerinizi ayırmam için kapora gerekiyor.", "14:05"), ("git", "Önce belgenizi görebilir miyim?", "14:06"), zemin=S + "veranda.jpg"),
    "sgb/sohbet-iptal": lambda: sohbet(("git", "Çocuk hastalandı, gelemiyoruz. Kaporayı iade eder misiniz?", "09:12"), zemin=S + "a-frame.jpg"),
    "sgb/sohbet-yandi": lambda: sohbet(("gel", "Oda size ayrıldı, başka misafir almadık.", "09:20"), zemin=S + "salon.jpg"),
    "sgb/ilan-fiyatli": lambda: kart(S + "veranda.jpg", '<h3>Bungalov ilanı</h3><div class="satir"><span>Hafta içi, gecelik</span><b>0.000 ₺</b></div><div class="satir"><span>Hafta sonu, gecelik</span><b>0.000 ₺</b></div>'),
    "sgb/ilan-sorulsun": lambda: kart(S + "orman-ev.jpg", '<h3>Bungalov ilanı</h3><div class="yorum" style="font-size:34px;font-weight:700">Fiyat bilgisi için mesaj atın</div>'),
    "sgb/platform": lambda: kart(S + "salon.jpg", '<h3>Tatil platformu</h3>' + yil(4) + '<div class="yorum">Yorumlar ve ödeme aynı yerde</div><span class="dugme">Müsaitliği gör</span>'),
    "sgb/arama": lambda: kart(S + "a-frame.jpg", '<h3 style="text-align:center">Aranıyor…</h3><div style="text-align:center;font-size:36px;font-weight:800">Bungalov işletmesi</div><div style="margin:16px auto 0;width:76px;height:76px;border-radius:50%;background:#1fa855;display:grid;place-items:center"><svg width="38" height="38" viewBox="0 0 24 24" fill="#fff"><path d="M6.6 10.8a15 15 0 0 0 6.6 6.6l2.2-2.2c.3-.3.7-.4 1-.2 1.200.4 2.400.6 3.600.6.6 0 1 .4 1 1V20c0 .6-.4 1-1 1A17 17 0 0 1 3 4c0-.6.4-1 1-1h3.500c.6 0 1 .4 1 1 0 1.200.2 2.400.6 3.600.1.300 0 .7-.2 1z"/></svg></div>'),
    # Site Mucidi
    "sitemucidi/instagram": lambda: izgara("ornek.usta", "4.820 takipçi", ["kaynak/usta.jpg", "kaynak/tirnak.jpg", "kaynak/kebap.jpg", "kaynak/mutfak.jpg", "kaynak/usta.jpg", "kaynak/tirnak.jpg"]),
    "sitemucidi/site-usta": lambda: telefon("kaynak/ekran-yerel-hizmet-vizyon.jpg", "kaynak/usta.jpg", 40, 330),
    "sitemucidi/site-restoran": lambda: telefon("kaynak/ekran-restoran-kafe-yalin.jpg", "kaynak/kebap.jpg", 40, 330),
    "sitemucidi/site-acik": lambda: telefon("kaynak/ekran-guzellik-bakim-yalin.jpg", "kaynak/tirnak.jpg", 40, 330),
    "sitemucidi/site-koyu": lambda: telefon("kaynak/ekran-neon.jpg", "kaynak/mutfak.jpg", 40, 330),
    "sitemucidi/fiyatli": lambda: kart("kaynak/tirnak.jpg", '<h3>Fiyat listesi</h3><div class="satir"><span>Manikür</span><b>000 ₺</b></div><div class="satir"><span>Kalıcı oje</span><b>000 ₺</b></div><div class="satir"><span>Cilt bakımı</span><b>000 ₺</b></div>'),
    "sitemucidi/fiyat-sorun": lambda: kart("kaynak/usta.jpg", '<h3>Tamir ve montaj</h3><div class="yorum" style="font-size:33px;font-weight:700">Fiyat için bizi arayın</div><span class="dugme" style="background:#C60001">Teklif isteyin</span>'),
    "sitemucidi/arama-gelen": lambda: kart("kaynak/usta.jpg", '<div style="text-align:center"><h3 style="opacity:.6">Gelen arama</h3><div style="font-size:40px;font-weight:800">Müşteri</div><div style="display:flex;justify-content:center;gap:70px;margin-top:18px"><i style="width:74px;height:74px;border-radius:50%;background:#e23b30"></i><i style="width:74px;height:74px;border-radius:50%;background:#1fa855"></i></div></div>'),
    "sitemucidi/randevu": lambda: kart("kaynak/tirnak.jpg", f'<h3>Randevu saatini seçin</h3><div style="display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin-top:12px">{TAKVIM}</div>'),
    "sitemucidi/sohbet-musteri": lambda: sohbet(("gel", "Merhaba, kombiden su damlıyor. Fotoğrafını atıyorum.", "15:31"), ("git", "Gördüm, bugün uğrarım.", "15:33")),
    "sitemucidi/sohbet-gece": lambda: sohbet(("gel", "Yarın için yeriniz var mı?", "23:47"), ("git", "Var, buyurun 👍", "23:48"), renk="#26313a"),
    "sitemucidi/sohbet-sabah": lambda: sohbet(("gel", "Yarın için yeriniz var mı?", "23:47"), ("git", "Günaydın, evet var.", "09:02")),
    "sitemucidi/tabela-isikli": lambda: tabela("OTO TAMİR", "AÇIK", "background:#120f1f;color:#ffd36a;font-size:62px;border:6px solid #ffb21a;box-shadow:0 0 60px rgba(255,170,20,.75),inset 0 0 40px rgba(255,170,20,.25);text-shadow:0 0 22px rgba(255,190,60,.9)"),
    "sitemucidi/tabela-usta": lambda: tabela("Kemal Usta", "Oto Tamir", "background:#f7f1e3;color:#1d3b6e;font-size:60px;border:8px solid #1d3b6e;box-shadow:0 18px 50px rgba(0,0,0,.45)"),
    "sitemucidi/tabela-marka": lambda: tabela("PİSTON", "Garaj", "background:#C60001;color:#fff;font-size:76px;letter-spacing:.04em;box-shadow:0 18px 50px rgba(0,0,0,.45)"),
    "sitemucidi/sayfa-menu": lambda: kart("kaynak/mutfak.jpg", '<h3 style="opacity:.55">Menü</h3>' + "".join(f'<div class="satir" style="padding:9px 0"><span>{t}</span><b style="color:#C60001">›</b></div>' for t in ("Hizmetler", "Galeri", "Sık sorulanlar", "İletişim"))),
    "sitemucidi/sohbet-yegen": lambda: sohbet(("git", "Yeğenim, sitedeki telefonu değiştirir misin?", "11:20"), ("gel", "Amca sınavım var, hafta sonu bakarım", "18:05")),
    "sitemucidi/kendin-duzenle": lambda: kart("kaynak/usta.jpg", '<h3>Sitemi düzenle</h3><div style="font-size:19px;font-weight:700;opacity:.6;margin-top:8px">Telefon</div><div style="border:3px solid #C60001;border-radius:12px;padding:12px 15px;font-size:28px;font-weight:700">0500 000 00 00</div><span class="dugme" style="background:#C60001">Kaydet</span>'),
    "sitemucidi/yorum-kotu": lambda: yorum("Müşteri", 2, "İş güzel ama iki saat bekledim.", "Haklısınız, o gün sarktık. Bir sonraki gelişinizde sizi önce alalım."),
    "sitemucidi/yorum-iyi": lambda: yorum("Müşteri", 5, "Çok memnun kaldım, teşekkürler.", renk="#2c8a56", zemin="kaynak/kebap.jpg"),
    # MarkaKarnem
    "markakarnem/cok-yorum": lambda: puan("Örnek Lokanta", "4,2", "380 yorum", "kaynak/kebap.jpg"),
    "markakarnem/yuksek-puan": lambda: puan("Örnek Sofra", "5,0", "6 yorum", "kaynak/mutfak.jpg"),
    "markakarnem/kotu-cevapli": lambda: yorum("Müşteri", 1, "Yemek soğuk geldi.", "Özür dileriz, sizi yine bekleriz.", zemin="kaynak/kebap.jpg"),
    "markakarnem/kotu-cevapsiz": lambda: yorum("Müşteri", 1, "Yemek soğuk geldi.", renk="#8a4b3c"),
    "markakarnem/yorum-iste": lambda: sohbet(("git", "Memnun kaldıysanız bize kısa bir yorum yazar mısınız?", "16:10"), ("gel", "Tabii, hemen yazıyorum", "16:12")),
    "markakarnem/kendiliginden": lambda: yorum("Müşteri", 5, "Kimse istemedi, içimden geldi yazdım.", renk="#2c8a56", zemin="kaynak/usta.jpg"),
    "markakarnem/harita-acik": lambda: kart("kaynak/usta.jpg", '<h3>Örnek Oto Tamir</h3><div style="font-size:34px;font-weight:800;color:#188038">Açık</div><div class="yorum">Kapanış: 19.00</div><span class="dugme">Yol tarifi</span>'),
    "markakarnem/telefon-ara": lambda: kart("kaynak/usta.jpg", '<div style="text-align:center"><div style="font-size:26px;font-weight:600;opacity:.6">Aranıyor…</div><div style="font-size:36px;font-weight:800;margin-top:4px">Örnek Oto Tamir</div><div class="yorum">"Açık mısınız?"</div></div>'),
    "markakarnem/takipci": lambda: izgara("ornek.lokanta", "12.400 takipçi", ["kaynak/kebap.jpg", "kaynak/mutfak.jpg", "kaynak/kebap.jpg", "kaynak/mutfak.jpg", "kaynak/kebap.jpg", "kaynak/mutfak.jpg"]),
    "markakarnem/foto-kebap": lambda: f'<div style="position:absolute;inset:0;background:url({foto("kaynak/kebap.jpg")}) center/cover"></div>',
    "markakarnem/sahte-yorum": lambda: yorum("Adsız hesap", 1, "Berbat, sakın gitmeyin.", isaret='<span style="font-size:16px;opacity:.55;font-weight:600">fotoğrafsız, tek yorum</span>', renk="#9aa0a6"),
    "markakarnem/sikayet": lambda: kart("kaynak/mutfak.jpg", '<h3>Yorumu bildir</h3><div class="satir"><span>Konu dışı</span></div><div class="satir" style="color:#C8102E"><span>Sahte ya da yanıltıcı</span><b>✓</b></div><span class="dugme" style="background:#C8102E">Gönder</span>'),
    "markakarnem/arama-motoru": lambda: kart("kaynak/usta.jpg", '<div style="border:2px solid #d8dbe0;border-radius:999px;padding:14px 22px;font-size:25px;font-weight:600">yakınımdaki kombici</div><div class="yorum" style="color:#1a4fb4;font-weight:700">Örnek Kombi Servisi</div>' + yil(4).replace("40px", "28px") + '<div class="yorum" style="color:#1a4fb4;font-weight:700">Örnek Tesisat</div>'),
    "markakarnem/yapay-zeka": lambda: sohbet(("git", "Bana yakınımda iyi bir kombici öner", "10:02"), ("gel", "Yorumlarına ve sitesine göre şu iki işletmeye bakabilirsiniz…", "10:02"), renk="#eef0f4"),
    "markakarnem/akraba": lambda: yorum("Dayım", 5, "Yeğenimin dükkânı, harika!", renk="#a0642d", zemin="kaynak/kebap.jpg"),
    "markakarnem/cep": lambda: kart("kaynak/usta.jpg", '<h3>Örnek Kombi Servisi</h3><div style="font-size:42px;font-weight:800">0500 000 00 00</div><div class="yorum">Cepten yanıt verir</div>'),
    "markakarnem/sabit": lambda: kart("kaynak/mutfak.jpg", '<h3>Örnek Kombi Servisi</h3><div style="font-size:42px;font-weight:800">0264 000 00 00</div><div class="yorum">Dükkânın sabit hattı</div>'),
    "markakarnem/site": lambda: telefon("kaynak/ekran-restoran-kafe-yalin.jpg", "kaynak/kebap.jpg", 40, 330),
}
ORNEKSIZ = {"davetiyeler/dijital", "markakarnem/foto-kebap", "sitemucidi/site-usta", "sitemucidi/site-restoran", "sitemucidi/site-acik", "sitemucidi/site-koyu", "markakarnem/site"}


def main() -> None:
    sec = sys.argv[1:] or list(KARTLAR)
    with sync_playwright() as p:
        b = p.chromium.launch()
        s = b.new_page(viewport={"width": 540, "height": 540}, device_scale_factor=2)
        for ad in sec:
            s.set_content(f"<style>{CSS}</style>{KARTLAR[ad]()}")
            if ad not in ORNEKSIZ:   # kartın hemen altında: kapakta ve savunma sahnesinde kırpılmadan okunur
                s.evaluate('''() => { const o = document.createElement("div"); o.className = "ornek"; o.textContent = "ÖRNEK";
                  const k = document.querySelector(".orta"); (k || document.body).appendChild(o); if (!k) o.style.top = "150px"; }''')
            s.evaluate("document.fonts.ready")
            s.wait_for_timeout(60)
            s.screenshot(path=str(BURA / f"{ad}.jpg"), type="jpeg", quality=84)
        b.close()


if __name__ == "__main__":
    main()
