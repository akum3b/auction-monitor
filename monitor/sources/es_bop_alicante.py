"""Boletín Oficial de la Provincia de Alicante (BOP) — sede.diputacionalicante.es.

Strona „Consultas BOP” pobiera listę ogłoszeń z usługi JSON:
GET .../webservices/wseConsultaAjax.php?nemo=BOP_CON&usuario=-&param=<raiz>...<fechaPub>dd/mm/aaaa</fechaPub>...
Każdy wpis: extracto (treść), denominacion (miejscowość), ampliacion (urząd),
edicto (numer), ubicacion (PDF). Filtrujemy słowami o nieruchomościach.
"""
from __future__ import annotations

import re
from datetime import date, timedelta

from ..keywords import REAL_ESTATE_EXCLUDE, REAL_ESTATE_KW
from ..models import CAT_REAL_ESTATE, Listing
from ..util import clean_text
from .base import IsSeen, Source

API = "https://sede.diputacionalicante.es/wp-content/themes/Desarrollo-Diputacion/webservices/wseConsultaAjax.php"
PARAM = ("<raiz><entrada><registro><fechaPub>{d}</fechaPub><tipoorganismo></tipoorganismo>"
         "</registro></entrada></raiz>")


def _first(x) -> str:
    if isinstance(x, list):
        return str(x[0]) if x else ""
    return "" if x is None else str(x)


def parse_day(data: dict) -> list[dict]:
    """Zwraca listę wpisów (słowniki z polami jako tekst). Brak BOP w danym dniu = []."""
    b = (data or {}).get("boletin") or {}
    regs = []
    for blk in b.get("bop") or []:
        regs.extend(blk.get("registro") or [])
    return [{k: _first(v) for k, v in r.items()} for r in regs]


def build_listing(r: dict, source_key: str, source_name: str) -> Listing:
    extracto = clean_text(r.get("extracto", ""))
    town = clean_text(r.get("denominacion", ""))
    organ = clean_text(r.get("ampliacion", ""))
    extra = []
    if organ:
        extra.append(f"Орган: {organ}")
    if r.get("nBop"):
        extra.append(f"BOP Alicante № {r['nBop']}, эдикт {r.get('edicto', '')}")
    return Listing(
        source=source_key,
        source_name=source_name,
        id=f"{r.get('anyo', '')}-{r.get('edicto', '')}",
        title=extracto[:400] or "(без описания)",
        url=r.get("ubicacion", ""),
        category=CAT_REAL_ESTATE,
        currency="€",
        location=town,
        area_text=f"{town} {extracto}",
        published=r.get("fechaPublica", "").replace("/", "."),
        extra=extra,
    )


class BopAlicanteSource(Source):
    allow_empty_seed = True

    def fetch(self, session, is_seen: IsSeen, meta: dict) -> list[Listing]:
        days = int(self.options.get("days_back", 5))
        kw_re = re.compile(self.options.get("keywords", REAL_ESTATE_KW), re.I)
        ex = self.options.get("exclude", REAL_ESTATE_EXCLUDE)
        ex_re = re.compile(ex, re.I) if ex else None
        out: list[Listing] = []
        ok_days = 0
        for i in range(days):
            d = date.today() - timedelta(days=i)
            if d.weekday() >= 5:      # BOP Alicante не выходит в выходные
                continue
            r = session.get(API, params={"nemo": "BOP_CON", "usuario": "-",
                                         "param": PARAM.format(d=d.strftime("%d/%m/%Y"))})
            r.raise_for_status()
            try:
                data = r.json()
            except ValueError as e:
                raise RuntimeError(f"BOP Alicante вернул не JSON за {d}") from e
            ok_days += 1
            for rec in parse_day(data):
                text = rec.get("extracto", "")
                if not kw_re.search(text) or (ex_re and ex_re.search(text)):
                    continue
                out.append(build_listing(rec, self.key, self.name))
        if not ok_days and days >= 3:
            raise RuntimeError("BOP Alicante не ответил ни за один день")
        return out
