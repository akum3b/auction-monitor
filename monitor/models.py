from __future__ import annotations

from dataclasses import dataclass, field

CAT_AUTO = "auto"
CAT_REAL_ESTATE = "nieruchomosci"
CAT_OTHER = "inne"

CATEGORY_ICONS = {
    CAT_AUTO: "🚗",
    CAT_REAL_ESTATE: "🏠",
    CAT_OTHER: "📦",
}


@dataclass
class Listing:
    """Jedno ogłoszenie z dowolnego źródła."""

    source: str          # klucz źródła, np. "kas"
    source_name: str     # nazwa do wyświetlenia, np. "eLicytacje KAS"
    id: str              # unikalny w obrębie źródła
    title: str
    url: str
    category: str = CAT_OTHER
    subcategory: str = ""
    price: float | None = None        # cena wywołania / wywoławcza (zł)
    estimate: float | None = None     # suma oszacowania / wartość szacunkowa (zł)
    currency: str = "zł"
    location: str = ""
    published: str = ""               # tekst daty publikacji
    auction_start: str = ""           # tekst daty rozpoczęcia licytacji / przetargu
    auction_end: str = ""
    deposit_due: str = ""             # termin wpłaty wadium
    extra: list[str] = field(default_factory=list)  # dodatkowe linie
    silent: bool = False  # True = zapamiętaj bez powiadomienia (np. pierwsze pobranie nowej strony)
    price_label: str = "Стартовая цена"  # podpis ceny w wiadomości (aukcje / sprzedaż / najem)
    area_text: str = ""   # tekst do filtra obszaru (np. miejscowość); pusty = location + title
    chat: str = ""        # klucz czatu Telegram ("" = główny), ustawiany z konfiguracji źródła
