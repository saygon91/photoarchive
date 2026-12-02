"""Итоговый реестр (XLSX и CSV) и сводная статистика.

В реестр попадают все файлы: отобранные, исключённые, без решения и с ошибками обработки —
по нему видно соответствие исходных и обработанных файлов.
"""
from __future__ import annotations

import csv
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .analysis import category_title
from .config import THRESHOLDS
from .storage import Storage

COLUMNS = ["№ п/п", "Исходное имя", "Новое имя", "Авторы", "Дата съёмки", "Формат",
           "Размер файла, байт", "Разрешение", "Результат проверки", "Выявленные недостатки",
           "Наличие дубликатов", "Результат отбора", "SHA-256", "Камера", "Путь в исходной папке",
           "Событие (сведения о партии)"]
WIDTHS = [7, 34, 28, 22, 20, 9, 14, 13, 38, 52, 38, 22, 68, 22, 44, 40]
SELECTION_TITLES = {"selected": "Включён в подборку", "excluded": "Исключён",
                    "none": "Решение не принято"}


def format_date(value: str | None) -> str:
    """2019-05-17 10:30:00 → 17.05.2019 10:30:00"""
    text = (value or "").strip()
    if len(text) >= 10 and text[4] == "-" and text[7] == "-":
        return f"{text[8:10]}.{text[5:7]}.{text[:4]}{text[10:]}"
    return text


def duplicates_text(f: dict) -> str:
    parts = []
    if f.get("exact_group"):
        parts.append(f"Точный дубликат, группа Т-{f['exact_group']}")
    if f.get("similar_group"):
        parts.append(f"Визуально похожие, группа П-{f['similar_group']}")
    return "; ".join(parts) if parts else "Нет"


def build_rows(files: list[dict], batch: dict | None = None) -> list[list]:
    """batch — сведения о партии, введённые пользователем: авторы и дата подставляются только туда,
    где в самом файле (EXIF, IPTC) их нет; событие пишется во все строки."""
    batch = batch or {}
    rows = []
    for number, f in enumerate(files, start=1):
        ok = f["status"] == "ok"
        rows.append([
            number, f["name"], f.get("new_name") or "", f.get("author") or batch.get("authors") or "",
            format_date(f.get("shot_date")) or batch.get("shot_date") or "",
            (f.get("format") or "") if ok else "",
            f.get("size") if f.get("size") is not None else "",
            f"{f['width']}×{f['height']}" if ok and f.get("width") else "",
            category_title(f.get("category")) if ok else "Ошибка обработки",
            "; ".join(r["text"] for r in f.get("reasons") or []) if ok else (f.get("error") or ""),
            duplicates_text(f),
            SELECTION_TITLES.get(f.get("selection") or "none", "") if ok else "Не обработан",
            f.get("sha256") or "", f.get("camera") or "", f["rel_path"], batch.get("event") or "",
        ])
    return rows


def statistics(files: list[dict]) -> dict:
    ok = [f for f in files if f["status"] == "ok"]
    exact_groups = {f["exact_group"] for f in files if f.get("exact_group")}
    similar_groups = {f["similar_group"] for f in files if f.get("similar_group")}
    exact_files = sum(1 for f in files if f.get("exact_group"))
    return {
        "total": len(files),
        "processed": len(ok),
        "errors": sum(1 for f in files if f["status"] == "error"),
        "pending": sum(1 for f in files if f["status"] == "pending"),
        "clean": sum(1 for f in ok if f.get("category") == 1),
        "review": sum(1 for f in ok if f.get("category") == 2),
        "defects": sum(1 for f in ok if f.get("category") == 3),
        "exact_groups": len(exact_groups),
        "exact_files": exact_files,
        "exact_extra": exact_files - len(exact_groups),
        "similar_groups": len(similar_groups),
        "similar_files": sum(1 for f in files if f.get("similar_group")),
        "selected": sum(1 for f in ok if f.get("selection") == "selected"),
        "excluded": sum(1 for f in ok if f.get("selection") == "excluded"),
        "undecided": sum(1 for f in ok if (f.get("selection") or "none") == "none"),
        "renamed": sum(1 for f in files if f.get("new_name")),
    }


STAT_LINES = [
    ("total", "Всего загружено файлов"),
    ("processed", "Успешно обработано"),
    ("clean", "Без технических замечаний"),
    ("review", "Требует дополнительной проверки"),
    ("defects", "С признаками технических недостатков"),
    ("exact_files", "Файлов в группах точных дубликатов"),
    ("exact_groups", "Групп точных дубликатов"),
    ("exact_extra", "Лишних точных копий"),
    ("similar_files", "Файлов в группах визуально похожих"),
    ("similar_groups", "Групп визуально похожих"),
    ("selected", "Отобрано в подборку"),
    ("excluded", "Исключено"),
    ("undecided", "Решение не принято"),
    ("renamed", "Скопировано с новыми именами"),
    ("errors", "Файлов с ошибками обработки"),
]


def _free_path(folder: Path, stem: str, suffix: str) -> Path:
    for n in range(1, 1000):
        candidate = folder / (f"{stem}{suffix}" if n == 1 else f"{stem}_{n}{suffix}")
        if not candidate.exists():
            return candidate
    raise RuntimeError("Не удалось подобрать свободное имя файла реестра")


def _put(sheet, row: int, column: int, value):
    cell = sheet.cell(row=row, column=column, value=value)
    if isinstance(value, str):
        cell.data_type = "s"  # имя файла, начинающееся с «=», не должно стать формулой
    return cell


def write_registry(storage: Storage) -> dict:
    """Пишет реестр в папку сессии под новым именем (старые реестры не перезаписываются)."""
    files = storage.files()
    batch = storage.get_meta("batch") or {}
    rows = build_rows(files, batch)
    stats = statistics(files)
    stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    xlsx_path = _free_path(storage.dir, f"reestr_{stamp}", ".xlsx")
    csv_path = xlsx_path.with_suffix(".csv")
    if csv_path.exists():
        csv_path = _free_path(storage.dir, f"reestr_{stamp}", ".csv")

    with open(csv_path, "x", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh, delimiter=";", quoting=csv.QUOTE_MINIMAL)
        writer.writerow(COLUMNS)
        writer.writerows(rows)

    book = Workbook()
    sheet = book.active
    sheet.title = "Реестр"
    head_fill = PatternFill("solid", start_color="FF1F3A5F")
    for col, title in enumerate(COLUMNS, start=1):
        cell = _put(sheet, 1, col, title)
        cell.font = Font(bold=True, color="FFFFFFFF")
        cell.fill = head_fill
        cell.alignment = Alignment(vertical="center", wrap_text=True)
        sheet.column_dimensions[get_column_letter(col)].width = WIDTHS[col - 1]
    for r, row in enumerate(rows, start=2):
        for col, value in enumerate(row, start=1):
            cell = _put(sheet, r, col, value)
            cell.alignment = Alignment(vertical="top", wrap_text=col in (9, 10, 11))
    sheet.freeze_panes = "C2"
    sheet.row_dimensions[1].height = 32
    sheet.auto_filter.ref = f"A1:{get_column_letter(len(COLUMNS))}{max(len(rows) + 1, 2)}"

    stat = book.create_sheet("Статистика")
    stat.column_dimensions["A"].width = 46
    stat.column_dimensions["B"].width = 14
    _put(stat, 1, 1, "Показатель").font = Font(bold=True)
    _put(stat, 1, 2, "Значение").font = Font(bold=True)
    for r, (key, title) in enumerate(STAT_LINES, start=2):
        _put(stat, r, 1, title)
        _put(stat, r, 2, stats[key])

    info = book.create_sheet("Сведения")
    info.column_dimensions["A"].width = 46
    info.column_dimensions["B"].width = 70
    settings = storage.settings()
    lines = [
        ("Реестр сформирован", datetime.now().strftime("%d.%m.%Y %H:%M:%S")),
        ("Исходная папка", storage.get_meta("source", "")),
        ("Папка результатов", str(storage.dir)),
        ("Важно", "Результаты проверки носят рекомендательный характер и не определяют "
                  "историческую, культурную или архивную ценность фотодокумента."),
        ("Порог похожести снимков (dHash)", settings["similar_distance"]),
        ("Авторы по умолчанию (введено пользователем)", batch.get("authors") or "не заданы"),
        ("Дата съёмки по умолчанию (введено пользователем)", batch.get("shot_date") or "не задана"),
        ("Событие (введено пользователем)", batch.get("event") or "не задано"),
        ("Откуда авторы и дата", "Из метаданных файла (EXIF, IPTC). Значения по умолчанию подставлены "
                                 "только в строки, где в файле этих данных нет."),
    ]
    for key, spec in THRESHOLDS.items():
        limits = settings["thresholds"][key]
        lines.append((spec["title"], f"предупреждение: {limits['warn']}; дефект: {limits['bad']}"))
    for r, (title, value) in enumerate(lines, start=1):
        _put(info, r, 1, title).font = Font(bold=True)
        _put(info, r, 2, value).alignment = Alignment(wrap_text=True, vertical="top")

    book.save(xlsx_path)
    return {"xlsx": xlsx_path, "csv": csv_path, "rows": len(rows), "stats": stats}
