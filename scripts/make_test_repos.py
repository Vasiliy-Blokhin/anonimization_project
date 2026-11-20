"""Развёртывание демонстрационных репозиториев в целевую папку.

Копирует готовые демо-репозитории (Python/FastAPI-бэкенд, JS-фронтенд,
C#-АРМ оператора, Java-сервус радиационного контроля, SQL-миграции;
тематика: атомная энергетика) из test_projects/ в указанную папку, чтобы
проверить работу сервиса без риска для реальных данных.

Пример:
    python scripts/make_test_repos.py --target D:/demo-target
"""
from __future__ import annotations

import argparse
import shutil
from pathlib import Path

SOURCE = Path(__file__).resolve().parent.parent / "test_projects"


def main() -> int:
    parser = argparse.ArgumentParser(description="Развёртывание тестовых репозиториев")
    parser.add_argument("--target", required=True, help="целевая папка проекта")
    args = parser.parse_args()

    target = Path(args.target).resolve()
    target.mkdir(parents=True, exist_ok=True)
    for repo in sorted(p.name for p in SOURCE.iterdir() if p.is_dir()):
        src = SOURCE / repo
        dst = target / repo
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(src, dst)
        print(f"{repo} -> {dst}")
    print("Готово. Укажите эту папку как корневую при создании проекта в сервисе.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
