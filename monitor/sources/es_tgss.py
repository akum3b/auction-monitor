"""Subastas de Bienes Embargados — Seguridad Social (TGSS), w6.seg-social.es/subastas.

Wyszukiwarka działa na sesji (ciasteczko):
1) SubaSeControladorInter?opcion=10&EMB_TIPOBIEN=0101&EMB_TIPOBIEN=0102&EMB_TIPOBIEN=0211
   (wybór typów: finca rústica, finca urbana, vehículo),
2) SubaSeControladorInter?opcion=8&tipoOperacion=1[&pagina=N] — wyniki dla całej Hiszpanii
   (albo &provincia=3&autonoma=9 — tylko prowincja Alicante; kody z mapy portalu).
Linki do pojedynczych dóbr zależą od sesji, więc w powiadomieniu podajemy adres portalu.
"""
from __future__ import annotations

import hashlib
import re

from bs4 import BeautifulSoup

from ..models import CAT_AUTO, CAT_OTHER, CAT_REAL_ESTATE, Listing
from ..util import clean_text, parse_es_number
from .base import IsSeen, Source

BASE = "https://w6.seg-social.es/subastas/"
CTRL = BASE + "SubaSeControladorInter"

TYPE_CODES = {"rustica": "0101", "urbana": "0102", "vehiculo": "0211"}
EMPTY_MARKER = "Resultados de la consulta"   # nagłówek strony wyników (także pustej)
TOWN_RE = re.compile(r"\(([^()]+)\)")


def categorize(caption_type: str) -> str:
    t = caption_type.lower()
    if "veh" in t:
        return CAT_AUTO
    if "finca" in t:
        return CAT_REAL_ESTATE
    return CAT_OTHER


def parse_results(html: str | bytes, source_key: str, source_name: str) -> tuple[list[Listing], bool]:
    """Zwraca (ogłoszenia, czy jest następna strona)."""
    soup = BeautifulSoup(html, "html.parser")
    out: list[Listing] = []
    for table in soup.find_all("table"):
        cap = table.find("caption")
        if not cap:
            continue
        caption = clean_text(cap.get_text(" "))
        parts = [p.strip() for p in caption.split(" - ")]
        kind = parts[0] if parts else ""
        province = parts[1] if len(parts) > 1 else ""
        pub = parts[2].strip("() ") if len(parts) > 2 else ""
        category = categorize(kind)
        body = table.find("tbody") or table
        for tr in body.find_all("tr"):
            tds = tr.find_all("td")
            if len(tds) < 7:
                continue
            cells = [clean_text(td.get_text(" ")).replace(" ", " ").strip() for td in tds]
            razon, tipo, tasacion, cargas, lote, enajenacion, fecha = cells[:7]
            key = "|".join([kind, province, razon, tipo, lote, fecha])
            item_id = hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]
            title = f"{kind}: {razon}" if razon else kind
            # miejscowość w nawiasie na końcu opisu; brak nawiasu = stolica prowincji
            towns = TOWN_RE.findall(razon)
            town = towns[-1].strip() if towns else ""
            extra = []
            if category == CAT_AUTO and tipo and tipo != "-":
                extra.append(f"Номер: {tipo}")
            elif tipo and tipo != "-":
                extra.append(f"Тип: {tipo}")
            if cargas:
                extra.append(f"Обременения (cargas): {cargas}")
            if lote:
                extra.append(lote)
            extra.append("Ссылка ведёт на портал TGSS: найдите лот по провинции и описанию")
            out.append(Listing(
                source=source_key,
                source_name=source_name,
                id=item_id,
                title=title[:300],
                url=BASE,
                category=category,
                price=parse_es_number(enajenacion),
                estimate=parse_es_number(tasacion),
                currency="€",
                location=f"{town}, {province}" if town else province,
                area_text=town or province,
                published=pub,
                auction_start=fecha,
                extra=extra,
            ))
    has_next = any("siguiente" in a.get_text(" ").lower() for a in soup.find_all("a", href=True))
    return out, has_next


class TgssSource(Source):
    def fetch(self, session, is_seen: IsSeen, meta: dict) -> list[Listing]:
        kinds = self.options.get("types", ["rustica", "urbana", "vehiculo"])
        max_pages = int(self.options.get("max_pages", 60))
        params = [("opcion", "10")] + [("EMB_TIPOBIEN", TYPE_CODES[k]) for k in kinds]
        # Сначала главная страница — портал выдаёт cookie сессии (JSESSIONID),
        # без неё поиск возвращает пустой результат.
        session.get(BASE).raise_for_status()
        r = session.get(CTRL, params=params)
        r.raise_for_status()
        province = str(self.options.get("province", "") or "")
        region = str(self.options.get("autonoma", "") or "")
        self.allow_empty_seed = bool(province and region)
        out: list[Listing] = []
        valid_empty = False
        for page in range(1, max_pages + 1):
            q = {"opcion": "8", "tipoOperacion": "1"}
            if province and region:
                q.update({"provincia": province, "autonoma": region})
            if page > 1:
                q["pagina"] = str(page)
            r = session.get(CTRL, params=q)
            r.raise_for_status()
            # r.content: портал не указывает кодировку в заголовке — BeautifulSoup определит её сам
            items, has_next = parse_results(r.content, self.key, self.name)
            out.extend(items)
            if not items and page == 1:
                valid_empty = EMPTY_MARKER.encode() in r.content
            if not has_next or not items:
                break
        if not out and not (province and valid_empty):
            # для одной провинции пустой список возможен, для всей Испании — нет
            raise RuntimeError("Портал TGSS вернул пустой список (возможно, изменилась страница)")
        return out
