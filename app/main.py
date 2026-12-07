"""Приложение FastAPI."""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from .api.routes import router
from .config import WEB_DIR
from .logging_setup import setup_logging

setup_logging()

app = FastAPI(
    title="Сервис обезличивания проектов",
    version=__version__,
    docs_url="/api/docs",
)

app.include_router(router)


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(WEB_DIR / "index.html")


@app.get("/api/instruction", include_in_schema=False)
def instruction() -> FileResponse:
    path = WEB_DIR / "instruction.html"
    if not path.exists():
        return FileResponse(WEB_DIR / "instruction_fallback.html")
    return FileResponse(path)


app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")
