from __future__ import annotations

import re
from datetime import datetime
from zoneinfo import ZoneInfo

WARSAW = ZoneInfo("Europe/Warsaw")

# Kody TERYT województw (używane przez eLicytacje KAS)
VOIVODESHIPS = {
    "02": "dolnośląskie",
    "04": "kujawsko-pomorskie",
    "06": "lubelskie",
    "08": "lubuskie",
    "10": "łódzkie",
    "12": "małopolskie",
    "14": "mazowieckie",
    "16": "opolskie",
    "18": "podkarpackie",
    "20": "podlaskie",
    "22": "pomorskie",
    "24": "śląskie",
    "26": "świętokrzyskie",
    "28": "warmińsko-mazurskie",
    "30": "wielkopolskie",
    "32": "zachodniopomorskie",
}


def fmt_dt(value: str | None, with_time: bool = True) -> str:
    """ISO 8601 (z dowolną strefą) -> 'dd.mm.rrrr gg:mm' czasu warszawskiego."""
    if not value:
        return ""
    try:
        v = value.replace("Z", "+00:00")
        dt = datetime.fromisoformat(v)
    except ValueError:
        return value
    if dt.tzinfo is not None:
        dt = dt.astimezone(WARSAW)
    return dt.strftime("%d.%m.%Y %H:%M" if with_time else "%d.%m.%Y")


def fmt_date(value: str | None) -> str:
    """'2026-12-18' -> '18.12.2026'."""
    if not value:
        return ""
    try:
        return datetime.fromisoformat(value[:10]).strftime("%d.%m.%Y")
    except ValueError:
        return value


def fmt_money(value: float | None, currency: str = "zł") -> str:
    if value is None:
        return ""
    s = f"{value:,.2f}".replace(",", " ").replace(".", ",")
    if s.endswith(",00"):
        s = s[:-3]
    return f"{s} {currency}"


def parse_es_number(text: str) -> float | None:
    """'21.730,82 €' -> 21730.82 (format hiszpański: kropka = tysiące)."""
    if not text:
        return None
    m = re.search(r"\d[\d.]*(?:,\d+)?", text)
    if not m:
        return None
    return float(m.group(0).replace(".", "").replace(",", "."))


def parse_pl_number(text: str) -> float | None:
    """'1 182 000' / '75 133,33' -> float."""
    if not text:
        return None
    t = re.sub(r"[\s ]", "", text).replace(",", ".")
    m = re.search(r"\d+(?:\.\d+)?", t)
    return float(m.group(0)) if m else None


def clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()
