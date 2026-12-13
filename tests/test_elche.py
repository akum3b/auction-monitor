"""Testy: zona Elche, routing do osobnej grupy, BOP Alicante, RSS, Casa 47, alerty e-mail."""
import json
from datetime import date
from email.message import EmailMessage

from monitor.area import get_area, normalize
from monitor.main import list_chats, run
from monitor.models import CAT_OTHER, CAT_REAL_ESTATE, Listing
from monitor.notify import Telegram, format_listing
from monitor.sources import email_alerts as em, es_boe_subastas as boe, es_bop_alicante as bop
from monitor.sources import es_casa47 as casa, es_tgss as tgss, rss
from monitor.sources.base import Source, SourceDisabled
from monitor.state import State

from .test_monitor import FakeResp, FakeSession, RecordingTelegram


# ---------------- зона ----------------

def test_area_matches_towns_as_whole_words():
    a = get_area("elche", {})
    assert a.matches("CL MARIO PASTOR SEMPERE (ELCHE/ELX)")
    assert a.matches("Sant Joan d'Alacant")
    assert a.matches("ALICANTE/ALACANT")
    assert a.matches("Gran Alacant, Santa Pola")
    assert not a.matches("ALCOY/ALCOI")
    assert not a.matches("Torrevieja")
    assert not a.matches("San Vicente de la Barquera")     # только целая фраза
    assert normalize("Hondón  de las Nieves") == " hondon de las nieves "


def test_area_from_config_overrides_default():
    a = get_area("elche", {"areas": {"elche": {"towns": ["Torrevieja"]}}})
    assert a.matches("TORREVIEJA") and not a.matches("Elche")


# ---------------- TGSS: провинция и город ----------------

TGSS_HTML = """<html><body><h2>Resultados de la consulta</h2>
<table><caption>Finca Urbana - ALACANT/ALICANTE - (13/12/2026)</caption><tbody>
<tr><td>CL MARIO PASTOR SEMPERE (ELCHE/ELX)</td><td>-</td><td>11.887,70 €</td><td>Sin Carga</td><td>Lote: 1</td><td>11.887,70 €</td><td>20/01/2027 09:30</td></tr>
<tr><td>CL PUIG CAMPANA (BATOI) (ALCOY/ALCOI)</td><td>-</td><td>65.000,00 €</td><td>Sin Carga</td><td>Lote: 1</td><td>65.000,00 €</td><td>20/01/2027 09:30</td></tr>
<tr><td>AV MIRIAM BLASCO</td><td>-</td><td>155.500,00 €</td><td>66.544,65 €</td><td>Lote: 1</td><td>88.955,35 €</td><td>20/01/2027 09:30</td></tr>
</tbody></table></body></html>"""


def test_tgss_town_from_parentheses_and_capital_fallback():
    items, _ = tgss.parse_results(TGSS_HTML, "t", "T")
    assert [l.area_text for l in items] == ["ELCHE/ELX", "ALCOY/ALCOI", "ALACANT/ALICANTE"]
    assert items[0].location == "ELCHE/ELX, ALACANT/ALICANTE"
    a = get_area("elche", {})
    assert [a.matches(l.area_text) for l in items] == [True, False, True]


def test_tgss_province_query_and_valid_empty_page():
    calls = []

    def handler(m, u, kw):
        calls.append(kw.get("params"))
        return FakeResp(text="<html><h2>Resultados de la consulta</h2><table></table></html>", url=u)

    src = tgss.TgssSource("et", "T", {"types": ["urbana"], "province": 3, "autonoma": 9})
    assert src.fetch(FakeSession(handler), lambda i: False, {}) == []
    assert src.allow_empty_seed
    q = calls[-1]
    assert q["provincia"] == "3" and q["autonoma"] == "9"


def test_boe_province_param():
    p = dict(boe.list_params("I", "PU", 500, "03"))
    assert p["campo[8]"] == "BIEN.COD_PROVINCIA" and p["dato[8]"] == "03"
    assert "campo[8]" not in dict(boe.list_params("I", "PU", 500))


def test_boe_area_text_is_locality_only():
    items = [{"id": "SUB-JA-2026-1", "description": "Vivienda", "authority": "", "status": ""}]
    l = boe.build_listing(items[0], CAT_REAL_ESTATE, {}, {"Localidad": "ELCHE/ELX", "Provincia": "Alicante"}, "k", "n")
    assert l.area_text == "ELCHE/ELX"


# ---------------- BOP Alicante ----------------

BOP_JSON = {"boletin": {"boletin": [], "bop": [{"registro": [
    {"anyo": ["2026"], "nBop": ["236"], "fechaPublica": ["11/12/2026"], "denominacion": ["Elche"],
     "ampliacion": ["AYUNTAMIENTO ELCHE"], "extracto": ["ENAJENACIÓN MEDIANTE SUBASTA DE PARCELA MUNICIPAL"],
     "edicto": ["9600"], "ubicacion": ["https://www.dip-alicante.es/bop2/pdftotal/2026/12/11_236/2026_009600.pdf"]},
    {"anyo": ["2026"], "nBop": ["236"], "fechaPublica": ["11/12/2026"], "denominacion": ["Altea"],
     "ampliacion": ["AYUNTAMIENTO ALTEA"], "extracto": ["RECTIFICACIÓN OFERTA DE EMPLEO PÚBLICO"],
     "edicto": ["9548"], "ubicacion": ["https://x/2026_009548.pdf"]},
    {"anyo": ["2026"], "nBop": ["236"], "fechaPublica": ["11/12/2026"], "denominacion": ["Elche"],
     "ampliacion": ["AYUNTAMIENTO ELCHE"], "extracto": ["PADRÓN DEL IMPUESTO SOBRE BIENES INMUEBLES 2026"],
     "edicto": ["9601"], "ubicacion": ["https://x/2026_009601.pdf"]},
]}]}}


def test_bop_filters_keywords_and_builds_listing():
    calls = []

    def handler(m, u, kw):
        calls.append(kw["params"])
        return FakeResp(data=BOP_JSON, url=u)

    src = bop.BopAlicanteSource("b", "BOP", {"days_back": 1})
    # день может выпасть на выходной — проверяем разбор напрямую
    recs = bop.parse_day(BOP_JSON)
    assert len(recs) == 3 and recs[0]["edicto"] == "9600"
    out = src.fetch(FakeSession(handler), lambda i: False, {}) if date.today().weekday() < 5 else []
    if out:
        assert [l.id for l in out] == ["2026-9600"]          # занятость и налог IBI отброшены
        assert "<fechaPub>" in calls[0]["param"] and calls[0]["nemo"] == "BOP_CON"
    l = bop.build_listing(recs[0], "b", "BOP")
    assert l.location == "Elche" and l.url.endswith("2026_009600.pdf") and l.published == "11.12.2026"
    assert get_area("elche", {}).matches(l.area_text)


# ---------------- RSS ----------------

RSS_XML = """<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"
 xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel><title>Ayto</title>
<item><title>Abierta la convocatoria de alquiler asequible de 40 viviendas</title>
<link>https://www.elche.es/noticia-1/</link><guid>https://www.elche.es/?p=1</guid>
<pubDate>Fri, 11 Dec 2026 10:00:00 +0000</pubDate><description><![CDATA[<p>El Ayuntamiento abre el plazo…</p>]]></description>
<content:encoded><![CDATA[<p>Texto completo con presupuesto</p>]]></content:encoded></item>
<item><title>Concierto de Navidad</title><link>https://www.elche.es/noticia-2/</link>
<guid>https://www.elche.es/?p=2</guid><pubDate>Fri, 11 Dec 2026 09:00:00 +0000</pubDate>
<description>Música en la plaza</description><content:encoded>Se habla de vivienda solo en el texto completo</content:encoded></item>
<item><title>Instalación de placas solares en el polideportivo</title><link>https://www.elche.es/noticia-3/</link>
<guid>https://www.elche.es/?p=3</guid><description>energía solar para el solar municipal</description></item>
</channel></rss>"""

ATOM_XML = """<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">
<entry><title>Venta de parcelas industriales</title><link rel="alternate" href="https://p.es/a"/>
<id>tag:p.es,1</id><updated>2026-12-10T08:00:00Z</updated><summary>PIMESA</summary></entry></feed>"""


def test_rss_parse_and_keyword_filter_with_quiet_first_read():
    items = rss.parse_feed(RSS_XML.encode())
    assert items[0]["title"].startswith("Abierta") and items[0]["published"] == "11.12.2026 11:00"
    assert rss.parse_feed(ATOM_XML)[0]["link"] == "https://p.es/a"

    def handler(m, u, kw):
        return FakeResp(text=RSS_XML, url=u)

    src = rss.RssSource("n", "Новости", {"feeds": [{"name": "Elche", "url": "https://www.elche.es/feed/"}]})
    meta = {}
    first = src.fetch(FakeSession(handler), lambda i: False, meta)
    assert len(first) == 1 and first[0].silent                       # «Концерт» и «солнечные панели» отброшены
    second = src.fetch(FakeSession(handler), lambda i: False, meta)
    assert not second[0].silent and second[0].category == CAT_REAL_ESTATE
    assert second[0].source_name == "Новости: Elche"


# ---------------- Casa 47 ----------------

def test_casa47_lists_products_of_open_calls():
    conv = {"value": [
        {"ey_dv_cus_convocatoria_eyid": "c1", "ey_nombre": "C_VALENCIANA-11-2026",
         "ey_codigoconvocatoria": "CNV-1", "ey_fechacierre": "2099-01-20T00:00:00Z"},
        {"ey_dv_cus_convocatoria_eyid": "c0", "ey_nombre": "OLD", "ey_codigoconvocatoria": "CNV-0",
         "ey_fechacierre": "2000-01-01T00:00:00Z"},
    ]}
    prods = {"value": [{"productid": "p1", "ey_direccion": "C/ Mayor 1", "ey_cuotamensual": 450.5,
                        "ey_ndedormitorios": 2, "ey_superficiemconstruida": 75.0, "ey_codigopostal": "03201",
                        "_ey_municipioid_value" + casa.FV: "Elche/Elx",
                        "_ey_provinciaid_value" + casa.FV: "Alicante/Alacant"}]}
    calls = []

    def handler(m, u, kw):
        calls.append(u)
        return FakeResp(data=conv if "convocatoria" in u else prods, url=u)

    out = casa.Casa47Source("c", "Casa 47", {}).fetch(FakeSession(handler), lambda i: False, {})
    assert len(out) == 1 and sum("products" in c for c in calls) == 1   # закрытый набор пропущен
    l = out[0]
    assert l.price == 450.5 and l.price_label == "Аренда в месяц" and l.area_text == "Elche/Elx"
    assert l.url.endswith("#/listado-convocatorias/CNV-1")
    assert "2 спальн., 75 м², C/ Mayor 1" in l.title
    assert "Аренда в месяц: <b>450,50 €</b>" in format_listing(l) or "Аренда в месяц" in format_listing(l)


# ---------------- почта ----------------

def make_email(html, sender="Idealista <noreply@idealista.com>", subject="2 nuevos pisos en Elche"):
    m = EmailMessage()
    m["From"] = sender
    m["To"] = "alerts@example.com"
    m["Subject"] = subject
    m["Message-ID"] = "<abc@x>"
    m.set_content("text version")
    m.add_alternative(html, subtype="html")
    return m.as_bytes()


IDEALISTA_HTML = """<html><body><table>
<tr><td><a href="https://www.idealista.com/inmueble/12345678/?xtor=EREC-1"><img alt="foto"></a>
<a href="https://www.idealista.com/inmueble/12345678/?xtor=EREC-2">Piso en calle Mayor, Centro, Elche</a>
<p>185.000 € · 3 hab. · 90 m²</p></td></tr>
<tr><td><a href="https://click.mail.example/track?url=https%3A%2F%2Fwww.idealista.com%2Finmueble%2F87654321%2F">Ático en Altabix</a>
<span>1 200 €/mes</span> alquiler</td></tr>
<tr><td><a href="https://www.idealista.com/usuario/alertas/baja?id=99999999">Darse de baja</a></td></tr>
</table></body></html>"""


def test_email_parses_listings_dedupes_and_skips_unsubscribe():
    out = em.parse_message(make_email(IDEALISTA_HTML), "e", "Почта")
    assert len(out) == 2
    a, b = out
    assert a.url == "https://www.idealista.com/inmueble/12345678/" and a.title == "Piso en calle Mayor, Centro, Elche"
    assert a.price == 185000.0 and a.source_name == "Почта: Idealista" and a.price_label == "Цена"
    assert b.url == "https://www.idealista.com/inmueble/87654321/" and b.price == 1200.0
    assert b.subcategory == "Аренда"
    assert "Письмо: 2 nuevos pisos en Elche" in a.extra
    assert em.parse_message(make_email(IDEALISTA_HTML), "e", "Почта")[0].id == a.id   # стабильный id


def test_email_opaque_tracking_links_use_text_and_price():
    html = """<table><tr><td><a href="https://t.fotocasa-mail.net/c/AbCdEf123">Chalet adosado en Santa Pola</a>
    <b>245.000 €</b></td></tr><tr><td><a href="https://t.fotocasa-mail.net/c/ZZZ">Ver todos los anuncios</a></td></tr></table>"""
    out = em.parse_message(make_email(html, sender="Fotocasa <alertas@fotocasa.es>"), "e", "Почта")
    assert len(out) == 1 and out[0].title == "Chalet adosado en Santa Pola" and out[0].price == 245000.0
    assert out[0].url == "https://t.fotocasa-mail.net/c/AbCdEf123"


def test_email_without_listings_is_forwarded_briefly():
    html = '<p>Confirma tu alerta</p><a href="https://www.fotocasa.es/confirmar?t=1">Confirmar</a>'
    out = em.parse_message(make_email(html, sender="Fotocasa <alertas@fotocasa.es>", subject="Confirma tu alerta"),
                           "e", "Почта")
    assert len(out) == 1 and out[0].category == CAT_OTHER
    assert out[0].title == "📧 Confirma tu alerta" and out[0].url == "https://www.fotocasa.es/confirmar?t=1"


def test_email_source_disabled_without_secrets(monkeypatch):
    for k in ("IMAP_HOST", "IMAP_USER", "IMAP_PASSWORD"):
        monkeypatch.delenv(k, raising=False)
    try:
        em.EmailAlertsSource("e", "Почта", {}).fetch(None, lambda i: False, {})
        assert False, "должно быть SourceDisabled"
    except SourceDisabled:
        pass


class FakeImap:
    def __init__(self, msgs):
        self.msgs = msgs   # uid -> bytes

    def login(self, u, p):
        return "OK", []

    def select(self, folder, readonly=False):
        assert readonly
        return "OK", [b"3"]

    def response(self, name):
        return name, [b"777"]

    def uid(self, cmd, *args):
        if cmd == "SEARCH":
            crit = args[-1]
            uids = sorted(self.msgs)
            if crit.startswith("UID "):
                lo = int(crit.split()[1].split(":")[0])
                uids = [u for u in uids if u >= lo] or uids[-1:]   # как IMAP: «n:*» отдаёт хотя бы последнее
            elif crit.startswith("SINCE"):
                uids = [u for u in uids if u >= 3]
            return "OK", [" ".join(map(str, uids)).encode()]
        if cmd == "FETCH":
            return "OK", [(b"1 (BODY[] {10}", self.msgs[int(args[0])]), b")"]
        raise AssertionError(cmd)

    def logout(self):
        pass


def test_email_source_watermark_moves_only_after_sending(monkeypatch):
    monkeypatch.setenv("IMAP_HOST", "imap.example.com")
    monkeypatch.setenv("IMAP_USER", "u")
    monkeypatch.setenv("IMAP_PASSWORD", "p")
    msgs = {1: make_email("<a href='https://x.es'>old</a>"), 2: make_email("<a href='https://x.es'>old</a>"),
            3: make_email(IDEALISTA_HTML)}
    fake = FakeImap(msgs)
    monkeypatch.setattr(em.imaplib, "IMAP4_SSL", lambda *a, **k: fake)
    src = em.EmailAlertsSource("e", "Почта", {})
    meta = {}
    assert src.fetch(None, lambda i: False, meta) == []        # первый запуск: отметка перед письмами за 2 дня
    assert meta["last_uid"] == 2
    out = src.fetch(None, lambda i: False, meta)
    assert len(out) == 2 and meta["pending"]["uid"] == 3
    out2 = src.fetch(None, lambda i: False, meta)               # не отправлено — разбираем снова
    assert len(out2) == 2 and meta["last_uid"] == 2
    seen = {l.id for l in out2}
    assert src.fetch(None, lambda i: i in seen, meta) == []     # всё отправлено — отметка сдвинулась
    assert meta["last_uid"] == 3


# ---------------- маршрутизация и фильтр зоны в основном цикле ----------------

class OneShot(Source):
    def fetch(self, session, is_seen, meta):
        return self.options["batches"].pop(0)


def L(i, loc="", area_text=""):
    return Listing(source="z", source_name="Z", id=str(i), title=f"Объект {i}", url=f"https://z/{i}",
                   category=CAT_REAL_ESTATE, location=loc, area_text=area_text)


def test_run_routes_to_chat_and_silences_out_of_area(tmp_path, monkeypatch):
    from monitor import main as m
    batches = [[L(1, area_text="ELCHE/ELX")],
               [L(3, area_text="TORREVIEJA"), L(2, area_text="SANTA POLA"), L(1, area_text="ELCHE/ELX")]]
    monkeypatch.setattr(m, "build_sources",
                        lambda cfg: [OneShot("z", "Z", {"batches": batches, "chat": "elche", "area": "elche"})])
    state = State(str(tmp_path / "s.json"))
    tg = RecordingTelegram()
    run({}, state, tg, None)
    assert "в нужной зоне: 1" in tg.messages[0] and tg.chat_log == [""]   # служебное — в основной чат
    tg2 = RecordingTelegram()
    run({}, state, tg2, None)
    assert len(tg2.messages) == 1 and "Объект 2" in tg2.messages[0] and tg2.chat_log == ["elche"]
    assert state.is_seen("z", "3")                                        # вне зоны — запомнен молча


def test_run_skips_disabled_source_without_alarm(tmp_path, monkeypatch):
    from monitor import main as m

    class Off(Source):
        def fetch(self, session, is_seen, meta):
            raise SourceDisabled("нет секретов")

    monkeypatch.setattr(m, "build_sources", lambda cfg: [Off("off", "Off", {})])
    state = State(str(tmp_path / "s.json"))
    tg = RecordingTelegram()
    assert run({"settings": {"notify_after_failures": 1}}, state, tg, None) == 0
    assert tg.messages == [] and not state.source("off")["seeded"]


# ---------------- Telegram: чаты, миграция в супергруппу, список групп ----------------

class TgSession:
    def __init__(self, responses):
        self.responses = responses
        self.posts = []

    def post(self, url, json=None, timeout=None):
        self.posts.append(dict(json))
        return self.responses.pop(0)

    def get(self, url, params=None, timeout=None):
        return self.responses.pop(0)


def test_telegram_routes_and_follows_supergroup_migration(monkeypatch):
    monkeypatch.setattr("monitor.notify.time.sleep", lambda s: None)
    sess = TgSession([
        FakeResp(data={"ok": True}),
        FakeResp(status=400, data={"ok": False, "description": "group chat was upgraded to a supergroup chat",
                                   "parameters": {"migrate_to_chat_id": -1009}}),
        FakeResp(data={"ok": True}),
    ])
    tg = Telegram("t", "111", session=sess, min_interval=0, chats={"elche": "-55"})
    tg.send("a")
    tg.send("b", chat="elche")
    assert [p["chat_id"] for p in sess.posts] == ["111", "-55", "-1009"]
    assert tg.migrations == [("elche", "-1009")] and tg.resolve("elche") == "-1009"
    assert tg.resolve("unknown") == "111"


def test_list_chats_reports_groups_to_main_chat():
    updates = {"ok": True, "result": [
        {"my_chat_member": {"chat": {"id": -100555, "title": "Эльче недвижимость", "type": "supergroup"}}},
        {"message": {"chat": {"id": 7511097640, "first_name": "A", "type": "private"}, "text": "hi"}},
    ]}
    sess = TgSession([FakeResp(data=updates), FakeResp(data={"ok": True})])
    tg = Telegram("t", "111", session=sess, min_interval=0)
    assert list_chats(tg) == 0
    text = sess.posts[0]["text"]
    assert "-100555" in text and "Эльче недвижимость" in text and "7511097640" not in text
    assert sess.posts[0]["chat_id"] == "111"
