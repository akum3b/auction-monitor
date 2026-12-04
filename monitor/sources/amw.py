"""Agencja Mienia Wojskowego — amw.com.pl.

Dwie strony HTML:
* przetargi mienia niekoncesjonowanego (pojazdy, sprzęt) — jeden wpis = jeden przetarg
  w danym oddziale (pełna lista pojazdów jest w środku ogłoszenia),
* przetargi nieruchomości — jeden wpis = jedna nieruchomość.
"""
from __future__ import annotations

import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from ..models import CAT_AUTO, CAT_REAL_ESTATE, Listing
from ..util import clean_text, parse_pl_number
from .base import IsSeen, Source

BASE = "https://amw.com.pl"
MOVABLE_URL = BASE + "/pl/uzbrojenie-i-sprzet-wojskowy/sprzet-wojskowy-i-wyposazenie/sprzedaz-przetargowa-1"
REAL_ESTATE_URL = (
    BASE + "/pl/nieruchomosci/przetargi-nieruchomosci/wyniki-wyszukiwania/"
    "page,0,limit,100,surface_unit,ha,sort,date_asc"
)

MOVABLE_LINK_RE = re.compile(r"/sprzedaz-przetargowa-1/(\d+)/?$")
REAL_ESTATE_LINK_RE = re.compile(r"/nieruchomosci/przetargi-nieruchomosci/([a-z0-9\-]+-(\d+))/?$")


def _ancestor_with_class(tag, class_name: str, max_up: int = 8):
    el = tag
    for _ in range(max_up):
        el = el.parent
        if el is None:
            return None
        if class_name in (el.get("class") or []):
            return el
    return None


def parse_movable_page(html: str, source_key: str, source_name: str) -> list[Listing]:
    soup = BeautifulSoup(html, "html.parser")
    out: dict[str, Listing] = {}
    for a in soup.find_all("a", href=True):
        m = MOVABLE_LINK_RE.search(a["href"])
        if not m:
            continue
        auction_id = m.group(1)
        if auction_id in out:
            continue
        block = _ancestor_with_class(a, "article--auction__elem")
        place = date_desc = ""
        if block is not None:
            h = block.find(["h2", "h3"])
            place = clean_text(h.get_text(" ")) if h else ""
            d = block.find(class_="article--auction__date-desc")
            date_desc = clean_text(d.get_text(" ")) if d else ""
        title = f"Przetarg AMW: {place}" if place else f"Przetarg AMW nr {auction_id}"
        out[auction_id] = Listing(
            source=source_key,
            source_name=source_name,
            id=f"ruch-{auction_id}",
            title=title,
            url=urljoin(BASE, a["href"]),
            category=CAT_AUTO,
            subcategory="Mienie niekoncesjonowane (pojazdy, sprzęt)",
            location=place,
            auction_start=date_desc,
            extra=["Lista pojazdów i sprzętu — w pełnej ofercie (link)."],
        )
    return list(out.values())


def parse_real_estate_page(html: str, source_key: str, source_name: str) -> list[Listing]:
    soup = BeautifulSoup(html, "html.parser")
    out: dict[str, Listing] = {}
    for a in soup.find_all("a", href=True):
        m = REAL_ESTATE_LINK_RE.search(a["href"])
        if not m or "wyniki-wyszukiwania" in a["href"]:
            continue
        estate_id = m.group(2)
        block = _ancestor_with_class(a, "element")
        text = clean_text(block.get_text(" ")) if block is not None else clean_text(a.get_text(" "))
        title_el = block.find("h2") if block is not None else None
        title = clean_text(title_el.get_text(" ")) if title_el else clean_text(a.get_text(" "))
        title = re.sub(r"\s+,", ",", title)
        price_m = re.search(r"Cena wywoławcza\s*([\d\s ,]+)\s*PLN", text)
        date_m = re.search(r"Data przetargu\s*(\d{2}\.\d{2}\.\d{4}(?:\s+\d{1,2}:\d{2})?)", text)
        area_m = re.search(r"Powierzchnia\s*([\d\s,]+\s*(?:ha|m2|m²))", text)
        voiv_m = re.search(r"Woj\.:\s*([\wąćęłńóśźż\-]+)", text, re.IGNORECASE)
        kind_m = re.search(r"Kategoria:\s*(?:Kategoria:\s*)?(.+?)$", text)
        date_txt = date_m.group(1) if date_m else ""
        # Ta sama nieruchomość może wrócić w kolejnym przetargu z nową datą,
        # dlatego klucz = ID nieruchomości + data przetargu.
        key = f"nier-{estate_id}@{date_txt}" if date_txt else f"nier-{estate_id}"
        if key in out:
            continue
        extra = []
        if area_m:
            extra.append(f"Powierzchnia: {clean_text(area_m.group(1))}")
        if kind_m:
            extra.append(f"Kategoria: {clean_text(kind_m.group(1))}")
        location = title
        if voiv_m:
            location = f"{title} ({voiv_m.group(1)})"
        out[key] = Listing(
            source=source_key,
            source_name=source_name,
            id=key,
            title=f"AMW nieruchomość: {title}",
            url=urljoin(BASE, a["href"]),
            category=CAT_REAL_ESTATE,
            price=parse_pl_number(price_m.group(1)) if price_m else None,
            location=location,
            auction_start=date_txt,
            extra=extra,
        )
    return list(out.values())


class AmwSource(Source):
    def fetch(self, session, is_seen: IsSeen, meta: dict) -> list[Listing]:
        out: list[Listing] = []
        if self.options.get("movable", True):
            r = session.get(MOVABLE_URL)
            r.raise_for_status()
            out.extend(parse_movable_page(r.text, self.key, self.name))
        if self.options.get("real_estate", True):
            r = session.get(REAL_ESTATE_URL)
            r.raise_for_status()
            out.extend(parse_real_estate_page(r.text, self.key, self.name))
        return out
