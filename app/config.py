"""Конфигурация сервиса."""
from __future__ import annotations

import os
from pathlib import Path

# Корень рабочей области сервиса (папка проекта anonimization_project)
WORKSPACE_ROOT = Path(__file__).resolve().parent.parent

# Папка служебных файлов (настройки подключений; данные журналов — в PostgreSQL)
STORAGE_DIR = Path(os.environ.get("ANON_STORAGE_DIR", WORKSPACE_ROOT / "storage"))

# Реестр проектов
PROJECTS_REGISTRY = STORAGE_DIR / "projects.json"

# Веб-статика
WEB_DIR = WORKSPACE_ROOT / "web"

# Папка с демонстрационными репозиториями для ручных проверок
DEMO_PROJECTS_DIR = WORKSPACE_ROOT / "test_projects"

DEFAULT_PORT = 7100

# Лимиты сканирования кодовой базы
MAX_FILE_SIZE_BYTES = 2 * 1024 * 1024  # 2 МБ на файл

SKIP_DIRS = {
    ".git", ".hg", ".svn", ".idea", ".vscode",
    "node_modules", "__pycache__", ".venv", "venv", "env",
    "dist", "build", ".next", ".nuxt", "coverage", ".mypy_cache",
    ".pytest_cache", "target", "bin", "obj", "vendor",
}
