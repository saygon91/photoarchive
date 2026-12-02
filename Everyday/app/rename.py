"""Пакетное переименование по шаблону: файлы копируются под новыми именами в output/<сессия>/renamed/.

Оригиналы не трогаются. Существующие файлы не перезаписываются: при любом совпадении имён
операция не начинается. После копирования каждая копия сверяется с оригиналом по SHA-256.
"""
from __future__ import annotations

import hashlib
import re
import shutil
from pathlib import Path

from .analysis import FORMAT_EXT
from .pipeline import InputError, natural_key
from .storage import Storage

PLACEHOLDER = re.compile(r"\{n(?::(\d{1,3}))?\}")
FORBIDDEN = '<>:"/\\|?*'
RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)),
            *(f"lpt{i}" for i in range(1, 10))}
KNOWN_EXT = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".gif", ".webp", ".jp2"}
EXAMPLE = "F708_OP1_D25_{n:03}"


def parse_template(template: str) -> tuple[str, int, str]:
    """Разбирает шаблон на (текст до номера, число цифр, текст после номера)."""
    text = (template or "").strip()
    if not text:
        raise InputError(f"Введите шаблон имени, например {EXAMPLE}.")
    if Path(text).suffix.lower() in KNOWN_EXT:
        text = text[: -len(Path(text).suffix)]  # расширение подставляется само, по формату файла
    marks = PLACEHOLDER.findall(text)
    if "{" in text or "}" in text:
        leftover = PLACEHOLDER.sub("", text)
        if "{" in leftover or "}" in leftover:
            raise InputError("Неверный шаблон: в фигурных скобках может стоять только номер — "
                             "{n}, {n:03} или {n:04}. Например: " + EXAMPLE)
    if len(marks) == 0:
        raise InputError("В шаблоне нет места для номера. Добавьте {n:03} туда, где должен стоять "
                         "номер. Например: " + EXAMPLE)
    if len(marks) > 1:
        raise InputError("В шаблоне номер указан несколько раз. Оставьте одно место для номера.")
    match = PLACEHOLDER.search(text)
    prefix, suffix = text[: match.start()], text[match.end():]
    width = int(match.group(1)) if match.group(1) else 1
    if width > 12:
        raise InputError("Слишком длинный номер: укажите не больше 12 цифр, например {n:04}.")
    bad = sorted({ch for ch in prefix + suffix if ch in FORBIDDEN or ord(ch) < 32})
    if bad:
        shown = " ".join("пробельный знак" if ord(ch) < 32 else ch for ch in bad)
        raise InputError(f"В имени файла нельзя использовать знаки: {shown}. Уберите их из шаблона.")
    if suffix.endswith((" ", ".")):
        raise InputError("Шаблон не должен заканчиваться точкой или пробелом.")
    if len(prefix) + len(suffix) + width > 180:
        raise InputError("Слишком длинное имя: сократите шаблон до 180 знаков.")
    return prefix, max(width, 1), suffix


def parse_start(raw) -> int:
    try:
        start = int(str(raw).strip())
    except (TypeError, ValueError):
        raise InputError("Начальный номер должен быть целым числом, например 1.")
    if start < 0 or start > 999_999_999:
        raise InputError("Начальный номер должен быть от 0 до 999 999 999.")
    return start


def extension_for(file: dict) -> str:
    """Расширение по фактическому формату файла; для неизвестного формата — исходное."""
    return FORMAT_EXT.get(file.get("pil_format") or "") or Path(file["name"]).suffix.lower()


def ordered_selection(files: list[dict], order: str = "name") -> list[dict]:
    chosen = [f for f in files if f["selection"] == "selected" and f["status"] == "ok"]
    if order == "date":
        chosen.sort(key=lambda f: (not f.get("shot_date"), f.get("shot_date") or "",
                                   natural_key(f["rel_path"])))
    else:
        chosen.sort(key=lambda f: natural_key(f["rel_path"]))
    return chosen


def build_plan(files: list[dict], template: str, start, target_dir: Path,
               order: str = "name") -> list[dict]:
    """Таблица «исходное имя → новое имя». При любой проблеме бросает InputError и ничего не делает."""
    prefix, width, suffix = parse_template(template)
    first = parse_start(start)
    chosen = ordered_selection(files, order)
    if not chosen:
        raise InputError("В подборке пока нет ни одного снимка. Вернитесь на шаг «Отбор» и "
                         "включите в подборку нужные фотографии.")
    plan = []
    for offset, f in enumerate(chosen):
        stem = f"{prefix}{first + offset:0{width}d}{suffix}"
        if stem.casefold() in RESERVED or not stem.strip(". "):
            raise InputError(f"Имя «{stem}» нельзя использовать в Windows. Измените шаблон.")
        plan.append({"file_id": f["id"], "old_name": f["name"], "rel_path": f["rel_path"],
                     "new_name": stem + extension_for(f), "src_path": f["src_path"],
                     "sha256": f["sha256"], "previous_name": f.get("new_name") or ""})
    seen: dict[str, str] = {}
    for item in plan:
        key = item["new_name"].casefold()
        if key in seen:
            raise InputError(f"Одинаковые новые имена: «{item['new_name']}» получилось бы у файлов "
                             f"«{seen[key]}» и «{item['old_name']}». Измените шаблон.")
        seen[key] = item["old_name"]
    existing = {p.name.casefold(): p.name for p in target_dir.iterdir()} if target_dir.is_dir() else {}
    clashes = [item["new_name"] for item in plan if item["new_name"].casefold() in existing]
    if clashes:
        shown = ", ".join(clashes[:5]) + (f" и ещё {len(clashes) - 5}" if len(clashes) > 5 else "")
        raise InputError(
            f"В папке результатов уже есть файлы с такими именами: {shown}. Существующие файлы "
            "не перезаписываются. Измените шаблон или начальный номер "
            f"(например, начните с {first + len(plan)}).")
    return plan


def copy_verified(source: Path, target: Path, expected_sha: str | None) -> str:
    """Копирует файл без перезаписи и сверяет SHA-256 копии с оригиналом. Возвращает хэш."""
    src_hash = hashlib.sha256()
    created = False  # удалять при сбое можно только копию, которую создал этот вызов
    try:
        with open(source, "rb") as src, open(target, "xb") as dst:  # "x": не открывать существующий
            created = True
            while True:
                block = src.read(1 << 20)
                if not block:
                    break
                src_hash.update(block)
                dst.write(block)
        copy_hash = hashlib.sha256()
        with open(target, "rb") as check:
            for block in iter(lambda: check.read(1 << 20), b""):
                copy_hash.update(block)
    except FileExistsError:
        raise
    except Exception:
        if created:
            target.unlink(missing_ok=True)  # убираем только свою недописанную копию
        raise
    if copy_hash.hexdigest() != src_hash.hexdigest():
        target.unlink(missing_ok=True)
        raise IOError("копия не совпала с оригиналом по контрольной сумме")
    if expected_sha and src_hash.hexdigest() != expected_sha:
        target.unlink(missing_ok=True)
        raise IOError("исходный файл изменился после анализа")
    try:
        shutil.copystat(source, target)
    except OSError:
        pass
    return copy_hash.hexdigest()


def execute(storage: Storage, plan: list[dict], target_dir: Path) -> dict:
    """Выполняет план. Ошибка в одном файле не останавливает остальные."""
    target_dir.mkdir(parents=True, exist_ok=True)
    done, errors = [], []
    for item in plan:
        target = target_dir / item["new_name"]
        try:
            digest = copy_verified(Path(item["src_path"]), target, item.get("sha256"))
        except FileExistsError:
            message = "файл с таким именем уже существует, копирование пропущено"
        except FileNotFoundError:
            message = "исходный файл не найден"
        except PermissionError:
            message = "нет прав на чтение исходного файла или запись в папку результатов"
        except OSError as exc:
            message = str(exc) or type(exc).__name__
        else:
            storage.update_file(item["file_id"], new_name=item["new_name"])
            storage.log_rename(item["file_id"], item["new_name"], str(target), digest, True)
            done.append({"old_name": item["old_name"], "new_name": item["new_name"], "sha256": digest})
            continue
        storage.log_rename(item["file_id"], item["new_name"], str(target), None, False, message)
        errors.append({"old_name": item["old_name"], "new_name": item["new_name"], "error": message})
    return {"copied": len(done), "errors": errors, "files": done, "folder": str(target_dir)}
