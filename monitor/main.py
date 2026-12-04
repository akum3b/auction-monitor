"""Uruchomienie: python -m monitor.main [--config config.yaml] [--dry-run] [--test-telegram]"""
from __future__ import annotations

import argparse
import logging
import os
import sys
from datetime import date

import yaml

from .http import make_session
from .models import Listing
from .notify import Telegram, TelegramError, esc, format_digest, format_listing
from .sources import build_sources
from .state import State

log = logging.getLogger("monitor")


def load_config(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def run(config: dict, state: State, tg: Telegram, session) -> int:
    """Zwraca liczbę źródeł, które zakończyły się błędem."""
    settings = config.get("settings") or {}
    max_messages = int(settings.get("max_messages_per_run", 60))
    notify_after = int(settings.get("notify_after_failures", 3))
    today = date.today().isoformat()

    to_send: list[Listing] = []
    service_msgs: list[str] = []
    failed = 0

    for src in build_sources(config):
        st = state.source(src.key)
        try:
            listings = src.fetch(session, lambda i, k=src.key: state.is_seen(k, i), st["meta"])
        except Exception as e:  # noqa: BLE001 — один источник не должен ронять остальные
            failed += 1
            st["fail_count"] += 1
            log.warning("Источник %s: ошибка (%s подряд): %s", src.key, st["fail_count"], e)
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
            service_msgs.append(
                f"🟢 Подключён источник <b>{esc(src.name)}</b>: запомнил {len(listings)} текущих объявлений. "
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
            tg.send(format_listing(l))
        except TelegramError as e:
            # не помечаем как увиденное — отправим в следующий раз
            log.error("Отправка остановлена: %s", e)
            return failed + 1
        state.mark_seen(l.source, l.id, today)

    if overflow:
        header = (
            f"📋 Ещё {len(overflow)} новых объявлений (лимит {max_messages} сообщений за проверку). "
            "Кратко:"
        )
        for msg in format_digest(overflow, header):
            try:
                tg.send(msg)
            except TelegramError as e:
                log.error("Отправка сводки остановлена: %s", e)
                return failed + 1
        for l in overflow:
            state.mark_seen(l.source, l.id, today)

    state.prune(int(settings.get("retention_days", 120)))
    return failed


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Монитор аукционов → Telegram")
    p.add_argument("--config", default="config.yaml")
    p.add_argument("--state", default=None, help="путь к файлу состояния (по умолчанию из config)")
    p.add_argument("--dry-run", action="store_true", help="печатать сообщения вместо отправки и не сохранять состояние")
    p.add_argument("--test-telegram", action="store_true", help="отправить тестовое сообщение и выйти")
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

    session = make_session()
    tg = Telegram(token, chat_id, dry_run=args.dry_run)

    if args.test_telegram:
        try:
            tg.send("✅ Монитор аукционов: связь с Telegram работает.")
        except TelegramError as e:
            log.error("%s", e)
            return 1
        return 0

    state = State(state_path)
    failed = run(config, state, tg, session)
    if not args.dry_run:
        state.save()
    log.info("Готово. Отправлено сообщений: %d, источников с ошибкой: %d", tg.sent, failed)
    # Ошибки источников не делают запуск «красным» — о них сообщаем в Telegram.
    return 0


if __name__ == "__main__":
    sys.exit(main())
