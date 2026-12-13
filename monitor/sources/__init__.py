from __future__ import annotations

from .amw import AmwSource
from .base import Source
from .email_alerts import EmailAlertsSource
from .es_bop_alicante import BopAlicanteSource
from .es_boe_subastas import BoeSubastasSource
from .es_casa47 import Casa47Source
from .es_boe_sumario import BoeSumarioSource
from .es_escrapalia import EscrapaliaSource
from .es_tgss import TgssSource
from .kas import KasSource
from .komornik import KomornikSource
from .page_watch import PageWatchSource
from .rss import RssSource

SOURCE_TYPES: dict[str, type[Source]] = {
    "kas": KasSource,
    "komornik": KomornikSource,
    "amw": AmwSource,
    "page_watch": PageWatchSource,
    # Испания
    "es_boe_subastas": BoeSubastasSource,
    "es_tgss": TgssSource,
    "es_boe_sumario": BoeSumarioSource,
    "es_escrapalia": EscrapaliaSource,
    "es_bop_alicante": BopAlicanteSource,
    "es_casa47": Casa47Source,
    # универсальные
    "rss": RssSource,
    "email_alerts": EmailAlertsSource,
}


def build_sources(config: dict) -> list[Source]:
    sources: list[Source] = []
    for key, cfg in (config.get("sources") or {}).items():
        if not cfg or not cfg.get("enabled", True):
            continue
        type_name = cfg.get("type", key)
        cls = SOURCE_TYPES.get(type_name)
        if cls is None:
            raise ValueError(f"Nieznany typ źródła '{type_name}' (źródło '{key}')")
        sources.append(cls(key, cfg.get("name", key), cfg))
    return sources
