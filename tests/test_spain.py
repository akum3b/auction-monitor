import json
import re

from monitor.models import CAT_AUTO, CAT_OTHER, CAT_REAL_ESTATE
from monitor.notify import format_listing
from monitor.sources import es_boe_subastas as boe, es_boe_sumario as sumario, es_escrapalia as escr, es_tgss as tgss

from .test_monitor import FakeResp, FakeSession, fixture


# ---------------- Portal de Subastas BOE ----------------

def test_boe_parse_list_page_and_next_link():
    items, nxt = boe.parse_list_page(fixture("es_boe_list.html"))
    assert [i["id"] for i in items] == ["SUB-JA-2026-266851", "SUB-GA-2026-49690001AYSCE"]
    assert items[0]["authority"].startswith("Sección Social TI de Pamplona")
    assert items[0]["status"].startswith("Celebrándose")
    assert "RENAULT MEGANE" in items[0]["description"]
    assert nxt == "https://subastas.boe.es/subastas_ava.php?accion=Mas&id_busqueda=ABC-500-500"


def test_boe_vehicle_listing_from_details():
    items, _ = boe.parse_list_page(fixture("es_boe_list.html"))
    general = boe.parse_detail_tables(fixture("es_boe_detail_general.html"))
    goods = boe.parse_detail_tables(fixture("es_boe_detail_bienes_vehiculo.html"))
    l = boe.build_listing(items[0], CAT_AUTO, general, goods, "es_boe", "BOE")
    assert l.title == "RENAULT MEGANE SPORT TOURER DIESEL (0578JRL)"
    assert l.price == 5000.0                 # brak puja mínima -> valor subasta
    assert l.currency == "€"
    assert l.auction_start == "03.12.2026 18:00" and l.auction_end == "23.12.2026 18:00"
    assert "Тип торгов: Judicial (суд)" in l.extra
    assert "Депозит для участия: 250,00 €" in l.extra
    assert l.url == "https://subastas.boe.es/detalleSubasta.php?idSub=SUB-JA-2026-266851"
    assert "5 000 €" in format_listing(l)


def test_boe_real_estate_listing_uses_puja_minima_and_location():
    items, _ = boe.parse_list_page(fixture("es_boe_list.html"))
    goods = boe.parse_detail_tables(fixture("es_boe_detail_bienes_inmueble.html"))
    l = boe.build_listing(items[1], CAT_REAL_ESTATE, {}, goods, "es_boe", "BOE")
    assert l.price == 48180.82
    assert l.estimate == 39818.86
    assert l.location == "SAN CRISTOBAL DE ENTREVIÑAS, Zamora"
    assert "Тип торгов: Administrativa general (администрации)" in l.extra


def test_boe_fetch_details_only_for_new_and_not_on_first_run():
    list_html = fixture("es_boe_list.html").replace("Pág. siguiente", "x")

    def handler(m, u, kw):
        if "detalleSubasta" in u:
            return FakeResp(text=fixture("es_boe_detail_general.html"), url=u)
        return FakeResp(text=list_html, url=u)

    src = boe.BoeSubastasSource("es_boe", "BOE", {"types": ["V"], "states": ["EJ"]})
    sess = FakeSession(handler)
    meta = {}
    src.fetch(sess, lambda i: False, meta)                     # pierwsze uruchomienie
    assert not any("detalleSubasta" in c[1] for c in sess.calls)
    sess2 = FakeSession(handler)
    src.fetch(sess2, lambda i: i == "SUB-GA-2026-49690001AYSCE", meta)
    detail_ids = [c[2]["params"]["idSub"] for c in sess2.calls if "detalleSubasta" in c[1]]
    assert detail_ids == ["SUB-JA-2026-266851", "SUB-JA-2026-266851"]   # ver=1 i ver=3


# ---------------- Seguridad Social ----------------

def test_tgss_parse_results():
    out, has_next = tgss.parse_results(fixture("es_tgss_results.html"), "es_tgss", "TGSS")
    assert has_next
    assert len(out) == 2
    house, van = out
    assert house.category == CAT_REAL_ESTATE and van.category == CAT_AUTO
    assert house.title == "Finca Urbana: CL SANTA APOLONIA (CARIÑO)"
    assert house.price == 21730.82 and house.estimate == 21730.82
    assert house.location == "CARIÑO, A CORUÑA" and house.published == "04/12/2026"
    assert house.area_text == "CARIÑO"
    assert house.auction_start == "04/03/2027 09:30"
    assert "Номер: 1854LRF" in van.extra
    assert re.fullmatch(r"[0-9a-f]{16}", van.id)


def test_tgss_fetch_uses_session_steps_and_paginates():
    calls = []

    def handler(m, u, kw):
        calls.append(kw.get("params"))
        p = kw.get("params")
        if p is None or isinstance(p, list):            # strona główna / krok 1
            return FakeResp(text="ok", url=u)
        if p.get("pagina") == "2":
            return FakeResp(text=fixture("es_tgss_results.html").replace("Siguiente", "x"), url=u)
        return FakeResp(text=fixture("es_tgss_results.html"), url=u)

    src = tgss.TgssSource("es_tgss", "TGSS", {})
    out = src.fetch(FakeSession(handler), lambda i: False, {})
    assert calls[1] == [("opcion", "10"), ("EMB_TIPOBIEN", "0101"), ("EMB_TIPOBIEN", "0102"), ("EMB_TIPOBIEN", "0211")]
    assert calls[0] is None                          # najpierw strona główna (cookie sesji)
    assert len(calls) == 4 and len(out) == 4


# ---------------- BOE sumario ----------------

def test_boe_sumario_filters_and_categorizes():
    data = json.loads(fixture("es_boe_sumario.json"))
    kw = re.compile(sumario.DEFAULT_KEYWORDS, re.I)
    ex = re.compile(sumario.DEFAULT_EXCLUDE, re.I)
    out = sumario.parse_sumario(data, ["5A", "5B", "5C"], kw, ex, True, "s", "BOE", "03.12.2026")
    ids = {l.id: l for l in out}
    assert set(ids) == {"BOE-B-2026-39950", "BOE-B-2026-40001", "BOE-B-2026-40003"}
    assert ids["BOE-B-2026-40001"].category == CAT_REAL_ESTATE
    assert ids["BOE-B-2026-40003"].category == CAT_AUTO
    assert ids["BOE-B-2026-39950"].category == CAT_OTHER
    assert "Орган: MINISTERIO DE HACIENDA" in ids["BOE-B-2026-40001"].extra
    only = sumario.parse_sumario(data, ["5B"], kw, ex, False, "s", "BOE", "x")
    assert {l.id for l in only} == {"BOE-B-2026-40001", "BOE-B-2026-40003"}


def test_boe_sumario_skips_404_days():
    data = json.loads(fixture("es_boe_sumario.json"))

    def handler(m, u, kw):
        return FakeResp(status=404, url=u) if u.endswith(("1", "3", "5", "7", "9")) else FakeResp(data=data, url=u)

    src = sumario.BoeSumarioSource("s", "BOE", {"days_back": 3})
    src.fetch(FakeSession(handler), lambda i: False, {})   # не должно падать


# ---------------- Escrapalia ----------------

def test_escrapalia_parse_and_paginate():
    data = json.loads(fixture("es_escrapalia.json"))
    sess = FakeSession(lambda m, u, kw: FakeResp(data=data, url=u))
    src = escr.EscrapaliaSource("es_escr", "Escrapalia", {"categories": [CAT_AUTO]})
    out = src.fetch(sess, lambda i: False, {})
    assert len(sess.calls) == 1                     # count=2 < page_size
    zoe, van = out
    assert zoe.url == "https://www.escrapalia.com/es/lote/turismos-y-motocicletas/otros-202611111543168572"
    assert zoe.price is None and any("Текущая ставка: 150 €" in e for e in zoe.extra)
    assert van.price == 1200.0 and van.currency == "€"
    assert zoe.location == "Avenida Constitucion 9, 28820, Coslada, Madrid"
    assert zoe.auction_end == "10.12.2026 12:00"   # 11:00 UTC -> 12:00 w Warszawie
