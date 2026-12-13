"""Filtr obszaru (np. Elche i okolice).

Porównujemy znormalizowane nazwy miejscowości (małe litery, bez akcentów,
znaki interpunkcyjne -> spacje) jako całe słowa/frazy, np.
"CL MARIO PASTOR SEMPERE (ELCHE/ELX)" -> " cl mario pastor sempere elche elx ".
Kody pocztowe są opcjonalne (lista w config.yaml).
"""
from __future__ import annotations

import re
import unicodedata

# Domyślny obszar „elche”: Elche/Elx + sąsiednie gminy w promieniu ok. 25 km.
# Celowo pominięto niejednoznaczne nazwy (np. „Dolores”, „San Isidro”, „La Marina”),
# które w tekstach urzędowych często znaczą coś innego. Listę można zmienić w config.yaml.
DEFAULT_AREAS: dict[str, dict] = {
    "elche": {
        "name": "Эльче и окрестности",
        "towns": [
            "Elche", "Elx", "Torrellano", "El Altet",
            "Santa Pola", "Gran Alacant",
            "Crevillent", "Crevillente",
            "Aspe",
            "Alicante", "Alacant",
            "San Vicente del Raspeig", "Sant Vicent del Raspeig", "Raspeig",
            "Sant Joan d'Alacant", "San Juan de Alicante",
            "Mutxamel", "Muchamiel",
            "El Campello",
            "Novelda", "Monforte del Cid", "Agost",
            "Hondón de las Nieves", "El Fondó de les Neus", "La Romana",
            "Albatera", "Catral", "San Fulgencio", "Guardamar del Segura", "Guardamar",
        ],
        "postal_codes": [],
    }
}


def normalize(text: str) -> str:
    t = unicodedata.normalize("NFKD", text or "")
    t = "".join(ch for ch in t if not unicodedata.combining(ch)).lower()
    t = re.sub(r"[^a-z0-9]+", " ", t)
    return f" {t.strip()} "


class Area:
    def __init__(self, key: str, name: str, towns: list[str], postal_codes: list[str] | None = None):
        self.key = key
        self.name = name
        self.towns = [n for n in (normalize(t).strip() for t in towns) if n]
        self.postal_codes = [str(p).strip() for p in (postal_codes or []) if str(p).strip()]

    def matches(self, text: str) -> bool:
        norm = normalize(text)
        if any(f" {t} " in norm for t in self.towns):
            return True
        if self.postal_codes:
            for cp in re.findall(r"\b\d{5}\b", text or ""):
                if any(cp.startswith(p) for p in self.postal_codes):
                    return True
        return False


def get_area(key: str | None, config: dict | None) -> Area | None:
    if not key:
        return None
    defs = dict(DEFAULT_AREAS)
    defs.update((config or {}).get("areas") or {})
    d = defs.get(key)
    if d is None:
        raise ValueError(f"Неизвестная зона '{key}' (добавьте её в раздел areas: в config.yaml)")
    return Area(key, d.get("name", key), d.get("towns", []), d.get("postal_codes", []))
