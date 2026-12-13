"""Uruchomienie: python -m monitor.main [--config config.yaml] [--dry-run] [--test-telegram] [--list-chats]"""
from __future__ import annotations

import argparse
import logging
import os
import sys
from datetime import date

import yaml

from .area import get_area
from .http import make_session
from .models import Listing
from .notify import Telegram, TelegramError, esc, format_digest, format_listing
from .sources import build_sources
from .sources.base import SourceDisabled
from .state import State

log = logging.getLogger("monitor")

# Dodatkowe czaty: klucz z config.yaml (chat: elche) -> zmienna środowiskowa z chat_id
CHAT_ENV = {"elche": "TELEGRAM_CHAT_ID_ELCHE"}


def load_config(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def chat_env_name(key: str) -> str:
    return CHAT_ENV.get(key, f"TELEGRAM_CHAT_ID_{key.upper()}")


def run(config: dict, state: State, tg: Telegram, session) -> int:
    """Zwraca liczbę źródeł, które zakończyły się błędem."""
    settings = config.get("settings") or {}
    max_messages = int(settings.get("max_messages_per_run", 60))
    notify_after = int(settings.get("notify_after_failures", 3))
    today = date.today().isoformat()

    to_send: list[Listing] = []
    service_msgs: list[str] = []   # служебные сообщения — всегда в основной чат
    failed = 0

    for src in build_sources(config):
        st = state.source(src.key)
        try:
            listings = src.fetch(session, lambda i, k=src.key: state.is_seen(k, i), st["meta"])
        except SourceDisabled as e:
            log.info("Источник %s пропущен: %s", src.key, e)
            continue
        except Exception as e:  # noqa: BLE001 — один источник не должен ронять остальные
            failed += 1
            st["fail_count"] += 1
            # для почты не печатаем текст ошибки в публичный лог
            shown = type(e).__name__ if getattr(src, "private_errors", False) else str(e)
            log.warning("Источник %s: ошибка (%s подряд): %s", src.key, st["fail_count"], shown)
            if st["fail_count"] >= notify_after and not st["fail_notified"]:
                service_msgs.append(
                    f"⚠️ Источник <b>{esc(src.name)}</b> не отвечает уже {st['fail_count']} проверок подряд.\n"
                    f"Ошибка: <code>{esc(str(e)[:300])}</code>\n"
                    "Сообщу, когда заработает."
                )
                st["fail_notified"] = True
            continue

        if st["fail_notified"]:
            service_msgs.append(f"✅ Источник <b>{esc(src.name)}</b> снова работает.")
        st["fail_count"] = 0
        st["fail_notified"] = False

        # убрать дубли внутри одного запуска
        uniq: dict[str, Listing] = {}
        for l in listings:
            uniq.setdefault(l.id, l)
        listings = list(uniq.values())

        # маршрут (чат), фильтр зоны и категорий из настроек источника
        area = get_area(src.options.get("area"), config)
        only_cats = src.options.get("only_categories")
        chat_key = src.options.get("chat", "") or ""
        for l in listings:
            l.chat = chat_key
            if area and not area.matches(l.area_text or f"{l.location} {l.title}"):
                l.silent = True
            if only_cats and l.category not in only_cats:
                l.silent = True

        new = [l for l in listings if not state.is_seen(src.key, l.id)]
        # обновляем дату «последний раз видели» для уже известных
        for l in listings:
            if state.is_seen(src.key, l.id):
                state.mark_seen(src.key, l.id, today)

        if not st["seeded"] and not listings and not getattr(src, "allow_empty_seed", False):
            # Пустой ответ при первом запуске подозрителен (сайт мог поменяться) —
            # не считаем источник подключённым, попробуем в следующий раз.
            log.warning("Источник %s: при первом запуске получено 0 объявлений", src.key)
            continue

        if not st["seeded"]:
            for l in listings:
                state.mark_seen(src.key, l.id, today)
            st["seeded"] = True
            in_area = sum(1 for l in listings if not l.silent)
            note = f" (в нужной зоне: {in_area})" if (area or only_cats) else ""
            service_msgs.append(
                f"🟢 Подключён источник <b>{esc(src.name)}</b>: запомнил {len(listings)} текущих объявлений{note}. "
                "Дальше буду присылать только новые."
            )
            log.info("Источник %s: первый запуск, запомнено %d", src.key, len(listings))
            continue

        silent = [l for l in new if l.silent]
        for l in silent:
            state.mark_seen(src.key, l.id, today)
        fresh = [l for l in new if not l.silent]
        # источники отдают сначала новые — переворачиваем, чтобы слать по порядку появления
        fresh.reverse()
        to_send.extend(fresh)
        log.info("Источник %s: всего %d, новых %d", src.key, len(listings), len(fresh))

    # служебные сообщения
    for msg in service_msgs:
        try:
            tg.send(msg)
        except TelegramError as e:
            log.error("Не удалось отправить служебное сообщение: %s", e)

    # объявления
    head, overflow = to_send[:max_messages], to_send[max_messages:]
    for l in head:
        try:
            tg.send(format_listing(l), chat=l.chat)
        except TelegramError as e:
            # не помечаем как увиденное — отправим в следующий раз
            log.error("Отправка остановлена: %s", e)
            report_migrations(tg)
            return failed + 1
        state.mark_seen(l.source, l.id, today)

    if overflow:
        by_chat: dict[str, list[Listing]] = {}
        for l in overflow:
            by_chat.setdefault(l.chat, []).append(l)
        for chat, items in by_chat.items():
            header = (
                f"📋 Ещё {len(items)} новых объявлений (лимит {max_messages} сообщений за проверку). "
                "Кратко:"
            )
            for msg in format_digest(items, header):
                try:
                    tg.send(msg, chat=chat)
                except TelegramError as e:
                    log.error("Отправка сводки остановлена: %s", e)
                    report_migrations(tg)
                    return failed + 1
            for l in items:
                state.mark_seen(l.source, l.id, today)

    report_migrations(tg)
    state.prune(int(settings.get("retention_days", 120)))
    return failed


def report_migrations(tg: Telegram) -> None:
    for key, new_id in tg.migrations:
        if not key:
            msg = (f"ℹ️ Основной чат стал супергруппой, новый chat_id: <code>{esc(new_id)}</code>. "
                   "Обновите секрет TELEGRAM_CHAT_ID.")
        else:
            msg = (f"ℹ️ Группа «{esc(key)}» стала супергруппой, новый chat_id: <code>{esc(new_id)}</code>. "
                   f"Обновите секрет {esc(chat_env_name(key))} — до этого сообщения туда всё равно доходят.")
        try:
            tg.send(msg)
        except TelegramError as e:
            log.error("Не удалось сообщить о смене chat_id: %s", e)
    tg.migrations.clear()


def list_chats(tg: Telegram) -> int:
    """Wysyła do głównego czatu listę czatów, w których bot widział zdarzenia (do konfiguracji grup)."""
    updates = tg.get_updates()
    chats: dict[str, tuple[str, str]] = {}
    migrated: list[str] = []
    for u in updates:
        for key in ("message", "edited_message", "channel_post", "my_chat_member", "chat_member"):
            obj = u.get(key) or {}
            chat = obj.get("chat") or {}
            if "id" not in chat:
                continue
            title = chat.get("title") or chat.get("username") or chat.get("first_name") or "?"
            chats[str(chat["id"])] = (title, chat.get("type", "?"))
            if obj.get("migrate_to_chat_id"):
                migrated.append(f"{title}: {chat['id']} → {obj['migrate_to_chat_id']}")
    groups = {cid: v for cid, v in chats.items() if v[1] in ("group", "supergroup", "channel")}
    if groups:
        lines = ["👥 Группы, где сейчас есть бот (скопируйте нужный chat_id):"]
        for cid, (title, typ) in groups.items():
            lines.append(f"• {esc(title)} ({esc(typ)}): <code>{esc(cid)}</code>")
    else:
        lines = ["👥 Бот пока не видит ни одной группы. Добавьте его в группу, напишите там любое сообщение "
                 "(например /start) и запустите проверку снова (данные Telegram хранит 24 часа)."]
    for m in migrated:
        lines.append(f"ℹ️ Группа стала супергруппой: {esc(m)} (используйте новый номер)")
    tg.send("\n".join(lines))
    log.info("Найдено групп: %d", len(groups))
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Монитор аукционов → Telegram")
    p.add_argument("--config", default="config.yaml")
    p.add_argument("--state", default=None, help="путь к файлу состояния (по умолчанию из config)")
    p.add_argument("--dry-run", action="store_true", help="печатать сообщения вместо отправки и не сохранять состояние")
    p.add_argument("--test-telegram", action="store_true", help="отправить тестовое сообщение и выйти")
    p.add_argument("--list-chats", action="store_true", help="прислать в основной чат список групп с ботом")
    args = p.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    config = load_config(args.config)
    settings = config.get("settings") or {}
    state_path = args.state or settings.get("state_file", "state/seen.json")

    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not args.dry_run and (not token or not chat_id):
        log.error("Не заданы TELEGRAM_BOT_TOKEN и/или TELEGRAM_CHAT_ID (секреты репозитория).")
        return 2

    # дополнительные чаты из config (chat: elche) -> секреты TELEGRAM_CHAT_ID_<KEY>
    chat_keys = {(c or {}).get("chat") for c in (config.get("sources") or {}).values()} - {None, ""}
    chats = {}
    for key in sorted(chat_keys):
        val = os.environ.get(chat_env_name(key), "").strip()
        if val:
            chats[key] = val
        else:
            log.info("Чат '%s' не настроен (%s) — его объявления идут в основной чат", key, chat_env_name(key))

    session = make_session()
    tg = Telegram(token, chat_id, dry_run=args.dry_run, chats=chats)

    if args.test_telegram:
        try:
            tg.send("✅ Монитор аукционов: связь с Telegram работает.")
            for key in chats:
                tg.send(f"✅ Монитор: этот чат подключён для объявлений «{esc(key)}».", chat=key)
        except TelegramError as e:
            log.error("%s", e)
            return 1
        return 0

    if args.list_chats:
        try:
            return list_chats(tg)
        except TelegramError as e:
            log.error("%s", e)
            return 1

    state = State(state_path)
    failed = run(config, state, tg, session)
    if not args.dry_run:
        state.save()
    log.info("Готово. Отправлено сообщений: %d, источников с ошибкой: %d", tg.sent, failed)
    # Ошибки источников не делают запуск «красным» — о них сообщаем в Telegram.
    return 0


if __name__ == "__main__":
    sys.exit(main())
