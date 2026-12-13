"""Formatowanie wiadomości i wysyłka do Telegrama."""
from __future__ import annotations

import html
import time

import requests

from .models import CATEGORY_ICONS, Listing
from .util import fmt_money

TELEGRAM_LIMIT = 4096


def esc(text: str) -> str:
    return html.escape(text or "", quote=False)


def format_listing(l: Listing) -> str:
    icon = CATEGORY_ICONS.get(l.category, "📦")
    lines = [f"{icon} <b>{esc(l.title[:300])}</b>"]
    if l.subcategory:
        lines.append(f"🏷 {esc(l.subcategory)}")
    if l.price is not None:
        lines.append(f"💰 {esc(l.price_label)}: <b>{esc(fmt_money(l.price, l.currency))}</b>")
    if l.estimate is not None:
        lines.append(f"📊 Оценка: {esc(fmt_money(l.estimate, l.currency))}")
    if l.location:
        lines.append(f"📍 {esc(l.location)}")
    if l.auction_start and l.auction_end:
        lines.append(f"📅 Торги: {esc(l.auction_start)} — {esc(l.auction_end)}")
    elif l.auction_start:
        lines.append(f"📅 Торги: {esc(l.auction_start)}")
    if l.deposit_due:
        lines.append(f"💳 Залог (wadium) до: {esc(l.deposit_due)}")
    for e in l.extra:
        lines.append(f"ℹ️ {esc(e)}")
    if l.published:
        lines.append(f"🕒 Опубликовано: {esc(l.published)}")
    lines.append(f"🏛 {esc(l.source_name)}")
    if l.url:
        lines.append(f'🔗 <a href="{html.escape(l.url, quote=True)}">Открыть объявление</a>')
    text = "\n".join(lines)
    return text[:TELEGRAM_LIMIT]


def format_digest(items: list[Listing], header: str) -> list[str]:
    """Сводка для избытка объявлений: делим на сообщения ≤ 4096 символов."""
    messages: list[str] = []
    current = esc(header)
    for l in items:
        icon = CATEGORY_ICONS.get(l.category, "📦")
        price = f" — {fmt_money(l.price, l.currency)}" if l.price is not None else ""
        if l.url:
            line = f'\n{icon} <a href="{html.escape(l.url, quote=True)}">{esc(l.title[:120])}</a>{esc(price)}'
        else:
            line = f"\n{icon} {esc(l.title[:120])}{esc(price)}"
        if len(current) + len(line) > TELEGRAM_LIMIT - 50:
            messages.append(current)
            current = esc(header + " (продолжение)")
        current += line
    messages.append(current)
    return messages


class TelegramError(RuntimeError):
    pass


class Telegram:
    """Wysyłka do Telegrama. `chats` — dodatkowe czaty: {"elche": "-100123..."}.

    Klucz "" (lub nieznany / nieustawiony) = główny czat `chat_id`.
    """

    def __init__(self, token: str, chat_id: str, session: requests.Session | None = None,
                 min_interval: float = 1.1, dry_run: bool = False, chats: dict[str, str] | None = None):
        self.token = token
        self.chat_id = chat_id
        self.chats = {k: v for k, v in (chats or {}).items() if v}
        self.session = session or requests.Session()
        self.min_interval = min_interval
        self.dry_run = dry_run
        self._last = 0.0
        self.sent = 0
        self.migrations: list[tuple[str, str]] = []   # (klucz czatu, nowy chat_id)

    def resolve(self, chat: str = "") -> str:
        return self.chats.get(chat) or self.chat_id

    def get_updates(self) -> list[dict]:
        """Ostatnie aktualizacje bota (bez potwierdzania — nie przekazujemy offset)."""
        r = self.session.get(f"https://api.telegram.org/bot{self.token}/getUpdates",
                             params={"timeout": 0, "allowed_updates": '["message","channel_post","my_chat_member","chat_member"]'},
                             timeout=30)
        try:
            data = r.json()
        except ValueError:
            data = {}
        if r.status_code != 200 or not data.get("ok"):
            raise TelegramError(f"Telegram ответил {r.status_code}: {data.get('description', '')}")
        return data.get("result") or []

    def send(self, text: str, chat: str = "") -> None:
        if self.dry_run:
            print(f"----- [dry-run] сообщение (чат '{chat or 'основной'}') -----")
            print(text)
            self.sent += 1
            return
        url = f"https://api.telegram.org/bot{self.token}/sendMessage"
        payload = {
            "chat_id": self.resolve(chat),
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        for attempt in range(5):
            wait = self.min_interval - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            try:
                r = self.session.post(url, json=payload, timeout=30)
            except requests.RequestException as e:
                if attempt == 4:
                    raise TelegramError(f"Сеть: {e}") from e
                time.sleep(3 * (attempt + 1))
                continue
            self._last = time.monotonic()
            if r.status_code == 200:
                self.sent += 1
                return
            data = {}
            try:
                data = r.json()
            except ValueError:
                pass
            if r.status_code == 429:
                retry = int((data.get("parameters") or {}).get("retry_after", 5))
                time.sleep(retry + 1)
                continue
            new_id = (data.get("parameters") or {}).get("migrate_to_chat_id")
            if r.status_code == 400 and new_id:
                # Группа превращена в супергруппу — у неё новый chat_id
                new_id = str(new_id)
                if chat and chat in self.chats:
                    self.chats[chat] = new_id
                else:
                    self.chat_id = new_id
                self.migrations.append((chat, new_id))
                payload["chat_id"] = new_id
                continue
            if r.status_code == 400 and "parse" in str(data.get("description", "")).lower():
                # Ошибка разметки — отправим тем же текстом без HTML
                payload = {k: v for k, v in payload.items() if k != "parse_mode"}
                continue
            if r.status_code >= 500 and attempt < 4:
                time.sleep(3 * (attempt + 1))
                continue
            # Токен/чат указаны неверно и т.п. — без расшифровки токена в тексте ошибки
            raise TelegramError(f"Telegram ответил {r.status_code}: {data.get('description', '')}")
        raise TelegramError("Не удалось отправить сообщение после нескольких попыток")
