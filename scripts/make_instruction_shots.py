"""Генерация образцов интерфейса для инструкции (web/shot_*.png).

Рисуются стилизованные скриншоты вкладок сервиса в фирменной тёмной теме.
Запуск: python scripts/make_instruction_shots.py
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

WEB = Path(__file__).resolve().parent.parent / "web"
OUT = WEB / "static"
OUT.mkdir(exist_ok=True)
FONTS = Path(r"D:\KimiData\daimon-share\daimon\runtime\python\.venv\Lib\site-packages\matplotlib\mpl-data\fonts\ttf")

BG = "#0d111a"
PANEL = "#131826"
CARD = "#1a2133"
CARD_LIGHT = "#232c44"
BORDER = "#2a3350"
ACCENT = "#5e8dff"
TEXT = "#e8ecf4"
MUTED = "#9aa4b8"
OK = "#3ecf8e"
WARN = "#e0b34d"
DIM = "#39415c"   # неактивное


def font(name: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONTS / name), size)


F_TITLE = font("DejaVuSans-Bold.ttf", 20)
F_TAB = font("DejaVuSans.ttf", 14)
F_H = font("DejaVuSans-Bold.ttf", 15)
F = font("DejaVuSans.ttf", 13)
F_SMALL = font("DejaVuSans.ttf", 11)
F_MONO = font("DejaVuSansMono.ttf", 12)
F_MONO_SM = font("DejaVuSansMono.ttf", 11)
F_OK = font("DejaVuSans.ttf", 12)

TABS = ["Параметры поиска", "Кодовая база", "База данных", "Журнал", "Проекты", "Инструкция"]


def base(active: str, w: int = 1152, h: int = 700) -> tuple[Image.Image, ImageDraw.ImageDraw, int]:
    img = Image.new("RGB", (w, h), BG)
    d = ImageDraw.Draw(img)
    # верхняя панель
    d.rectangle([0, 0, w, 52], fill="#0f1420")
    d.text((24, 16), "◈ Обезличивание проектов", font=F_TITLE, fill=TEXT)
    # вкладки
    x = 24
    y = 62
    for t in TABS:
        tw = d.textlength(t, font=F_TAB)
        pad = 14
        if t == active:
            d.rounded_rectangle([x, y, x + tw + pad * 2, y + 34], 10, fill=CARD_LIGHT,
                                outline=BORDER)
            d.rectangle([x, y, x + tw + pad * 2, y + 3], fill=ACCENT)
            d.text((x + pad, y + 8), t, font=F_TAB, fill=TEXT)
        else:
            d.rounded_rectangle([x, y, x + tw + pad * 2, y + 34], 10, fill="#0f1420",
                                outline=BORDER)
            d.text((x + pad, y + 8), t, font=F_TAB, fill=MUTED)
        x += tw + pad * 2 + 8
    d.line([0, 108, w, 108], fill=BORDER, width=1)
    return img, d, 122


def card(d: ImageDraw.ImageDraw, x: int, y: int, w: int, h: int, title: str | None = None) -> None:
    d.rounded_rectangle([x, y, x + w, y + h], 12, fill=CARD, outline=BORDER)
    if title:
        d.text((x + 16, y + 12), title, font=F_H, fill=TEXT)


def field(d: ImageDraw.ImageDraw, x: int, y: int, w: int, label: str, value: str,
          mono: bool = True, dim: bool = False) -> int:
    d.text((x, y), label, font=F_SMALL, fill=MUTED)
    d.rounded_rectangle([x, y + 18, x + w, y + 46], 8,
                        fill="#0f1420" if not dim else DIM, outline=BORDER)
    fnt = F_MONO_SM if mono else F_SMALL
    d.text((x + 10, y + 26), value, font=fnt, fill=MUTED if dim else TEXT)
    return y + 46


def button(d: ImageDraw.ImageDraw, x: int, y: int, text: str, primary: bool = False,
           w: int | None = None) -> int:
    tw = d.textlength(text, font=F)
    bw = w or int(tw) + 28
    if primary:
        d.rounded_rectangle([x, y, x + bw, y + 34], 8, fill=ACCENT)
        d.text((x + 14, y + 8), text, font=F, fill="#ffffff")
    else:
        d.rounded_rectangle([x, y, x + bw, y + 34], 8, fill=CARD_LIGHT, outline=BORDER)
        d.text((x + 14, y + 8), text, font=F, fill=TEXT)
    return bw


def checkbox(d: ImageDraw.ImageDraw, x: int, y: int, label: str, checked: bool) -> None:
    d.rounded_rectangle([x, y, x + 18, y + 18], 4, fill=ACCENT if checked else "#0f1420",
                        outline=BORDER)
    if checked:
        d.line([x + 4, y + 9, x + 8, y + 14], fill="#fff", width=2)
        d.line([x + 8, y + 14, x + 15, y + 4], fill="#fff", width=2)
    d.text((x + 26, y + 1), label, font=F, fill=TEXT)


def radio(d: ImageDraw.ImageDraw, x: int, y: int, label: str, desc: str,
          state: str) -> None:
    # state: "on" | "off" | "dim"
    c = ACCENT if state == "on" else (DIM if state == "dim" else "#0f1420")
    d.ellipse([x, y, x + 18, y + 18], fill=c if state != "off" else "#0f1420",
              outline=BORDER)
    if state == "on":
        d.ellipse([x + 5, y + 5, x + 13, y + 13], fill="#fff")
    tcol = TEXT if state != "dim" else "#6b7590"
    mcol = MUTED if state != "dim" else "#555e78"
    d.text((x + 28, y - 2), label, font=F, fill=tcol)
    d.text((x + 28, y + 17), desc, font=F_SMALL, fill=mcol)


def badge(d: ImageDraw.ImageDraw, x: int, y: int, text: str, color: str = ACCENT) -> int:
    tw = d.textlength(text, font=F_SMALL)
    d.rounded_rectangle([x, y, x + tw + 14, y + 20], 6, fill="#0f1420", outline=color)
    d.text((x + 7, y + 4), text, font=F_SMALL, fill=color)
    return int(tw) + 14


def shot_search() -> None:
    img, d, top = base("Параметры поиска", h=884)
    # левая колонка
    card(d, 24, top, 540, 250, "Режим поиска")
    radio(d, 44, top + 48, "Только ключевые слова", "без ИИ, семантический разбор", "on")
    radio(d, 44, top + 96, "Только по смыслу", "разбор данных только ИИ-моделью", "dim")
    radio(d, 44, top + 144, "Полноценный", "сначала по ключевым словам, потом по смыслу", "dim")
    d.text((44, top + 204), "Режимы с ИИ разблокируются после проверки подключения",
           font=F_SMALL, fill=MUTED)

    card(d, 24, top + 266, 540, 300, "Ключевые слова и смысловое описание")
    d.text((44, top + 298), "Ключевые слова (через запятую или с новой строки):",
           font=F_SMALL, fill=MUTED)
    d.rounded_rectangle([44, top + 318, 544, top + 386], 8, fill="#0f1420", outline=BORDER)
    for i, ln in enumerate(["реактор, персонал, дозиметрия, ВВЭР-1000,", "тепловыделение, СУЗ, ТВС, реакторный зал"]):
        d.text((54, top + 326 + i * 20), ln, font=F_MONO_SM, fill=TEXT)
    d.text((44, top + 400), "Смысловое описание предметной области:", font=F_SMALL, fill=MUTED)
    d.rounded_rectangle([44, top + 420, 544, top + 500], 8, fill="#0f1420", outline=BORDER)
    for i, ln in enumerate(["Эксплуатация АЭС: реакторные блоки ВВЭР-1000, учёт",
                            "персонала и дозиметрический контроль. Нужно скрыть",
                            "привязку к станции и подрядчику."]):
        d.text((54, top + 428 + i * 20), ln, font=F_SMALL, fill=TEXT)
    button(d, 44, top + 514, "Расширить список через ИИ", primary=True)
    d.text((320, top + 522), "добавлено терминов: 7", font=F_OK, fill=OK)

    card(d, 24, top + 582, 540, 160, "Комментарии и докстринги")
    checkbox(d, 44, top + 620, "Проверять комментарии", True)
    checkbox(d, 44, top + 648, "Проверять докстринги", True)
    checkbox(d, 300, top + 620, "Удалять такие комментарии", False)
    checkbox(d, 300, top + 648, "Удалять такие докстринги", False)

    # правая колонка
    card(d, 588, top, 540, 300, "Подключение ИИ (AI Manager)")
    y = top + 44
    y = field(d, 608, y, 500, "URL OpenAI-совместимого API", "https://iox-ai-manager.duckdns.org:8443/") + 10
    y = field(d, 608, y, 500, "Пароль (API-ключ)", "••••••••••••") + 10
    y = field(d, 608, y, 500, "Модель (необязательно — подставится активная)", "qwen36-35b-a3b") + 12
    button(d, 608, y, "Проверить")
    d.text((608, y + 44), "OK — отвечает модель «qwen36-35b-a3b» за 5,8 с.", font=F_OK, fill=OK)
    d.text((608, y + 64), "Ответ: «Hello! How can I help you today?»", font=F_SMALL, fill=MUTED)

    card(d, 588, top + 316, 540, 210, "Подключение к обезличиваемой БД (PostgreSQL)")
    y = top + 360
    y = field(d, 608, y, 240, "Хост", "localhost") + 10
    x2 = 868
    field(d, x2, top + 360, 240, "Порт", "5432")
    y = field(d, 608, y, 500, "База данных", "npp_demo") + 10
    y = field(d, 608, y, 240, "Пользователь", "postgres") + 12
    field(d, x2, y - 56, 240, "Пароль", "••••••••")
    button(d, 608, y + 6, "Проверить")
    d.text((608, y + 50), "Подключение успешно — вкладка «База данных» активна", font=F_OK, fill=OK)

    card(d, 588, top + 542, 540, 200, "Что дальше")
    for i, ln in enumerate(["1. Нажмите «Сохранить» — параметры привяжутся к проекту.",
                            "2. Перейдите на вкладку «Кодовая база» и запустите сканирование.",
                            "3. Затем — «База данных»: план переименования объектов.",
                            "Режимы и поля, которые нельзя использовать в текущем",
                            "состоянии, визуально приглушены."]):
        d.text((608, top + 580 + i * 24), ln, font=F_SMALL if i > 2 else F,
               fill=MUTED if i > 2 else TEXT)
    img.save(OUT / "shot_search.png")


def shot_code() -> None:
    img, d, top = base("Кодовая база", h=720)
    card(d, 24, top, 1104, 86)
    d.text((44, top + 14), "Итерация (имя для журнала):", font=F_SMALL, fill=MUTED)
    d.rounded_rectangle([44, top + 34, 424, top + 64], 8, fill="#0f1420", outline=BORDER)
    d.text((54, top + 41), "Первая выгрузка, ВВЭР", font=F_MONO_SM, fill=TEXT)
    button(d, 450, top + 32, "Сканировать", primary=True)
    button(d, 590, top + 32, "Применить замены")
    button(d, 760, top + 32, "Восстановить оригиналы")
    d.text((44, top + 92), "Просканировано файлов: 12 · с совпадениями: 9 · замен: 41",
           font=F, fill=MUTED)

    rows = [
        ("demo_backend/app/main.py", "14 замен", [
            ("идентификатор", "get_reactor_units", "fnc_2"),
            ("эндпоинт", '"/api/v1/reactor-units"', '"/api/v1/ent_2"'),
            ("SQL-строка", "FROM reactor_core.reactor_units", "FROM sch_1.tbl_1"),
            ("идентификатор", "get_personnel_dosimetry", "fnc_5"),
        ]),
        ("demo_frontend/src/api.js", "7 замен", [
            ("идентификатор", "getReactorTelemetry", "val_3"),
            ("идентификатор", "fetchPersonnelDosimetry", "val_6"),
            ("строка", "Failed to fetch reactor telemetry", "см. маску строки"),
        ]),
        ("demo_dcs/ReactorOpsService.cs", "11 замен", [
            ("идентификатор", "TriggerEmergencyProtectionAsync", "fnc_8"),
            ("комментарий", "// АЗ — аварийная защита…", "(удалён)"),
        ]),
    ]
    y = top + 126
    for fname, cnt, frs in rows:
        card(d, 24, y, 1104, 52 + len(frs) * 28)
        d.text((44, y + 14), fname, font=F, fill=TEXT)
        badge(d, 44 + d.textlength(fname, font=F) + 20, y + 12, cnt, ACCENT)
        d.text((1050, y + 14), "▾", font=F_H, fill=MUTED)
        fy = y + 48
        for kind, old, new in frs:
            badge(d, 56, fy + 2, kind, WARN if kind in ("комментарий",) else "#7ea2ff")
            d.text((210, fy + 4), old, font=F_MONO_SM, fill="#e8a0a0")
            d.text((210 + d.textlength(old, font=F_MONO_SM) + 16, fy + 4), "→",
                   font=F_MONO_SM, fill=MUTED)
            d.text((210 + d.textlength(old, font=F_MONO_SM) + 40, fy + 4), new,
                   font=F_MONO_SM, fill=OK)
            fy += 28
        y = fy + 26
    img.save(OUT / "shot_code.png")


def shot_db() -> None:
    img, d, top = base("База данных", h=720)
    card(d, 24, top, 1104, 86)
    d.text((44, top + 14), "Итерация:", font=F_SMALL, fill=MUTED)
    d.rounded_rectangle([44, top + 34, 364, top + 64], 8, fill="#0f1420", outline=BORDER)
    d.text((54, top + 41), "Переименование схем АЭС", font=F_MONO_SM, fill=TEXT)
    button(d, 390, top + 32, "Сканировать", primary=True)
    button(d, 530, top + 32, "Применить замены")
    button(d, 700, top + 32, "Восстановить оригиналы")

    stats = [("схемы", "3"), ("таблицы", "8"), ("поля", "46"), ("представления", "4"),
             ("индексы", "12"), ("триггеры", "3")]
    x = 24
    for label, val in stats:
        card(d, x, top + 102, 172, 64)
        d.text((x + 16, top + 116), val, font=F_H, fill=ACCENT)
        d.text((x + 16, top + 140), label, font=F_SMALL, fill=MUTED)
        x += 186

    card(d, 24, top + 186, 1104, 380, "План переименования объектов (фрагмент)")
    hdr = ["Тип", "Было", "Станет"]
    hx = [56, 220, 640]
    for i, htxt in enumerate(hdr):
        d.text((hx[i], top + 226), htxt, font=F_H, fill=MUTED)
    d.line([44, top + 252, 1108, top + 252], fill=BORDER)
    rows = [
        ("схема", "reactor_core", "sch_1"),
        ("схема", "radiation_control", "sch_2"),
        ("схема", "npp_personnel", "sch_3"),
        ("таблица", "reactor_core.reactor_units", "sch_1.tbl_1"),
        ("поле", "reactor_units.thermal_power_mwt", "tbl_1.fld_2_val"),
        ("индекс", "idx_reactor_name", "idx_3"),
        ("ограничение", "fk_dosimetry_personnel", "cst_6"),
        ("представление", "reactor_core.v_reactor_summary", "sch_1.vw_1"),
        ("триггер", "trg_dosimetry_audit", "trg_2_ts"),
        ("функция", "npp_personnel.f_personnel_dose", "sch_3.fnc_1_val"),
    ]
    y = top + 264
    for kind, old, new in rows:
        d.text((hx[0], y), kind, font=F_SMALL, fill=MUTED)
        d.text((hx[1], y), old, font=F_MONO_SM, fill="#e8a0a0")
        d.text((hx[2], y), new, font=F_MONO_SM, fill=OK)
        y += 28
    d.text((44, y + 10), "Данные в полях не изменяются — только имена объектов и ссылки в определениях.",
           font=F_SMALL, fill=MUTED)
    img.save(OUT / "shot_db.png")


def shot_journal() -> None:
    img, d, top = base("Журнал", h=720)
    # итерация 1 (раскрыта)
    card(d, 24, top, 1104, 300)
    d.text((44, top + 14), "Первая выгрузка, ВВЭР", font=F_H, fill=TEXT)
    d.text((44 + d.textlength("Первая выгрузка, ВВЭР", font=F_H) + 16, top + 16),
           "19.11.2026, 14:32 · код: 24 записи · БД: 37 записей", font=F_SMALL, fill=MUTED)
    button(d, 940, top + 10, "Удалить итерацию")
    d.text((1078, top + 16), "▴", font=F_H, fill=MUTED)
    hdr = ["Объект", "Было", "Стало", "Статус", ""]
    hx = [56, 300, 560, 830, 980]
    for i, htxt in enumerate(hdr[:-1]):
        d.text((hx[i], top + 52), htxt, font=F_SMALL, fill=MUTED)
    d.line([44, top + 74, 1108, top + 74], fill=BORDER)
    rows = [
        ("app/main.py", "get_reactor_units", "fnc_2", "применено"),
        ("app/main.py", "FROM reactor_core.reactor_units", "FROM sch_1.tbl_1", "применено"),
        ("api.js", "getReactorTelemetry", "val_3", "отменено"),
        ("tbl reactor_units", "thermal_power_mwt", "fld_2_val", "применено"),
    ]
    y = top + 86
    for obj, old, new, status in rows:
        d.text((hx[0], y), obj, font=F_MONO_SM, fill=MUTED)
        d.text((hx[1], y), old, font=F_MONO_SM, fill="#e8a0a0")
        d.text((hx[2], y), new, font=F_MONO_SM, fill=OK)
        badge(d, hx[3], y - 2, status, OK if status == "применено" else WARN)
        d.text((hx[4], y), "↩", font=F_H, fill=ACCENT)
        d.text((hx[4] + 34, y), "↪", font=F_H, fill=ACCENT)
        y += 30
    d.text((44, y + 8), "↩ — вернуть оригинал этой строки   ↪ — повторить замену после восстановления",
           font=F_SMALL, fill=MUTED)
    # итерация 2 (свёрнута)
    card(d, 24, top + 316, 1104, 52)
    d.text((44, top + 330), "Вторая итерация — БД", font=F_H, fill=TEXT)
    d.text((290, top + 332), "19.11.2026, 15:05 · 12 записей · все применены", font=F_SMALL, fill=MUTED)
    d.text((1078, top + 330), "▾", font=F_H, fill=MUTED)
    # итерация 3 (удалённая помечена)
    card(d, 24, top + 384, 1104, 52)
    d.text((44, top + 398), "Черновик (без применения)", font=F_H, fill=MUTED)
    d.text((290, top + 400), "19.11.2026, 13:10 · 0 записей — можно удалить", font=F_SMALL, fill=MUTED)
    button(d, 940, top + 394, "Удалить")
    img.save(OUT / "shot_journal.png")


def shot_projects() -> None:
    img, d, top = base("Проекты", h=640)
    card(d, 24, top, 540, 200, "Новый проект")
    y = top + 44
    y = field(d, 44, y, 480, "Название", "АЭС Демо", mono=False) + 10
    y = field(d, 44, y, 480, "Корневая папка с репозиториями", "D:/demo-target", mono=False) + 12
    button(d, 44, y, "Создать проект", primary=True)
    d.text((44, y + 44), "Для проекта автоматически создаётся своя база", font=F_SMALL, fill=MUTED)
    d.text((44, y + 62), "журнала в PostgreSQL.", font=F_SMALL, fill=MUTED)

    card(d, 24, top + 216, 540, 210, "Проекты")
    for i, (name, meta) in enumerate([
        ("АЭС Демо", "5 репозиториев · обезличен 19.11.2026"),
        ("Турбинный цех — пилот", "2 репозитория · сканирование без применения"),
    ]):
        ry = top + 258 + i * 78
        d.rounded_rectangle([44, ry, 544, ry + 64], 8, fill="#0f1420", outline=BORDER)
        d.text((60, ry + 10), name, font=F, fill=TEXT)
        d.text((60, ry + 34), meta, font=F_SMALL, fill=MUTED)
        button(d, 420, ry + 14, "Открыть")

    card(d, 588, top, 540, 250, "PostgreSQL для журналов (служебный)")
    y = top + 44
    y = field(d, 608, y, 240, "Хост", "localhost") + 10
    field(d, 868, top + 44, 240, "Порт", "5432")
    y = field(d, 608, y, 500, "Пользователь", "postgres") + 10
    y = field(d, 608, y, 500, "Пароль", "••••••••") + 12
    button(d, 608, y, "Сохранить")
    d.text((608, y + 44), "Журналы всех проектов хранятся строго в PostgreSQL.",
           font=F_SMALL, fill=MUTED)

    card(d, 588, top + 266, 540, 160, "Подсказка")
    for i, ln in enumerate(["Тестовые репозитории с тематикой «Атомная",
                            "энергетика» можно развернуть командой:",
                            "python scripts/make_test_repos.py --target",
                            "D:/demo-target"]):
        d.text((608, top + 306 + i * 24), ln,
               font=F_MONO_SM if i >= 2 else F_SMALL, fill=TEXT if i >= 2 else MUTED)
    img.save(OUT / "shot_projects.png")


if __name__ == "__main__":
    shot_search()
    shot_code()
    shot_db()
    shot_journal()
    shot_projects()
    for p in sorted(OUT.glob("shot_*.png")):
        print(p.name, p.stat().st_size)
