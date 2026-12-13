"""Kanały RSS/Atom (np. aktualności gmin na WordPressie: elche.es/feed/).

Dla każdego kanału z konfiguracji bierzemy wpisy, których tytuł lub opis
pasuje do słów kluczowych (domyślnie: nieruchomości / mieszkania), i zgłaszamy
nowe. Kanał dodany później najpierw zapamiętuje obecne wpisy po cichu.
"""
from __future__ import annotations

import hashlib
import re
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

from bs4 import BeautifulSoup

from ..keywords import REAL_ESTATE_EXCLUDE, REAL_ESTATE_KW
from ..models import CAT_REAL_ESTATE, Listing
from ..util import clean_text, fmt_dt
from .base import IsSeen, Source


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _child_text(el, *names: str) -> str:
    for ch in el:
        if _local(ch.tag) in names and (ch.text or "").strip():
            return ch.text.strip()
    return ""


def _strip_html(text: str) -> str:
    if "<" not in (text or ""):
        return clean_text(text or "")
    return clean_text(BeautifulSoup(text, "html.parser").get_text(" "))


def _date(text: str) -> str:
    if not text:
        return ""
    try:
        return fmt_dt(parsedate_to_datetime(text).isoformat())
    except (TypeError, ValueError):
        return fmt_dt(text)


def parse_feed(content: bytes | str) -> list[dict]:
    """Zwraca wpisy: title, link, guid, published, text (opis bez HTML)."""
    root = ET.fromstring(content)
    items = []
    for el in root.iter():
        name = _local(el.tag)
        if name not in ("item", "entry"):
            continue
        title = _strip_html(_child_text(el, "title"))
        link = _child_text(el, "link")
        if not link:  # Atom: <link href="..."/>
            for ch in el:
                if _local(ch.tag) == "link" and ch.get("href") and ch.get("rel", "alternate") == "alternate":
                    link = ch.get("href")
                    break
        guid = _child_text(el, "guid", "id") or link
        # только краткое описание: полный текст статьи (content:encoded) даёт много шума
        desc = _child_text(el, "description", "summary")
        items.append({
            "title": title,
            "link": link,
            "guid": guid,
            "published": _date(_child_text(el, "pubDate", "published", "updated", "date")),
            "text": _strip_html(desc)[:3000],
        })
    return items


def make_id(guid: str) -> str:
    return hashlib.sha1(guid.encode("utf-8")).hexdigest()[:16]


class RssSource(Source):
    allow_empty_seed = True   # подходящих записей может не быть; «тихое» первое чтение — по каждому каналу

    def fetch(self, session, is_seen: IsSeen, meta: dict) -> list[Listing]:
        default_kw = self.options.get("keywords", REAL_ESTATE_KW)
        default_ex = self.options.get("exclude", REAL_ESTATE_EXCLUDE)
        seeded = set(meta.get("seeded_feeds") or [])
        out: list[Listing] = []
        errors = []
        ok = 0
        for feed in self.options.get("feeds", []):
            url = feed["url"]
            try:
                r = session.get(url)
                r.raise_for_status()
                items = parse_feed(r.content)
            except Exception as e:  # один канал не должен останавливать остальные
                errors.append(f"{feed.get('name', url)}: {e}")
                continue
            ok += 1
            kw = feed.get("keywords", default_kw)
            ex = feed.get("exclude", default_ex)
            kw_re = re.compile(kw, re.I) if kw else None
            ex_re = re.compile(ex, re.I) if ex else None
            first_time = url not in seeded
            for it in items:
                hay = f"{it['title']} {it['text']}"
                if kw_re and not kw_re.search(hay):
                    continue
                if ex_re and ex_re.search(it["title"]):
                    continue
                out.append(Listing(
                    source=self.key,
                    source_name=f"{self.name}: {feed.get('name', '')}".rstrip(": "),
                    id=make_id(it["guid"] or it["link"] or it["title"]),
                    title=it["title"] or it["link"],
                    url=it["link"],
                    category=feed.get("category", CAT_REAL_ESTATE),
                    published=it["published"],
                    silent=first_time,
                ))
            seeded.add(url)
        meta["seeded_feeds"] = sorted(seeded)
        if errors and not ok:
            raise RuntimeError("; ".join(errors)[:500])
        if errors:
            meta["last_feed_errors"] = errors
        else:
            meta.pop("last_feed_errors", None)
        return out
