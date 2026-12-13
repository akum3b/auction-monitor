"""Escrapalia — escrapalia.com (Surus Inversa).

Platforma, przez którą hiszpańska administracja (m.in. Plan Nacional sobre Drogas,
ministerstwa, gminy) sprzedaje pojazdy i nieruchomości. Publiczne API strony:
* pojazdy:       api.escrapalia.com/api/web/batch?categoryPath=vehiculos&country=España&isFinished=false
* nieruchomości: api.escrapalia.com/api/web/batch/getEstate?country=España&isFinished=false
"""
from __future__ import annotations

from ..models import CAT_AUTO, CAT_REAL_ESTATE, Listing
from ..util import fmt_dt
from .base import IsSeen, Source

API = "https://api.escrapalia.com/api/web/batch"
FEEDS = {
    CAT_AUTO: (API, {"categoryPath": "vehiculos"}, "https://www.escrapalia.com/es/lote/"),
    CAT_REAL_ESTATE: (API + "/getEstate", {}, "https://inmuebles.escrapalia.com/es/lote/"),
}


def parse_item(raw: dict, category: str, lot_base: str, source_key: str, source_name: str) -> Listing:
    loc = raw.get("location") or {}
    location = ", ".join(x for x in [loc.get("street"), loc.get("postalCode"), loc.get("city"), loc.get("province")] if x)
    last_bid = raw.get("lastBid") or 0
    next_bid = raw.get("nextBid")
    extra = []
    if raw.get("categoryName"):
        extra.append(f"Категория: {raw['categoryName']}")
    if last_bid:
        extra.append(f"Текущая ставка: {last_bid:,.0f} € ({raw.get('bidCount', 0)} ставок)".replace(",", " "))
        if next_bid:
            extra.append(f"Следующая минимальная ставка: {next_bid:,.0f} €".replace(",", " "))
        next_bid = None  # стартовая цена уже неизвестна — показываем текущую ставку
    if raw.get("batchReference"):
        extra.append(f"Лот: {raw['batchReference']}")
    return Listing(
        source=source_key,
        source_name=source_name,
        id=str(raw.get("id") or raw.get("hash")),
        title=(raw.get("name") or "").strip()[:300] or "(без названия)",
        url=f"{lot_base}{raw.get('categoryHash', '')}/{raw.get('hash', '')}",
        category=category,
        price=float(next_bid) if next_bid else None,
        currency="€",
        location=location,
        area_text=loc.get("city") or "",
        auction_start=fmt_dt(raw.get("startDate")),
        auction_end=fmt_dt(raw.get("endDate")),
        extra=extra,
    )


class EscrapaliaSource(Source):
    def fetch(self, session, is_seen: IsSeen, meta: dict) -> list[Listing]:
        page_size = int(self.options.get("page_size", 50))
        max_pages = int(self.options.get("max_pages", 10))
        out: list[Listing] = []
        for category in self.options.get("categories", [CAT_AUTO, CAT_REAL_ESTATE]):
            url, base_params, lot_base = FEEDS[category]
            for page in range(max_pages):
                params = dict(base_params)
                params.update({
                    "country": "España", "isFinished": "false", "language": "es",
                    "pageIndex": page + 1, "pageSize": page_size, "skip": page * page_size,
                })
                r = session.get(url, params=params, headers={"Accept": "application/json",
                                                           "Origin": "https://www.escrapalia.com"})
                r.raise_for_status()
                j = r.json()
                data = j.get("data") or []
                out.extend(parse_item(x, category, lot_base, self.key, self.name) for x in data)
                total = int(j.get("count") or 0)
                if not data or (page + 1) * page_size >= total:
                    break
        return out
