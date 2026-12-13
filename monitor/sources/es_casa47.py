"""Casa 47 (dawniej SEPES) — państwowe mieszkania na tani najem, portal.casa47.es.

Portal (Power Pages) ma publiczne Web API:
* nabory:     /_api/ey_dv_cus_convocatoria_eys  (kod, nazwa, daty otwarcia/zamknięcia)
* mieszkania: /_api/products?$filter=_ey_dv_cus_convocatoria_ey_value eq <id naboru>
Bierzemy mieszkania z naborów, które jeszcze się nie zamknęły.
"""
from __future__ import annotations

from datetime import date

from ..models import CAT_REAL_ESTATE, Listing
from ..util import fmt_date
from .base import IsSeen, Source

BASE = "https://portal.casa47.es"
API = BASE + "/_api/"
FV = "@OData.Community.Display.V1.FormattedValue"
HEADERS = {
    "Accept": "application/json",
    "Prefer": 'odata.include-annotations="OData.Community.Display.V1.FormattedValue"',
}
PRODUCT_FIELDS = ",".join([
    "productid", "productnumber", "name", "ey_direccion", "ey_codigopostal", "ey_cuotamensual",
    "ey_ndedormitorios", "ey_ndebanos", "ey_superficiemconstruida", "ey_planta", "ey_garajenplazas",
    "ey_trastero", "ey_ingresominimo", "ey_ingresomaximo", "_ey_municipioid_value", "_ey_provinciaid_value",
])


def _num(v):
    try:
        return float(v) if v is not None and v != "" else None
    except (TypeError, ValueError):
        return None


def build_listing(p: dict, conv: dict, source_key: str, source_name: str) -> Listing:
    town = p.get("_ey_municipioid_value" + FV) or ""
    prov = p.get("_ey_provinciaid_value" + FV) or ""
    parts = []
    if p.get("ey_ndedormitorios") is not None:
        parts.append(f"{p['ey_ndedormitorios']} спальн.")
    sup = _num(p.get("ey_superficiemconstruida"))
    if sup:
        parts.append(f"{sup:g} м²")
    addr = p.get("ey_direccion") or p.get("name") or ""
    title = "Аренда (Casa 47): " + ", ".join(x for x in [", ".join(parts), addr] if x)
    extra = [f"Набор: {conv.get('ey_nombre', '')} ({conv.get('ey_codigoconvocatoria', '')})"]
    if conv.get("ey_fechacierre"):
        extra.append(f"Заявки до: {fmt_date(conv['ey_fechacierre'])}")
    if p.get("ey_ndebanos") is not None:
        extra.append(f"Санузлов: {p['ey_ndebanos']}")
    if p.get("ey_planta"):
        extra.append(f"Этаж: {p['ey_planta']}")
    if p.get("ey_garajenplazas"):
        extra.append(f"Гараж: {p['ey_garajenplazas']} мест")
    lo, hi = _num(p.get("ey_ingresominimo")), _num(p.get("ey_ingresomaximo"))
    if lo or hi:
        extra.append(f"Доход семьи: {lo or 0:,.0f}–{hi or 0:,.0f} €/год".replace(",", " "))
    extra.append("Распределение — жеребьёвкой среди подавших заявку")
    loc = ", ".join(x for x in [p.get("ey_codigopostal") or "", town, prov] if x)
    return Listing(
        source=source_key,
        source_name=source_name,
        id=str(p.get("productid") or p.get("productnumber")),
        title=title[:300],
        url=f"{BASE}/#/listado-convocatorias/{conv.get('ey_codigoconvocatoria', '')}",
        category=CAT_REAL_ESTATE,
        subcategory="Аренда",
        price=_num(p.get("ey_cuotamensual")),
        price_label="Аренда в месяц",
        currency="€",
        location=loc,
        area_text=town,
        extra=extra,
    )


class Casa47Source(Source):
    allow_empty_seed = True

    def fetch(self, session, is_seen: IsSeen, meta: dict) -> list[Listing]:
        r = session.get(API + "ey_dv_cus_convocatoria_eys", headers=HEADERS, params={
            "$select": "ey_dv_cus_convocatoria_eyid,ey_nombre,ey_codigoconvocatoria,ey_estado,"
                       "ey_fechaapertura,ey_fechacierre",
            "$filter": "statecode eq 0",
            "$orderby": "createdon desc",
            "$top": "60",
        })
        r.raise_for_status()
        convs = r.json().get("value") or []
        if not convs:
            raise RuntimeError("Casa 47: список наборов пуст (возможно, изменился портал)")
        today = date.today().isoformat()
        out: list[Listing] = []
        for c in convs:
            closes = (c.get("ey_fechacierre") or "")[:10]
            if closes and closes < today:
                continue
            pr = session.get(API + "products", headers=HEADERS, params={
                "$select": PRODUCT_FIELDS,
                "$filter": f"_ey_dv_cus_convocatoria_ey_value eq {c['ey_dv_cus_convocatoria_eyid']}",
                "$top": "500",
            })
            pr.raise_for_status()
            for p in pr.json().get("value") or []:
                out.append(build_listing(p, c, self.key, self.name))
        return out
