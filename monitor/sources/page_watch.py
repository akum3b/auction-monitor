"""Uniwersalny obserwator stron (BIP gmin, miast, policji, urzędów).

Dla każdej strony z konfiguracji pobiera HTML, wybiera linki pasujące do
wzorca adresu (`link_pattern`) i/lub słów kluczowych w tekście linku
(`keywords`) i zgłasza linki, których jeszcze nie widział.
"""
from __future__ import annotations

import hashlib
import re
from urllib.parse import urldefrag, urljoin

from bs4 import BeautifulSoup

from ..models import CAT_OTHER, Listing
from ..util import clean_text
from .base import IsSeen, Source


def extract_links(html: str, page_url: str, final_url: str | None, page: dict) -> list[tuple[str, str]]:
    """Zwraca listę (absolutny_url, tekst) pasujących linków."""
    link_re = re.compile(page["link_pattern"]) if page.get("link_pattern") else None
    kw_re = re.compile(page["keywords"], re.IGNORECASE) if page.get("keywords") else None
    exclude_re = re.compile(page["exclude"], re.IGNORECASE) if page.get("exclude") else None
    base = final_url or page_url
    soup = BeautifulSoup(html, "html.parser")
    found: dict[str, str] = {}
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if href.startswith(("javascript:", "mailto:", "tel:", "#")):
            continue
        url = urldefrag(urljoin(base, href))[0]
        text = clean_text(a.get_text(" ")) or clean_text(a.get("title") or "")
        if link_re and not link_re.search(url):
            continue
        if kw_re and not (kw_re.search(text) or kw_re.search(url)):
            continue
        if exclude_re and (exclude_re.search(text) or exclude_re.search(url)):
            continue
        if url not in found or (text and len(text) > len(found[url])):
            found[url] = text
    # Niektóre BIP-y przekierowują dział od razu na najnowszy dokument —
    # wtedy sam docelowy adres też jest „ogłoszeniem”.
    if final_url and final_url != page_url and link_re and link_re.search(final_url):
        if final_url not in found:
            title_el = soup.find("h1") or soup.find("title")
            found[final_url] = clean_text(title_el.get_text(" ")) if title_el else final_url
    return list(found.items())


def make_id(url: str) -> str:
    return hashlib.sha1(url.encode("utf-8")).hexdigest()[:16]


class PageWatchSource(Source):
    def fetch(self, session, is_seen: IsSeen, meta: dict) -> list[Listing]:
        out: list[Listing] = []
        errors = []
        # Strony dodane do konfiguracji później też muszą najpierw zapamiętać
        # istniejące linki po cichu — inaczej przyszłoby naraz kilkadziesiąt
        # starych ogłoszeń.
        seeded = set(meta.get("seeded_pages") or [])
        for page in self.options.get("pages", []):
            try:
                # verify_ssl: false — tylko dla stron z błędnie skonfigurowanym
                # certyfikatem (np. BIP policji). Czytamy publiczną stronę, nic nie wysyłamy.
                verify = bool(page.get("verify_ssl", True))
                if not verify:
                    import urllib3
                    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
                r = session.get(page["url"], verify=verify)
                r.raise_for_status()
            except Exception as e:  # jedna strona nie może zatrzymać pozostałych
                errors.append(f"{page.get('name', page['url'])}: {e}")
                continue
            first_time = page["url"] not in seeded
            for url, text in extract_links(r.text, page["url"], r.url, page):
                out.append(
                    Listing(
                        source=self.key,
                        source_name=f"{self.name}: {page.get('name', '')}".rstrip(": "),
                        id=make_id(url),
                        title=text or url,
                        url=url,
                        category=page.get("category", CAT_OTHER),
                        silent=first_time,
                    )
                )
            seeded.add(page["url"])
        meta["seeded_pages"] = sorted(seeded)
        if errors and not out:
            raise RuntimeError("; ".join(errors))
        if errors:
            meta["last_page_errors"] = errors
        else:
            meta.pop("last_page_errors", None)
        return out
