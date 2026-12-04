from __future__ import annotations

from .amw import AmwSource
from .base import Source
from .kas import KasSource
from .komornik import KomornikSource
from .page_watch import PageWatchSource

SOURCE_TYPES: dict[str, type[Source]] = {
    "kas": KasSource,
    "komornik": KomornikSource,
    "amw": AmwSource,
    "page_watch": PageWatchSource,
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
