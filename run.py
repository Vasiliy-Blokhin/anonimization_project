"""Точка входа сервиса обезличивания.

Запуск:
    python run.py [--host 127.0.0.1] [--port 7100]

Совместимость: Python 3.10+
"""
from __future__ import annotations

import argparse

import uvicorn


def main() -> None:
    parser = argparse.ArgumentParser(description="Сервис автоматического обезличивания проектов")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=7100)
    parser.add_argument("--reload", action="store_true", help="автоперезагрузка (разработка)")
    args = parser.parse_args()

    uvicorn.run(
        "app.main:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
        app_dir=None,
    )


if __name__ == "__main__":
    main()
