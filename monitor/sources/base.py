from __future__ import annotations

from typing import Callable

import requests

from ..models import Listing

IsSeen = Callable[[str], bool]


class SourceDisabled(Exception):
    """Źródło nie jest skonfigurowane (np. brak sekretów IMAP) — pomijamy bez alarmu."""


class Source:
    """Bazowa klasa źródła ogłoszeń."""

    key: str = ""
    name: str = ""
    # True — пустой результат при первом запуске нормален (например, сводка BOE без торгов)
    allow_empty_seed: bool = False
    # True — текст ошибки не печатаем в публичный лог GitHub (например, почта)
    private_errors: bool = False

    def __init__(self, key: str, name: str, options: dict | None = None):
        self.key = key
        self.name = name
        self.options = options or {}

    def fetch(self, session: requests.Session, is_seen: IsSeen, meta: dict) -> list[Listing]:
        """Zwraca listę bieżących ogłoszeń (nowych i już widzianych).

        `is_seen(id)` pozwala przerwać stronicowanie, gdy dojdziemy do
        ogłoszeń, które już znamy. `meta` to słownik zapisywany w stanie
        między uruchomieniami (np. najwyższe widziane ID).
        """
        raise NotImplementedError
