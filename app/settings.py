"""Настройки сервиса (подключения), хранимые в JSON-файле.

Данные журналов — строго в PostgreSQL; этот файл содержит только параметры
подключения (конфигурацию), без которых до PostgreSQL не достучаться.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from .config import STORAGE_DIR

# секреты и URL подключений — из .env в корне проекта (см. .env.example);
# реальные переменные окружения имеют приоритет
load_dotenv(Path(__file__).resolve().parent.parent / ".env")

SETTINGS_PATH = Path(STORAGE_DIR) / "service_settings.json"

DEFAULTS: dict[str, Any] = {
    "storage_pg": {
        "host": os.environ.get("PGHOST", "localhost"),
        "port": int(os.environ.get("PGPORT", "5432")),
        "user": os.environ.get("PGUSER", "postgres"),
        "password": os.environ.get("PGPASSWORD", ""),
    },
    "ai": {
        "url": os.environ.get("AI_MANAGER_URL",
                              "https://iox-ai-manager.duckdns.org:8443/"),
        "password": os.environ.get("AI_MANAGER_PASSWORD", ""),
        "model": os.environ.get("AI_MANAGER_MODEL", ""),
    },
}


def load_settings() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(json.dumps(DEFAULTS))  # глубокая копия
    try:
        raw = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return data
    for section, values in raw.items():
        if isinstance(values, dict) and section in data:
            data[section].update({k: v for k, v in values.items()})
    return data


def save_settings(patch: dict[str, dict[str, Any]]) -> dict[str, Any]:
    current = load_settings()
    for section, values in patch.items():
        if isinstance(values, dict):
            current.setdefault(section, {}).update(values)
    SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS_PATH.write_text(
        json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8")
    return current
