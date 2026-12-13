"""Alerty e-mail portali nieruchomości (Idealista, Fotocasa, Habitaclia, pisos.com, ...) → Telegram.

Portale prywatne nie mają publicznego API i blokują roboty, ale wysyłają e-maile
o nowych ogłoszeniach dla zapisanych wyszukiwań. Czytamy osobną skrzynkę przez
IMAP (tylko do odczytu, BODY.PEEK — wiadomości zostają nieprzeczytane),
wyciągamy linki do ogłoszeń i wysyłamy każde jako osobną wiadomość.
Linków z e-maili nie otwieramy (żadnych „kliknięć” w imieniu użytkownika).

Sekrety (GitHub → Settings → Secrets): IMAP_HOST, IMAP_USER, IMAP_PASSWORD,
opcjonalnie IMAP_PORT (993) i IMAP_FOLDER (INBOX). Brak sekretów = źródło wyłączone.
Repozytorium jest publiczne, więc do logów nie trafia treść e-maili, a w stanie
zapisujemy tylko skróty (hash) identyfikatorów.
"""
from __future__ import annotations

import email
import hashlib
import imaplib
import os
import re
from datetime import date, timedelta
from email import policy
from email.utils import parseaddr
from urllib.parse import parse_qs, unquote, urlsplit, urlunsplit

from bs4 import BeautifulSoup

from ..models import CAT_OTHER, CAT_REAL_ESTATE, Listing
from ..util import clean_text, parse_es_number
from .base import IsSeen, Source, SourceDisabled

# (domena, nazwa, wzorzec ID ogłoszenia w adresie). None = rozpoznanie ogólne (długi numer w ścieżce).
PORTALS: list[tuple[str, str, str | None]] = [
    ("idealista.com", "Idealista", r"idealista\.com/(?:[a-z]{2}/)?inmueble/(\d+)"),
    ("fotocasa.es", "Fotocasa", r"fotocasa\.es/[^\s\"'<>?#]*?/(\d{6,})/d(?:[/?#]|$)"),
    ("habitaclia.com", "Habitaclia", r"habitaclia\.com/[^\s\"'<>?#]*?-i(\d{6,})\.htm"),
    ("pisos.com", "pisos.com", r"pisos\.com/(?:comprar|alquilar)/[^\s\"'<>/?#]+-(\d{6,}(?:_\d+)?)/?"),
    ("milanuncios.com", "Milanuncios", r"milanuncios\.com/[^\s\"'<>?#]*?-(\d{6,})\.htm"),
    ("yaencontre.com", "yaencontre", r"yaencontre\.com/[^\s\"'<>?#]*?/inmueble-([\w-]+)"),
    ("kyero.com", "Kyero", r"kyero\.com/(?:[a-z]{2}/)?property/(\d+)"),
    ("thinkspain.com", "thinkSPAIN", r"thinkspain\.com/property-for-(?:sale|rent)/(\d+)"),
    ("trovit.es", "Trovit", None),
    ("spainhouses.net", "Spainhouses", None),
    ("indomio.es", "Indomio", None),
    ("enalquiler.com", "enalquiler", None),
    ("tucasa.com", "tucasa", None),
    ("altamirainmuebles.com", "Altamira", None),
    ("solvia.es", "Solvia", None),
    ("servihabitat.com", "Servihabitat", None),
    ("haya.es", "Haya", None),
    ("alisedainmobiliaria.com", "Aliseda", None),
    ("bidx1.com", "BidX1", None),
    ("casaktua.com", "Casaktua", None),
    ("wallapop.com", "Wallapop", None),
]

EXCLUDE_RE = re.compile(
    r"unsubscri|darse de baja|\bbaja\b|desuscri|cancelar|preferenc|privacidad|privacy|cookies|"
    r"aviso legal|condiciones|t[eé]rminos|ayuda|\bhelp\b|soporte|contacto|"
    r"apps\.apple|play\.google|facebook|twitter|instagram|linkedin|youtube|tiktok|pinterest|whatsapp|"
    r"/alertas?\b|/alerts?\b|/mis-|/usuario|/login|/registro|/perfil|/account|gestionar|manage|configura",
    re.I,
)
LIST_LINK_RE = re.compile(r"ver todos|todos los anuncios|m[aá]s anuncios|ver resultados|tu b[uú]squeda|see all", re.I)
GENERIC_TEXT = re.compile(
    r"^(ver|ver m[aá]s|ver anuncio|ver inmueble|ver piso|ver vivienda|ver detalles?|m[aá]s informaci[oó]n|"
    r"detalles?|haz clic|pulsa aqu[ií]|aqu[ií]|click|view|see more|more|contactar|llamar|guardar|me gusta)\W*$",
    re.I,
)
PROPERTY_RE = re.compile(
    r"piso|casa|chalet|apartamento|[aá]tico|d[uú]plex|estudio|bungalow|adosado|planta baja|vivienda|"
    r"\blocal\b|garaje|parking|terreno|parcela|solar|nave|oficina|trastero|finca|habitaci[oó]n|loft|villa|"
    r"\bm²|\bm2\b|dormitorio|\bhabs?\b",
    re.I,
)
PRICE_RE = re.compile(r"(\d{1,3}(?:[.  ]\d{3})+|\d{3,7})(?:,\d{1,2})?\s?(?:€|eur\b|euros)", re.I)
RENT_RE = re.compile(r"alquil|lloguer|\brent\b|for-rent|/mes\b|al mes|mensual", re.I)
SALE_RE = re.compile(r"comprar|venta|en-venta|for-sale|vendo|\bsale\b", re.I)
REDIRECT_KEYS = ("url", "u", "redirect", "redirect_url", "redirectUrl", "target", "dest",
                 "destination", "link", "r", "to", "goto", "q")
URL_RE = re.compile(r"https?://[^\s<>\"')\]]+")


def portal_for_host(host: str) -> tuple[str, str, str | None] | None:
    host = (host or "").lower()
    for dom, name, pat in PORTALS:
        if host == dom or host.endswith("." + dom):
            return dom, name, pat
    return None


def unwrap(url: str) -> str:
    """Odpakowuje przekierowania z adresem docelowym w parametrze (url=, u=, redirect=...)."""
    for _ in range(3):
        try:
            qs = parse_qs(urlsplit(url).query)
        except ValueError:
            break
        nxt = None
        for k in REDIRECT_KEYS:
            for v in qs.get(k, []):
                v = unquote(v)
                if v.startswith(("http://", "https://")):
                    nxt = v
                    break
            if nxt:
                break
        if not nxt:
            break
        url = nxt
    return url


def strip_query(url: str) -> str:
    sp = urlsplit(url)
    return urlunsplit((sp.scheme, sp.netloc, sp.path, "", ""))


def extract_anchors(html: str) -> list[tuple[str, str, str]]:
    """(href, tekst linku, tekst otoczenia ≤ 600 znaków)."""
    soup = BeautifulSoup(html, "html.parser")
    for t in soup(["style", "script", "head", "title"]):
        t.decompose()
    out = []
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if not href.lower().startswith(("http://", "https://")):
            continue
        img = a.find("img")
        text = clean_text(a.get_text(" ")) or clean_text(a.get("title") or "") or (
            clean_text(img.get("alt") or "") if img else "")
        # контекст: самый маленький блок вокруг ссылки, где есть цена (не длиннее 600 знаков)
        ctx = ""
        node = a
        for _ in range(6):
            node = node.parent
            if node is None:
                break
            t = clean_text(node.get_text(" "))
            if len(t) > 600:
                break
            ctx = t
            if len(t) >= 15 and PRICE_RE.search(t):
                break
        out.append((href, text, ctx))
    return out


def extract_text_links(text: str) -> list[tuple[str, str, str]]:
    out = []
    lines = (text or "").splitlines()
    for i, line in enumerate(lines):
        for m in URL_RE.finditer(line):
            ctx = clean_text(" ".join(lines[max(0, i - 3):i + 1]))[:600]
            out.append((m.group(0), "", ctx))
    return out


def _bodies(msg) -> tuple[str, str]:
    html_body, text_body = "", ""
    for part in msg.walk():
        if part.get_content_maintype() == "multipart" or part.get_content_disposition() == "attachment":
            continue
        ctype = part.get_content_type()
        if ctype not in ("text/html", "text/plain"):
            continue
        try:
            content = part.get_content()
        except Exception:  # noqa: BLE001 — битая кодировка
            payload = part.get_payload(decode=True) or b""
            content = payload.decode(part.get_content_charset() or "utf-8", "replace")
        if ctype == "text/html" and not html_body:
            html_body = content
        elif ctype == "text/plain" and not text_body:
            text_body = content
    return html_body, text_body


def _hid(*parts: str) -> str:
    return hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()[:20]


def parse_message(raw: bytes, source_key: str, source_name: str) -> list[Listing]:
    msg = email.message_from_bytes(raw, policy=policy.default)
    subject = clean_text(str(msg.get("Subject", "") or ""))
    sender_name, sender_addr = parseaddr(str(msg.get("From", "") or ""))
    sender_dom = sender_addr.split("@")[-1].lower() if "@" in sender_addr else ""
    sender_portal = portal_for_host(sender_dom)
    html_body, text_body = _bodies(msg)
    anchors = extract_anchors(html_body) if html_body else extract_text_links(text_body)

    recs: dict[tuple[str, str], dict] = {}
    other_links: list[str] = []
    for href, text, ctx in anchors:
        url = unwrap(href)
        sp = urlsplit(url)
        if EXCLUDE_RE.search(text) or EXCLUDE_RE.search(sp.path) or EXCLUDE_RE.search(sp.netloc):
            continue
        portal = portal_for_host(sp.hostname or "")
        lid, clean = None, url
        if portal and portal[2]:
            m = re.search(portal[2], url)
            if m:
                lid, clean = m.group(1), strip_query(url)
        if lid is None and portal:
            m = re.search(r"/(\d{5,})(?:[/_.\-]|$)", sp.path)
            if m:
                lid = m.group(1)
        if lid is None and sender_portal and not portal and text and PROPERTY_RE.search(text) \
                and not LIST_LINK_RE.search(text) and PRICE_RE.search(f"{text} {ctx}"):
            # непрозрачная ссылка-счётчик рассылки: определяем объявление по тексту и цене
            portal = sender_portal
            pm = PRICE_RE.search(f"{text} {ctx}")
            lid = "t" + _hid((text or ctx)[:80].lower(), pm.group(0) if pm else "")[:12]
        if lid is None:
            if url not in other_links:
                other_links.append(url)
            continue
        rec = recs.setdefault((portal[1], lid), {"url": clean, "texts": [], "ctx": []})
        if text:
            rec["texts"].append(text)
        if ctx:
            rec["ctx"].append(ctx)

    out: list[Listing] = []
    for (portal_name, lid), rec in recs.items():
        texts = [t for t in rec["texts"] if len(t) >= 8 and not GENERIC_TEXT.match(t)
                 and not PRICE_RE.fullmatch(t.strip())]
        ctx = rec["ctx"][0] if rec["ctx"] else ""
        title = max(texts, key=len) if texts else (ctx[:140] if ctx else f"Объявление {portal_name}")
        blob = " ".join(rec["texts"] + rec["ctx"][:1])
        pm = PRICE_RE.search(blob)
        price = parse_es_number(re.sub(r"(?<=\d)[ \u00a0](?=\d{3})", "", pm.group(0))) if pm else None
        kind = "Аренда" if RENT_RE.search(f"{rec['url']} {blob}") else (
            "Продажа" if SALE_RE.search(f"{rec['url']} {blob}") else "")
        extra = [f"Письмо: {subject[:150]}"] if subject else []
        out.append(Listing(
            source=source_key,
            source_name=f"{source_name}: {portal_name}",
            id=_hid(portal_name, lid),
            title=title[:300],
            url=rec["url"],
            category=CAT_REAL_ESTATE,
            subcategory=kind,
            price=price,
            price_label="Цена",
            currency="€",
            extra=extra,
        ))

    if not out:
        # письмо без распознанных объявлений (подтверждение подписки, DOGV, новый формат) — пересылаем кратко
        mid = str(msg.get("Message-ID", "") or "") or f"{subject}|{msg.get('Date', '')}"
        who = clean_text(sender_name) or sender_dom or "почта"
        out.append(Listing(
            source=source_key,
            source_name=f"{source_name}: {who}",
            id=_hid("msg", mid),
            title=f"📧 {subject or '(без темы)'}",
            url=other_links[0] if other_links else "",
            category=CAT_OTHER,
            extra=([f"Ещё ссылка: {u[:200]}" for u in other_links[1:3]]
                   + ["Объявления в письме не распознаны — откройте ссылку или почту"]),
        ))
    return out


class EmailAlertsSource(Source):
    allow_empty_seed = True
    private_errors = True

    def fetch(self, session, is_seen: IsSeen, meta: dict) -> list[Listing]:
        host = os.environ.get("IMAP_HOST", "").strip()
        user = os.environ.get("IMAP_USER", "").strip()
        password = os.environ.get("IMAP_PASSWORD", "")
        if not (host and user and password):
            raise SourceDisabled("почта не настроена (нет секретов IMAP_HOST / IMAP_USER / IMAP_PASSWORD)")
        port = int(os.environ.get("IMAP_PORT", "").strip() or 993)
        folder = os.environ.get("IMAP_FOLDER", "").strip() or self.options.get("folder", "INBOX")
        max_msgs = int(self.options.get("max_messages", 40))
        first_days = int(self.options.get("first_run_days", 2))

        imap = imaplib.IMAP4_SSL(host, port, timeout=60)
        try:
            imap.login(user, password)
            typ, _ = imap.select(f'"{folder}"', readonly=True)
            if typ != "OK":
                raise RuntimeError("IMAP: папка не найдена")
            uv = (imap.response("UIDVALIDITY")[1] or [b""])[0]
            uv = uv.decode() if isinstance(uv, bytes) else str(uv or "")
            if meta.get("uidvalidity") and meta.get("uidvalidity") != uv:
                meta.pop("last_uid", None)       # ящик пересоздан — начинаем заново
                meta.pop("pending", None)
            meta["uidvalidity"] = uv

            # Сдвигаем «отметку» только когда всё из прошлой пачки уже отправлено
            pend = meta.get("pending")
            if pend and all(is_seen(i) for i in pend.get("ids", [])):
                meta["last_uid"] = pend["uid"]
                meta.pop("pending", None)

            last = meta.get("last_uid")
            if last is None:
                # первый запуск: старую почту пропускаем, письма за последние дни разберём в следующий раз
                since = (date.today() - timedelta(days=first_days)).strftime("%d-%b-%Y")
                _, d_all = imap.uid("SEARCH", None, "ALL")
                _, d_new = imap.uid("SEARCH", None, f"SINCE {since}")
                all_uids = [int(x) for x in (d_all[0] or b"").split()]
                recent = [int(x) for x in (d_new[0] or b"").split()]
                meta["last_uid"] = (min(recent) - 1) if recent else (max(all_uids) if all_uids else 0)
                return []

            _, data = imap.uid("SEARCH", None, f"UID {int(last) + 1}:*")
            uids = sorted(u for u in (int(x) for x in (data[0] or b"").split()) if u > int(last))[:max_msgs]
            out: list[Listing] = []
            for u in uids:
                _, msgdata = imap.uid("FETCH", str(u), "(BODY.PEEK[])")
                raw = next((part[1] for part in msgdata or [] if isinstance(part, tuple)), None)
                if raw:
                    out.extend(parse_message(raw, self.key, self.name))
            if uids:
                meta["pending"] = {"uid": uids[-1], "ids": [l.id for l in out]}
            return out
        finally:
            try:
                imap.logout()
            except Exception:  # noqa: BLE001
                pass
