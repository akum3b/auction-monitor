"""eLicytacje KAS (Krajowa Administracja Skarbowa) — elicytacje.mf.gov.pl.

Publiczne API używane przez stronę:
POST /auction/api/v1/announcement/external?page=N&size=M&sort=creationTimestamp,desc
body: {"sectionId": "..."} lub {"sectionId": "...", "categoryId": "..."}
"""
from __future__ import annotations

from ..models import CAT_AUTO, CAT_REAL_ESTATE, Listing
from ..util import VOIVODESHIPS, fmt_date, fmt_dt
from .base import IsSeen, Source

BASE = "https://elicytacje.mf.gov.pl/auction"
API = BASE + "/api/v1/announcement/external"

SECTION_MOVABLE = "3e026ac1-291f-4898-9229-61d1074fcfe5"      # Ruchomości
SECTION_REAL_ESTATE = "8777b999-fbac-4696-a11e-5323a52760f1"  # Nieruchomości
CATEGORY_VEHICLES = "f833e4c3-2fd9-4585-87a4-4b2a896cb86f"    # Pojazdy

QUERIES = {
    CAT_AUTO: {"sectionId": SECTION_MOVABLE, "categoryId": CATEGORY_VEHICLES},
    CAT_REAL_ESTATE: {"sectionId": SECTION_REAL_ESTATE},
}

TYPE_NAMES = {
    "LICELERUCH": "e-licytacja ruchomości",
    "OSZNELNIER": "e-licytacja nieruchomości",
}


def parse_item(raw: dict, category: str, source_key: str, source_name: str) -> Listing:
    uuid = raw["uuid"]
    voiv = VOIVODESHIPS.get(str(raw.get("localizationVoivodeshipCode") or ""), "")
    loc = raw.get("localization") or ""
    location = f"{loc} ({voiv})" if loc and voiv else (loc or voiv)
    types = [TYPE_NAMES.get(t, t) for t in raw.get("announcementTypeCodes") or []]
    extra = [f"Typ: {', '.join(types)}"] if types else []
    return Listing(
        source=source_key,
        source_name=source_name,
        id=uuid,
        title=(raw.get("title") or "").strip() or "(bez tytułu)",
        url=f"{BASE}/announcements/{uuid}",
        category=category,
        price=raw.get("startingPrice"),
        location=location,
        published=fmt_dt(raw.get("publicationDateTime")),
        auction_start=fmt_dt(raw.get("saleBeginDateTime")),
        auction_end=fmt_dt(raw.get("saleEndDateTime")),
        deposit_due=fmt_date(raw.get("depositDueDate")),
        extra=extra,
    )


class KasSource(Source):
    def fetch(self, session, is_seen: IsSeen, meta: dict) -> list[Listing]:
        page_size = int(self.options.get("page_size", 50))
        max_pages = int(self.options.get("max_pages", 4))
        categories = self.options.get("categories", [CAT_AUTO, CAT_REAL_ESTATE])
        out: list[Listing] = []
        for cat in categories:
            body = QUERIES[cat]
            for page in range(max_pages):
                r = session.post(
                    API,
                    params={"page": page, "size": page_size, "sort": "creationTimestamp,desc"},
                    json=body,
                    headers={"Accept": "application/json"},
                )
                r.raise_for_status()
                content = r.json().get("content") or []
                items = [parse_item(x, cat, self.key, self.name) for x in content]
                out.extend(items)
                # Jeśli cała strona jest już znana albo to ostatnia strona — koniec.
                if not items or len(content) < page_size or all(is_seen(i.id) for i in items):
                    break
        return out
