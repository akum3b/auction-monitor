"""Zapamiętane ogłoszenia (plik JSON w repozytorium)."""
from __future__ import annotations

import json
import os
from datetime import date, timedelta

STATE_VERSION = 1


class State:
    def __init__(self, path: str):
        self.path = path
        self.data: dict = {"version": STATE_VERSION, "sources": {}}
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict) and "sources" in loaded:
                self.data = loaded

    def source(self, key: str) -> dict:
        s = self.data["sources"].setdefault(key, {})
        s.setdefault("seen", {})
        s.setdefault("meta", {})
        s.setdefault("seeded", False)
        s.setdefault("fail_count", 0)
        s.setdefault("fail_notified", False)
        return s

    def is_seen(self, key: str, item_id: str) -> bool:
        return item_id in self.source(key)["seen"]

    def mark_seen(self, key: str, item_id: str, today: str | None = None) -> None:
        self.source(key)["seen"][item_id] = today or date.today().isoformat()

    def prune(self, retention_days: int) -> int:
        """Usuwa wpisy, których nie widzieliśmy od `retention_days` dni."""
        cutoff = (date.today() - timedelta(days=retention_days)).isoformat()
        removed = 0
        for s in self.data["sources"].values():
            seen = s.get("seen", {})
            old = [k for k, v in seen.items() if v < cutoff]
            for k in old:
                del seen[k]
            removed += len(old)
        return removed

    def save(self) -> None:
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=1, sort_keys=True)
            f.write("\n")
        os.replace(tmp, self.path)
