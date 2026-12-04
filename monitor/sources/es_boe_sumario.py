"""Sumario diario del BOE — oficjalne API danych otwartych.

GET https://www.boe.es/datosabiertos/api/boe/sumario/AAAAMMDD (Accept: application/json)

Z sekcji V (V-A Contratación, V-B Otros anuncios oficiales, V-C Anuncios particulares)
bierzemy ogłoszenia o subastach / enajenaciones: Patrimonio del Estado (Hacienda),
Ministerio de Defensa (INVIED, Juntas de Enajenaciones), Seguridad Social,
Plan Nacional sobre Drogas, puertos, AEAT (własne pojazdy), gminy publikujące w BOE itd.
"""
from __future__ import annotations

import re
from datetime import date, timedelta

from ..models import CAT_AUTO, CAT_OTHER, CAT_REAL_ESTATE, Listing
from ..util import clean_text
from .base import IsSeen, Source

API = "https://www.boe.es/datosabiertos/api/boe/sumario/{d}"

DEFAULT_KEYWORDS = r"subasta|enajenaci[oó]n|venta (?:de|en) (?:pública )?subasta|venta de (?:veh[ií]culos|inmuebles|bienes)"
DEFAULT_EXCLUDE = r"Deuda del Estado|Tesoro|subasta de liquidez|Letras del Tesoro|Bonos y Obligaciones|derechos de emisi[oó]n|frecuencias|espectro"
AUTO_RE = re.compile(r"veh[ií]culo|autom[oó]vil|turismo|furgoneta|motocicleta|coche|cami[oó]n|embarcaci", re.I)
ESTATE_RE = re.compile(r"inmueble|finca|vivienda|parcela|solar|local|edificio|garaje|terreno|nave|propiedad|piso", re.I)


def walk_items(node, path: list[str], out: list[tuple[dict, list[str]]]):
    if isinstance(node, list):
        for x in node:
            walk_items(x, path, out)
        return
    if not isinstance(node, dict):
        return
    if node.get("identificador") and node.get("titulo"):
        out.append((node, path))
        return
    name = node.get("nombre")
    new_path = path + [name] if name else path
    for k, v in node.items():
        if isinstance(v, (dict, list)):
            walk_items(v, new_path, out)


def parse_sumario(data: dict, sections: list[str], kw_re, ex_re, include_other: bool,
                  source_key: str, source_name: str, day_txt: str) -> list[Listing]:
    out: list[Listing] = []
    sumario = (data.get("data") or {}).get("sumario") or {}
    for diario in (sumario.get("diario") if isinstance(sumario.get("diario"), list) else [sumario.get("diario")]):
        if not diario:
            continue
        secciones = diario.get("seccion")
        secciones = secciones if isinstance(secciones, list) else [secciones]
        for sec in secciones:
            if not sec or sec.get("codigo") not in sections:
                continue
            found: list[tuple[dict, list[str]]] = []
            walk_items(sec, [], found)
            for item, path in found:
                title = clean_text(item.get("titulo", ""))
                if not kw_re.search(title) or (ex_re and ex_re.search(title)):
                    continue
                if AUTO_RE.search(title):
                    cat = CAT_AUTO
                elif ESTATE_RE.search(title):
                    cat = CAT_REAL_ESTATE
                else:
                    cat = CAT_OTHER
                if cat == CAT_OTHER and not include_other:
                    continue
                pdf = item.get("url_pdf")
                url = item.get("url_html") or (pdf.get("texto") if isinstance(pdf, dict) else pdf) or ""
                org = path[1] if len(path) > 1 else (path[0] if path else "")
                out.append(Listing(
                    source=source_key,
                    source_name=source_name,
                    id=item["identificador"],
                    title=title[:400],
                    url=url,
                    category=cat,
                    currency="€",
                    published=day_txt,
                    extra=[f"Орган: {org}"] if org else [],
                ))
    return out


class BoeSumarioSource(Source):
    allow_empty_seed = True

    def fetch(self, session, is_seen: IsSeen, meta: dict) -> list[Listing]:
        days = int(self.options.get("days_back", 3))
        sections = self.options.get("sections", ["5A", "5B", "5C"])
        kw_re = re.compile(self.options.get("keywords", DEFAULT_KEYWORDS), re.I)
        ex = self.options.get("exclude", DEFAULT_EXCLUDE)
        ex_re = re.compile(ex, re.I) if ex else None
        include_other = bool(self.options.get("include_other", True))
        out: list[Listing] = []
        ok_days = 0
        for i in range(days):
            d = date.today() - timedelta(days=i)
            r = session.get(API.format(d=d.strftime("%Y%m%d")), headers={"Accept": "application/json"})
            if r.status_code == 404:  # в этот день BOE не выходил (воскресенье)
                ok_days += 1
                continue
            r.raise_for_status()
            ok_days += 1
            out.extend(parse_sumario(r.json(), sections, kw_re, ex_re, include_other,
                                     self.key, self.name, d.strftime("%d.%m.%Y")))
        if not ok_days:
            raise RuntimeError("API BOE не ответил ни за один день")
        return out
