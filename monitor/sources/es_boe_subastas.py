"""Portal de Subastas Electrónicas del BOE — subastas.boe.es.

Jedyny portal elektronicznych licytacji w Hiszpanii: sądowe (Juzgados),
skarbowe (AEAT), notarialne, Seguridad Social i inne administracje.

Lista: GET subastas_ava.php z parametrami formularza wyszukiwania
(campo[i]/dato[i]), kolejne strony przez link „Pág. siguiente”.
Szczegóły nowych aukcji: detalleSubasta.php?idSub=...&ver=1 (ogólne) i ver=3 (bienes).
"""
from __future__ import annotations

import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from ..models import CAT_AUTO, CAT_REAL_ESTATE, Listing
from ..util import clean_text, fmt_dt, parse_es_number
from .base import IsSeen, Source

BASE = "https://subastas.boe.es/"
LIST_URL = BASE + "subastas_ava.php"
DETAIL_URL = BASE + "detalleSubasta.php"

TYPES = {"I": CAT_REAL_ESTATE, "V": CAT_AUTO}
STATES = {"PU": "Próxima apertura", "EJ": "Celebrándose"}
# Pierwsza litera kodu w ID = „Origen” z formularza portalu
ORIGIN_NAMES = {
    "J": "Judicial (суд)",
    "N": "Notarial (нотариус)",
    "A": "AEAT (налоговая)",
    "R": "Otras administraciones tributarias (другие налоговые органы)",
    "G": "Administrativa general (администрации)",
}
ID_RE = re.compile(r"SUB-[A-Z]{2}-\d{4}-[\w\-]+")


def list_params(tipo: str, estado: str, page_hits: int, province: str = "") -> list[tuple[str, str]]:
    params = [
        ("campo[2]", "SUBASTA.ESTADO.CODIGO"), ("dato[2]", estado),
        ("campo[3]", "BIEN.TIPO"), ("dato[3]", tipo),
    ]
    if province:  # kod INE prowincji, np. "03" = Alicante
        params += [("campo[8]", "BIEN.COD_PROVINCIA"), ("dato[8]", province)]
    params += [
        ("page_hits", str(page_hits)),
        ("sort_field[0]", "SUBASTA.FECHA_INICIO"), ("sort_order[0]", "desc"),
        ("accion", "Buscar"),
    ]
    return params


def parse_list_page(html: str | bytes) -> tuple[list[dict], str | None]:
    """Zwraca (lista wpisów, adres następnej strony)."""
    soup = BeautifulSoup(html, "html.parser")
    items = []
    for li in soup.select("li.resultado-busqueda"):
        h3 = li.find("h3")
        m = ID_RE.search(h3.get_text(" ") if h3 else li.get_text(" "))
        if not m:
            continue
        ps = [clean_text(p.get_text(" ")) for p in li.find_all("p", recursive=False)]
        h4 = li.find("h4")
        status = next((p for p in ps if p.startswith("Estado:")), "")
        desc = " ".join(p for p in ps if not p.startswith(("Estado:", "Expediente:")))
        items.append({
            "id": m.group(0),
            "authority": clean_text(h4.get_text(" ")) if h4 else "",
            "status": status.replace("Estado:", "").strip(),
            "description": desc,
        })
    nxt = None
    for a in soup.find_all("a", href=True):
        if "siguiente" in a.get_text(" ").lower():
            nxt = urljoin(BASE, a["href"])
            break
    return items, nxt


def parse_detail_tables(html: str | bytes) -> dict[str, str]:
    soup = BeautifulSoup(html, "html.parser")
    out: dict[str, str] = {}
    for tr in soup.select("table tr"):
        th, td = tr.find("th"), tr.find("td")
        if th and td:
            key = clean_text(th.get_text(" "))
            if key and key not in out:
                out[key] = clean_text(td.get_text(" "))
    return out


def _iso(text: str) -> str:
    m = re.search(r"ISO:\s*([0-9T:\-+]+)", text or "")
    return fmt_dt(m.group(1)) if m else (text or "")


def build_listing(item: dict, category: str, general: dict, goods: dict,
                  source_key: str, source_name: str) -> Listing:
    sid = item["id"]
    code = sid.split("-")[1]
    origin = ORIGIN_NAMES.get(code[:1], code)
    title = item.get("description") or goods.get("Descripción") or sid
    if category == CAT_AUTO and goods.get("Marca"):
        title = " ".join(x for x in [goods.get("Marca"), goods.get("Modelo"), f"({goods.get('Matrícula')})" if goods.get("Matrícula") else ""] if x)
    loc_parts = [goods.get("Localidad", ""), goods.get("Provincia", "")]
    location = ", ".join(p for p in loc_parts if p)
    valor = parse_es_number(general.get("Valor subasta") or goods.get("Valor Subasta") or "")
    tasacion = parse_es_number(general.get("Tasación") or goods.get("Valor de tasación") or "")
    puja_min = parse_es_number(general.get("Puja mínima") or goods.get("Puja mínima") or "")
    deposito = general.get("Importe del depósito") or goods.get("Importe del depósito") or ""
    price = puja_min if puja_min else (valor or None)
    estimate = tasacion if tasacion else (valor if price != valor else None)
    extra = [f"Тип торгов: {origin}"]
    if item.get("authority"):
        extra.append(f"Орган: {item['authority']}")
    if deposito:
        extra.append(f"Депозит для участия: {deposito}")
    if item.get("status"):
        extra.append(f"Статус: {item['status']}")
    return Listing(
        source=source_key,
        source_name=source_name,
        id=sid,
        title=title[:300],
        url=f"{DETAIL_URL}?idSub={sid}",
        category=category,
        price=price,
        estimate=estimate,
        currency="€",
        location=location,
        area_text=goods.get("Localidad", ""),
        auction_start=_iso(general.get("Fecha de inicio", "")),
        auction_end=_iso(general.get("Fecha de conclusión", "")),
        extra=extra,
    )


class BoeSubastasSource(Source):
    def fetch(self, session, is_seen: IsSeen, meta: dict) -> list[Listing]:
        page_hits = int(self.options.get("page_hits", 500))
        max_pages = int(self.options.get("max_pages", 6))
        max_details = int(self.options.get("max_details", 60))
        types = self.options.get("types", ["I", "V"])
        province = str(self.options.get("province", "") or "")
        first_run = not meta.get("initialized")
        details_left = 0 if first_run else max_details
        out: list[Listing] = []
        for tipo in types:
            category = TYPES[tipo]
            for estado in self.options.get("states", ["PU", "EJ"]):
                r = session.get(LIST_URL, params=list_params(tipo, estado, page_hits, province))
                r.raise_for_status()
                pages = 0
                while True:
                    items, nxt = parse_list_page(r.content)
                    for it in items:
                        general: dict = {}
                        goods: dict = {}
                        if not is_seen(it["id"]) and details_left > 0:
                            details_left -= 1
                            try:
                                g = session.get(DETAIL_URL, params={"idSub": it["id"], "ver": "1"})
                                general = parse_detail_tables(g.content)
                                b = session.get(DETAIL_URL, params={"idSub": it["id"], "ver": "3"})
                                goods = parse_detail_tables(b.content)
                            except Exception:  # детали не обязательны
                                pass
                        out.append(build_listing(it, category, general, goods, self.key, self.name))
                    pages += 1
                    if not nxt or pages >= max_pages:
                        break
                    r = session.get(nxt)
                    r.raise_for_status()
        meta["initialized"] = True
        return out
