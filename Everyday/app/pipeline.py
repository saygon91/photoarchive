"""Обход папки и пакетная обработка файлов. Используется и интерфейсом, и CLI.

Исходная папка только читается. Ошибка в одном файле записывается в его строку
и не останавливает обработку остальных.
"""
from __future__ import annotations

import json
import os
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Callable

from .analysis import ImageProblem, analyse_image, classify, open_rgb, shrink
from .config import ANALYSIS_SIDE, OUTPUT_DIR, SIMILAR_EXTRA, THUMB_SIDE
from .duplicates import dhash, group_exact, group_similar, sha256_file, signature
from .storage import Storage

SKIP_NAMES = {"thumbs.db", "desktop.ini", "ehthumbs.db"}
SKIP_DIRS = {"__macosx", "$recycle.bin", "system volume information"}


class InputError(ValueError):
    """Ошибка ввода пользователя. Текст показывается в интерфейсе как есть."""


def natural_key(text: str) -> list:
    return [int(p) if p.isdigit() else p.casefold() for p in re.split(r"(\d+)", text)]


def check_folder(raw: str) -> Path:
    text = (raw or "").strip().strip('"').strip("'")
    if not text:
        raise InputError("Укажите папку с фотографиями: поле пути пустое.")
    folder = Path(text).expanduser()
    try:
        exists, is_dir = folder.exists(), folder.is_dir()
    except OSError:
        exists = is_dir = False
    if not exists:
        raise InputError(f"Папка не найдена: {text}. Проверьте путь — возможно, в нём опечатка.")
    if not is_dir:
        raise InputError("Это файл, а не папка. Укажите папку, в которой лежат фотографии.")
    return folder.resolve()


def scan_folder(folder: Path) -> list[Path]:
    """Все файлы папки и вложенных папок, кроме скрытых и служебных. Порядок — как в проводнике."""
    folder = Path(folder)
    own_output = OUTPUT_DIR.resolve()
    found: list[Path] = []
    for root, dirs, names in os.walk(folder, followlinks=False):
        root_path = Path(root)
        dirs[:] = [d for d in dirs if not d.startswith(".") and d.casefold() not in SKIP_DIRS
                   and (root_path / d).resolve() != own_output]
        for name in names:
            if name.startswith(".") or name.casefold() in SKIP_NAMES:
                continue
            path = root_path / name
            try:
                if path.is_file():
                    found.append(path)
            except OSError:
                continue
    found.sort(key=lambda p: natural_key(p.relative_to(folder).as_posix()))
    return found


def register_files(storage: Storage, folder: Path, paths: list[Path]) -> None:
    rows = []
    for path in paths:
        try:
            size = path.stat().st_size
        except OSError:
            size = None
        rows.append({"rel_path": path.relative_to(folder).as_posix(), "name": path.name,
                     "src_path": str(path), "size": size})
    storage.add_files(rows)


def process_file(storage: Storage, row: dict) -> None:
    """Обрабатывает один файл и записывает результат. Никогда не бросает исключение наружу."""
    path = Path(row["src_path"])
    fields: dict = {}
    try:
        try:
            fields["size"] = path.stat().st_size
            fields["sha256"] = sha256_file(path)
        except FileNotFoundError:
            raise ImageProblem("Файл не найден: возможно, его переместили после начала работы")
        except OSError:
            raise ImageProblem("Файл не удалось прочитать с диска")
        if fields["size"] == 0:
            raise ImageProblem("Файл пустой (0 байт)")
        rgb, info = open_rgb(path, max_side=ANALYSIS_SIDE)
        metrics, gray = analyse_image(rgb)
        thumbs = storage.dir / "thumbs"
        thumbs.mkdir(exist_ok=True)
        shrink(rgb, THUMB_SIDE).save(thumbs / f"{row['id']}.jpg", "JPEG", quality=84)
        fields.update(
            status="ok", error=None, format=info["format"], pil_format=info["pil_format"],
            width=info["width"], height=info["height"], mode=info["mode"], frames=info["frames"],
            author=info["author"], shot_date=info["shot_date"], camera=info["camera"],
            dhash=dhash(gray), sig=signature(gray), **metrics)
    except ImageProblem as problem:
        fields.update(status="error", error=str(problem))
    except MemoryError:
        fields.update(status="error", error="Не хватило памяти, чтобы обработать файл")
    except Exception as exc:  # одна неожиданная ошибка не должна останавливать пакет
        fields.update(status="error", error=f"Непредвиденная ошибка при обработке ({type(exc).__name__})")
    storage.update_file(row["id"], **fields)


def recompute(storage: Storage) -> None:
    """Пересчитывает категории и группы дубликатов по сохранённым метрикам (файлы заново не читаются)."""
    settings = storage.settings()
    files = storage.files()
    categories, reasons = {}, {}
    for f in files:
        if f["status"] != "ok":
            continue
        category, why = classify(f, settings["thresholds"])
        categories[f["id"]] = category
        reasons[f["id"]] = json.dumps(why, ensure_ascii=False)
    storage.update_many("category", categories)
    storage.update_many("reasons", reasons)
    exact = {f["id"]: None for f in files}
    for number, group in enumerate(group_exact(files), start=1):
        for fid in group:
            exact[fid] = number
    similar = {f["id"]: None for f in files}
    for number, group in enumerate(group_similar(files, settings["similar_distance"], SIMILAR_EXTRA), start=1):
        for fid in group:
            similar[fid] = number
    storage.update_many("exact_group", exact)
    storage.update_many("similar_group", similar)


def run_processing(storage: Storage, on_progress: Callable[[int, int], None] | None = None) -> None:
    pending = [f for f in storage.files() if f["status"] == "pending"]
    total = len(pending)
    done = 0
    if on_progress:
        on_progress(0, total)
    workers = max(1, min(4, os.cpu_count() or 1))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(process_file, storage, row) for row in pending]
        for _ in as_completed(futures):
            done += 1
            if on_progress:
                on_progress(done, total)
    recompute(storage)
