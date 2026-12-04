"""Licytacje komornicze — licytacje.komornik.pl (Krajowa Rada Komornicza).

Publiczne API używane przez stronę:
POST /services/item-back/rest/item/search
body: {"limit": N, "offset": K, "orderBy": "DESC", "orderByField": "dateCreated"}
Filtrowanie kategorii robimy po stronie programu (pola mainCategory/subCategory).
"""
from __future__ import annotations

from ..models import CAT_AUTO, CAT_REAL_ESTATE, Listing
from ..util import clean_text, fmt_dt
from .base import IsSeen, Source

BASE = "https://licytacje.komornik.pl"
API = BASE + "/services/item-back/rest/item/search"

SUBCATEGORY_NAMES = {
    # nieruchomości
    "LAND": "Grunty",
    "APARTMENTS": "Mieszkania",
    "HOUSES": "Domy",
    "GARAGES": "Garaże",
    "COMMERCIAL_PREMISES": "Lokale użytkowe",
    "COMMERCIAL_PREMISESISES": "Lokale użytkowe",  # literówka w API
    "OTHER": "Inne",
    # ruchomości
    "CARS": "Samochody osobowe",
    "TRUCKS": "Samochody ciężarowe",
    "MOTORCYCLES": "Motocykle, skutery, quady",
}

DEFAULT_VEHICLE_SUBCATEGORIES = ["CARS", "TRUCKS"]


def classify(raw: dict, vehicle_subcats: list[str]) -> str | None:
    main = raw.get("mainCategory")
    sub = raw.get("subCategory")
    if main == "REAL_ESTATE":
        return CAT_REAL_ESTATE
    if main == "MOVABLE" and sub in vehicle_subcats:
        return CAT_AUTO
    return None


def parse_item(raw: dict, category: str, source_key: str, source_name: str) -> Listing:
    addr = raw.get("address") or {}
    parts = [
        clean_text(addr.get("street") or ""),
        clean_text(" ".join(x for x in [addr.get("zipCode") or "", addr.get("city") or ""] if x)),
    ]
    location = ", ".join(p for p in parts if p)
    province = raw.get("province") or addr.get("province") or ""
    if province:
        location = f"{location} ({province})" if location else province
    sub = raw.get("subCategory") or ""
    mode = "e-licytacja" if raw.get("eauction") else "licytacja stacjonarna"
    return Listing(
        source=source_key,
        source_name=source_name,
        id=str(raw["id"]),
        title=clean_text(raw.get("title") or "") or "(bez tytułu)",
        url=f"{BASE}/licytacje/{raw['id']}",
        category=category,
        subcategory=SUBCATEGORY_NAMES.get(sub, sub),
        price=raw.get("openingValue"),
        estimate=raw.get("estimate"),
        location=location,
        published=fmt_dt(raw.get("dateCreated")),
        auction_start=fmt_dt(raw.get("startAuctionAt")),
        auction_end=fmt_dt(raw.get("endAuctionAt")) if raw.get("eauction") else "",
        deposit_due=fmt_dt(raw.get("marginDueDate"), with_time=False) if raw.get("marginDueDate") else "",
        extra=[f"Tryb: {mode}"],
    )


class KomornikSource(Source):
    def fetch(self, session, is_seen: IsSeen, meta: dict) -> list[Listing]:
        page_size = int(self.options.get("page_size", 50))
        max_pages = int(self.options.get("max_pages", 6))
        vehicle_subcats = self.options.get("vehicle_subcategories", DEFAULT_VEHICLE_SUBCATEGORIES)
        # ID ogłoszeń komorniczych rosną kolejno — zapamiętujemy najwyższe
        # widziane ID, żeby wiedzieć, kiedy przestać pobierać kolejne strony
        # (filtrujemy kategorie u siebie, więc is_seen nie wystarcza).
        prev_max = int(meta.get("max_id") or 0)
        new_max = prev_max
        out: list[Listing] = []
        for page in range(max_pages):
            r = session.post(
                API,
                json={
                    "limit": page_size,
                    "offset": page * page_size,
                    "orderBy": "DESC",
                    "orderByField": "dateCreated",
                },
                headers={"Accept": "application/json", "Referer": BASE + "/"},
            )
            r.raise_for_status()
            raw_items = r.json().get("items") or []
            ids = []
            for raw in raw_items:
                try:
                    ids.append(int(raw.get("id")))
                except (TypeError, ValueError):
                    pass
                cat = classify(raw, vehicle_subcats)
                if cat:
                    out.append(parse_item(raw, cat, self.key, self.name))
            if ids:
                new_max = max(new_max, max(ids))
            reached_known = bool(ids) and prev_max > 0 and min(ids) <= prev_max
            first_run = prev_max == 0  # pierwsze uruchomienie: wystarczy 1 strona
            if len(raw_items) < page_size or reached_known or first_run:
                break
        meta["max_id"] = new_max
        return out
