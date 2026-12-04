"""Licytacje komornicze — licytacje.komornik.pl (Krajowa Rada Komornicza).

Czytamy publiczną stronę wyszukiwarki (HTML renderowany po stronie serwera):
/wyszukiwarka-licytacji?mainCategory=REAL_ESTATE&sort=dateCreated%DESC&limit=50&offset=0
/wyszukiwarka-licytacji?mainCategory=MOVABLE&subCategory=CARS&sort=...

(Wewnętrzne API strony zwraca „Strona zablokowana” dla serwerów GitHub,
a zwykła strona wyszukiwarki działa normalnie.)
"""
from __future__ import annotations

import re
from urllib.parse import urlencode

from bs4 import BeautifulSoup

from ..models import CAT_AUTO, CAT_REAL_ESTATE, Listing
from ..util import clean_text, parse_pl_number
from .base import IsSeen, Source

BASE = "https://licytacje.komornik.pl"
SEARCH = BASE + "/wyszukiwarka-licytacji"
CARD_HREF_RE = re.compile(r"^/licytacje/(\d+)(?:/|$)")

MODE_WORDS = {"stacjonarna", "e-licytacja", "elektroniczna"}
LABELS = {"Opublikowano:", "Termin licytacji:", "Początek:", "Cena wywołania", "Suma oszacowania"}

SUBCATEGORY_NAMES = {
    "CARS": "Samochody osobowe",
    "TRUCKS": "Samochody ciężarowe",
    "MOTORCYCLES": "Motocykle, skutery, quady",
}
DEFAULT_VEHICLE_SUBCATEGORIES = ["CARS", "TRUCKS"]


def search_url(params: dict, limit: int, offset: int) -> str:
    q = dict(params)
    q.update({"sort": "dateCreated%DESC", "limit": limit, "offset": offset})
    return SEARCH + "?" + urlencode(q)


def _after(strings: list[str], label: str) -> str:
    try:
        i = strings.index(label)
    except ValueError:
        return ""
    return strings[i + 1] if i + 1 < len(strings) and strings[i + 1] not in LABELS else ""


def parse_card(card, category: str, source_key: str, source_name: str) -> Listing | None:
    m = CARD_HREF_RE.match(card.get("href", ""))
    if not m:
        return None
    item_id = m.group(1)
    s = [clean_text(x) for x in card.stripped_strings]
    s = [x for x in s if x]
    title = location = province = published = subcat = ""
    if "Opublikowano:" in s:
        i = s.index("Opublikowano:")
        published = s[i + 1] if i + 1 < len(s) else ""
        rest = [x for x in s[i + 2:]]
        if rest:
            title = rest[0]
        if len(rest) > 1 and rest[1] not in LABELS:
            province = rest[1]
        if len(rest) > 2 and rest[2] not in LABELS:
            location = rest[2]
        before = [x for x in s[:i] if x.lower() not in MODE_WORDS]
        subcat = before[0] if before else ""
    mode = "e-licytacja" if any(x.lower() == "e-licytacja" for x in s) else "licytacja stacjonarna"
    start = _after(s, "Początek:") or _after(s, "Termin licytacji:")
    price = parse_pl_number(_after(s, "Cena wywołania"))
    estimate = parse_pl_number(_after(s, "Suma oszacowania"))
    loc = location
    if province:
        loc = f"{location} ({province})" if location else province
    return Listing(
        source=source_key,
        source_name=source_name,
        id=item_id,
        title=title or f"Licytacja nr {item_id}",
        url=f"{BASE}/licytacje/{item_id}",
        category=category,
        subcategory=subcat[:1].upper() + subcat[1:] if subcat else "",
        price=price,
        estimate=estimate,
        location=loc,
        published=published,
        auction_start=start,
        extra=[f"Tryb: {mode}"],
    )


def parse_search_page(html: str, category: str, source_key: str, source_name: str) -> list[Listing]:
    soup = BeautifulSoup(html, "html.parser")
    out: dict[str, Listing] = {}
    for card in soup.select("a.auction[href]"):
        l = parse_card(card, category, source_key, source_name)
        if l and l.id not in out:
            out[l.id] = l
    return list(out.values())


class KomornikSource(Source):
    def queries(self) -> list[tuple[str, str, dict]]:
        out: list[tuple[str, str, dict]] = []
        if self.options.get("real_estate", True):
            out.append(("REAL_ESTATE", CAT_REAL_ESTATE, {"mainCategory": "REAL_ESTATE"}))
        for sub in self.options.get("vehicle_subcategories", DEFAULT_VEHICLE_SUBCATEGORIES):
            out.append((sub, CAT_AUTO, {"mainCategory": "MOVABLE", "subCategory": sub}))
        return out

    def fetch(self, session, is_seen: IsSeen, meta: dict) -> list[Listing]:
        page_size = int(self.options.get("page_size", 50))
        max_pages = int(self.options.get("max_pages", 4))
        out: list[Listing] = []
        marks = meta.setdefault("max_id", {})
        if not isinstance(marks, dict):  # stary format stanu
            marks = meta["max_id"] = {}
        for qkey, category, params in self.queries():
            prev_max = int(marks.get(qkey) or 0)
            new_max = prev_max
            for page in range(max_pages):
                r = session.get(search_url(params, page_size, page * page_size),
                                headers={"Referer": BASE + "/"})
                r.raise_for_status()
                items = parse_search_page(r.text, category, self.key, self.name)
                if page == 0 and not items and "zablokowana" in r.text.lower():
                    raise RuntimeError("Strona zablokowała zapytanie (Strona zablokowana)")
                out.extend(items)
                ids = [int(i.id) for i in items]
                if ids:
                    new_max = max(new_max, max(ids))
                reached_known = bool(ids) and prev_max > 0 and min(ids) <= prev_max
                if len(items) < page_size or reached_known or prev_max == 0:
                    break
            marks[qkey] = new_max
        return out
