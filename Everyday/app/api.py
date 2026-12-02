"""Веб-сервер ФотоАрхива (FastAPI): раздаёт страницу из web/ и отвечает на запросы интерфейса.

Сервер запускается на 127.0.0.1 и сам никуда в сеть не обращается.
"""
from __future__ import annotations

import importlib.util
import json
import math
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path, PurePosixPath

from fastapi import Body, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import rename as renaming
from .analysis import ImageProblem, category_title, open_rgb, shrink
from .config import (CATEGORY_TITLES, OUTPUT_DIR, PREVIEW_SIDE, PROJECT_DIR, THRESHOLDS, WEB_DIR,
                     default_settings)
from .duplicates import best_copy
from .pipeline import (InputError, check_folder, recompute, register_files, run_processing,
                       scan_folder)
from .registry import STAT_LINES, statistics, write_registry
from .storage import Storage, new_session_dir

app = FastAPI(title="ФотоАрхив", docs_url=None, redoc_url=None, openapi_url=None)


class Hub:
    """Текущая сессия и ход фоновой обработки."""

    def __init__(self) -> None:
        self.storage: Storage | None = None
        self.progress = {"stage": "idle", "done": 0, "total": 0, "message": ""}
        self.lock = threading.RLock()
        self.preview_lock = threading.Lock()

    def need(self) -> Storage:
        if self.storage is None:
            raise HTTPException(409, "Сначала выберите папку с фотографиями на шаге «Загрузка».")
        return self.storage

    def need_ready(self) -> Storage:
        storage = self.need()
        if self.progress["stage"] in ("processing", "upload"):
            raise HTTPException(409, "Обработка ещё идёт. Дождитесь её окончания.")
        return storage

    def switch(self, storage: Storage) -> None:
        with self.lock:
            if self.progress["stage"] == "processing":
                raise HTTPException(409, "Обработка ещё идёт. Дождитесь её окончания.")
            # Прежнюю базу не закрываем сразу: её ещё могут читать уже начатые запросы превью.
            self.storage = storage

    def start_processing(self) -> None:
        storage = self.need()
        total = storage.count("status = 'pending'")
        self.progress = {"stage": "processing", "done": 0, "total": total, "message": ""}

        def report(done: int, total: int) -> None:
            self.progress = {"stage": "processing", "done": done, "total": total, "message": ""}

        def work() -> None:
            started = time.monotonic()
            try:
                run_processing(storage, report)
                if total:
                    storage.set_meta("elapsed", round(time.monotonic() - started, 1))
                self.progress = {"stage": "done", "done": total, "total": total, "message": ""}
            except Exception as exc:  # показать причину в интерфейсе, а не зависнуть
                self.progress = {"stage": "error", "done": 0, "total": total,
                                 "message": f"Обработка остановилась: {type(exc).__name__}: {exc}"}

        threading.Thread(target=work, name="fotoarchive-processing", daemon=True).start()


hub = Hub()


@app.exception_handler(InputError)
async def input_error(_: Request, exc: InputError) -> JSONResponse:
    return JSONResponse({"detail": str(exc)}, status_code=400)


@app.middleware("http")
async def no_cache(request: Request, call_next):
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static"):
        response.headers["Cache-Control"] = "no-cache"
    return response


# ---------- состояние и сессии ----------

def session_info(storage: Storage | None) -> dict | None:
    if storage is None:
        return None
    return {"id": storage.name, "folder": str(storage.dir), "source": storage.get_meta("source", ""),
            "mode": storage.get_meta("mode", "folder"), "elapsed": storage.get_meta("elapsed")}


def snapshot(storage: Storage) -> dict:
    files = storage.files()
    for f in files:
        f.pop("src_path", None)
        f.pop("sig", None)
        f["category_title"] = category_title(f["category"]) if f["status"] == "ok" else "Ошибка обработки"
    return {"session": session_info(storage), "files": files, "stats": statistics(files),
            "batch": storage.get_meta("batch") or {},
            "groups": build_groups(files),
            "settings": storage.settings(), "last_decision": storage.last_decision(),
            "progress": hub.progress}


@app.get("/api/state")
def state() -> dict:
    return {
        "session": session_info(hub.storage), "progress": hub.progress,
        "defaults": default_settings(),
        "thresholds": {k: {kk: v[kk] for kk in ("title", "unit", "direction")}
                       for k, v in THRESHOLDS.items()},
        "categories": CATEGORY_TITLES, "stat_lines": STAT_LINES,
        "output": str(OUTPUT_DIR), "example": renaming.EXAMPLE,
    }


@app.get("/api/progress")
def progress() -> dict:
    return hub.progress


@app.get("/api/files")
def files() -> dict:
    return snapshot(hub.need())


@app.get("/api/sessions")
def sessions() -> dict:
    found = []
    if OUTPUT_DIR.is_dir():
        for folder in sorted(OUTPUT_DIR.iterdir(), reverse=True):
            db = folder / "session.db"
            if not db.is_file():
                continue
            try:
                conn = sqlite3.connect(db, timeout=2)  # только чтение двух значений
                total = conn.execute("SELECT COUNT(*) FROM files").fetchone()[0]
                row = conn.execute("SELECT value FROM meta WHERE key = 'source'").fetchone()
                conn.close()
            except sqlite3.Error:
                continue
            source = json.loads(row[0]) if row else ""
            found.append({"id": folder.name, "files": total, "source": source})
    return {"sessions": found[:20]}


@app.post("/api/sessions/open")
def open_session(payload: dict = Body(...)) -> dict:
    name = str(payload.get("id") or "")
    folder = OUTPUT_DIR / name
    if not name or Path(name).name != name or not (folder / "session.db").is_file():
        raise HTTPException(404, "Сохранённая работа не найдена.")
    if hub.storage is not None and hub.storage.name == name:
        return {"session": session_info(hub.storage)}
    if hub.progress["stage"] == "processing":
        raise HTTPException(409, "Обработка ещё идёт. Дождитесь её окончания.")
    storage = Storage(folder)
    hub.switch(storage)
    if storage.count("status = 'pending'"):
        hub.start_processing()  # работа была прервана — продолжаем с того же места
    else:
        hub.progress = {"stage": "done", "done": storage.count(), "total": storage.count(), "message": ""}
    return {"session": session_info(storage)}


# ---------- 4.1 загрузка ----------

def busy_check() -> None:
    # Стадия «upload» новую работу не блокирует: копирование из браузера могло оборваться
    # (вкладку закрыли или обновили), и новый запуск просто начинает заново.
    if hub.progress["stage"] == "processing":
        raise HTTPException(409, "Обработка ещё идёт. Дождитесь её окончания.")


@app.post("/api/scan")
def scan(payload: dict = Body(...)) -> dict:
    """Способ «а»: путь к папке. Файлы читаются на месте, только на чтение."""
    busy_check()
    folder = check_folder(str(payload.get("path") or ""))
    paths = scan_folder(folder)
    if not paths:
        raise InputError("В этой папке нет файлов. Выберите папку, в которой лежат фотографии.")
    storage = Storage(new_session_dir(OUTPUT_DIR))
    storage.set_meta("source", str(folder))
    storage.set_meta("mode", "folder")
    register_files(storage, folder, paths)
    hub.switch(storage)
    hub.start_processing()
    return {"session": session_info(storage), "total": len(paths)}


SAMPLES_DIR = PROJECT_DIR / "samples"


@app.post("/api/demo")
def demo() -> dict:
    """Демо-набор в один клик: создаёт проверочные снимки (если их ещё нет) и запускает обработку.

    Снимки рисуются кодом tools/make_samples.py на этом компьютере; сеть не нужна.
    """
    busy_check()
    folder = SAMPLES_DIR
    if not folder.is_dir() or not any(folder.iterdir()):
        spec = importlib.util.spec_from_file_location("make_samples", PROJECT_DIR / "tools" / "make_samples.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.make_samples(folder)
    return scan({"path": str(folder)})


PICKER = """
import tkinter as tk
from tkinter import filedialog
root = tk.Tk()
root.withdraw()
root.attributes("-topmost", True)
print(filedialog.askdirectory(title="Выберите папку с фотографиями") or "")
"""


@app.post("/api/pick-folder")
def pick_folder() -> dict:
    """Открывает системное окно выбора папки на этом компьютере (если в Python есть tkinter)."""
    try:
        done = subprocess.run([sys.executable, "-c", PICKER], capture_output=True, timeout=600,
                              env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    except (OSError, subprocess.TimeoutExpired):
        done = None
    if done is None or done.returncode != 0:
        raise HTTPException(501, "Окно выбора папки на этом компьютере недоступно. Вставьте путь "
                                 "к папке в поле вручную или выберите папку через браузер.")
    return {"path": done.stdout.decode("utf-8", errors="replace").strip()}


def safe_relative(raw: str, fallback: str) -> PurePosixPath:
    parts = [p for p in re.split(r"[\\/]+", raw or "") if p not in ("", ".", "..")]
    parts = [re.sub(r'[<>:"|?*\x00-\x1f]', "_", p).strip() or "_" for p in parts]
    return PurePosixPath(*parts) if parts else PurePosixPath(fallback)


@app.post("/api/upload/start")
def upload_start() -> dict:
    """Способ «б»: файлы выбраны в браузере. Копии кладутся в output/<сессия>/input/."""
    busy_check()
    storage = Storage(new_session_dir(OUTPUT_DIR))
    storage.set_meta("mode", "upload")
    (storage.dir / "input").mkdir()
    hub.switch(storage)
    hub.progress = {"stage": "upload", "done": 0, "total": 0, "message": ""}
    return {"session": session_info(storage)}


@app.post("/api/upload/files")
def upload_files(files: list[UploadFile] = File(...), paths: list[str] = Form(...)) -> dict:
    storage = hub.need()
    if hub.progress["stage"] != "upload":
        raise HTTPException(409, "Загрузка не начата.")
    root = storage.dir / "input"
    saved = 0
    for index, upload in enumerate(files):
        relative = safe_relative(paths[index] if index < len(paths) else "", upload.filename or "file")
        target = root.joinpath(*relative.parts)
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            continue  # имя папки не подходит этой системе: файл пропускаем, остальные сохраняем
        for n in range(1, 1000):  # одинаковые имена не перезаписываем, а нумеруем
            candidate = target if n == 1 else target.with_name(f"{target.stem} ({n}){target.suffix}")
            try:
                with open(candidate, "xb") as fh:
                    shutil.copyfileobj(upload.file, fh, 1 << 20)
                saved += 1
                break
            except FileExistsError:
                continue
            except OSError:
                break  # недопустимое имя файла: ошибка в одном файле не останавливает остальные
    hub.progress = {"stage": "upload", "done": hub.progress["done"] + saved,
                    "total": hub.progress["total"], "message": ""}
    return {"saved": saved}


@app.post("/api/upload/finish")
def upload_finish() -> dict:
    storage = hub.need()
    if hub.progress["stage"] != "upload":
        raise HTTPException(409, "Загрузка не начата.")
    root = storage.dir / "input"
    inner = [p for p in root.iterdir()]
    if len(inner) == 1 and inner[0].is_dir():
        root = inner[0]  # браузер передаёт имя выбранной папки первым уровнем
    paths = scan_folder(root)
    if not paths:
        hub.progress = {"stage": "idle", "done": 0, "total": 0, "message": ""}
        raise InputError("В выбранной папке нет файлов. Выберите папку, в которой лежат фотографии.")
    storage.set_meta("source", f"Выбрано в браузере: {root.name} (копии в {root})")
    register_files(storage, root, paths)
    hub.start_processing()
    return {"session": session_info(storage), "total": len(paths)}


@app.post("/api/upload/cancel")
def upload_cancel() -> dict:
    if hub.progress["stage"] == "upload":
        hub.progress = {"stage": "idle", "done": 0, "total": 0, "message": ""}
    return {"ok": True}


# ---------- превью ----------

@app.get("/api/thumb/{file_id}")
def thumb(file_id: int) -> FileResponse:
    path = hub.need().dir / "thumbs" / f"{file_id}.jpg"
    if not path.is_file():
        raise HTTPException(404, "Миниатюры нет")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "max-age=3600"})


@app.get("/api/preview/{file_id}")
def preview(file_id: int) -> FileResponse:
    """Крупный просмотр: JPEG-копия, которую понимает любой браузер (в том числе для TIFF)."""
    storage = hub.need()
    folder = storage.dir / "previews"
    path = folder / f"{file_id}.jpg"
    if not path.is_file():
        row = storage.file(file_id)
        if not row or row["status"] != "ok":
            raise HTTPException(404, "Просмотр недоступен")
        with hub.preview_lock:
            if not path.is_file():
                folder.mkdir(exist_ok=True)
                try:
                    rgb, _ = open_rgb(Path(row["src_path"]), max_side=PREVIEW_SIDE)
                except ImageProblem as problem:
                    raise HTTPException(404, str(problem))
                temp = folder / f"{file_id}.part"
                shrink(rgb, PREVIEW_SIDE).save(temp, "JPEG", quality=88)
                temp.replace(path)
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "max-age=3600"})


# ---------- 4.2 пороги ----------

def clean_settings(payload: dict) -> dict:
    result = default_settings()
    for key, spec in THRESHOLDS.items():
        given = (payload.get("thresholds") or {}).get(key) or {}
        try:
            warn = float(str(given.get("warn", result["thresholds"][key]["warn"])).replace(",", "."))
            bad = float(str(given.get("bad", result["thresholds"][key]["bad"])).replace(",", "."))
        except (TypeError, ValueError):
            raise InputError(f"Порог «{spec['title']}» должен быть числом.")
        if not (math.isfinite(warn) and math.isfinite(bad)) or warn < 0 or bad < 0:
            raise InputError(f"Порог «{spec['title']}» должен быть неотрицательным числом.")
        if (spec["direction"] == "low" and bad > warn) or (spec["direction"] == "high" and bad < warn):
            side = "меньше" if spec["direction"] == "low" else "больше"
            raise InputError(f"«{spec['title']}»: порог дефекта должен быть {side} порога "
                             "предупреждения или равен ему.")
        result["thresholds"][key] = {"warn": warn, "bad": bad}
    try:
        distance = int(payload.get("similar_distance", result["similar_distance"]))
    except (TypeError, ValueError):
        raise InputError("Порог похожести должен быть целым числом от 0 до 32.")
    if not 0 <= distance <= 32:
        raise InputError("Порог похожести должен быть от 0 до 32.")
    result["similar_distance"] = distance
    return result


@app.post("/api/settings")
def save_settings(payload: dict = Body(...)) -> dict:
    storage = hub.need_ready()
    storage.set_meta("settings", default_settings() if payload.get("reset") else clean_settings(payload))
    recompute(storage)
    return snapshot(storage)


# ---------- 4.3 дубликаты ----------

def build_groups(files: list[dict]) -> list[dict]:
    result = []
    for kind, column, prefix in (("exact", "exact_group", "Т"), ("similar", "similar_group", "П")):
        numbers = sorted({f[column] for f in files if f[column]})
        for number in numbers:
            members = [f for f in files if f[column] == number]
            result.append({"kind": kind, "number": number, "label": f"{prefix}-{number}",
                           "members": [m["id"] for m in members],
                           "best": best_copy(members),
                           "identical": len({m["sha256"] for m in members}) == 1})
    return result


@app.get("/api/groups")
def groups() -> dict:
    return {"groups": build_groups(hub.need().files())}


@app.post("/api/groups/choose")
def choose_copy(payload: dict = Body(...)) -> dict:
    """Пользователь выбрал экземпляр: он идёт в подборку, остальные экземпляры группы исключаются."""
    storage = hub.need_ready()
    column = {"exact": "exact_group", "similar": "similar_group"}.get(payload.get("kind"))
    if not column:
        raise HTTPException(400, "Неизвестный тип группы.")
    members = [f for f in storage.files() if f[column] == payload.get("number") and f["status"] == "ok"]
    chosen = payload.get("file_id")
    if chosen not in [m["id"] for m in members]:
        raise HTTPException(400, "Этот файл не входит в группу.")
    changes = {m["id"]: ("selected" if m["id"] == chosen else "excluded") for m in members}
    prefix = "Т" if column == "exact_group" else "П"
    storage.set_selection(changes, f"Выбор экземпляра в группе {prefix}-{payload.get('number')}")
    return snapshot(storage)


@app.post("/api/groups/accept")
def accept_recommendations() -> dict:
    """По команде пользователя: во всех группах, где решений ещё нет, оставить рекомендованный экземпляр.

    Выполняется только по явному нажатию кнопки с подтверждением и отменяется одним действием.
    """
    storage = hub.need_ready()
    files = storage.files()
    by_id = {f["id"]: f for f in files}
    changes: dict[int, str] = {}
    groups_done = manual = 0
    for group in sorted(build_groups(files), key=lambda g: g["kind"] != "similar"):
        members = [by_id[i] for i in group["members"] if by_id[i]["status"] == "ok"]
        if len(members) < 2 or group["best"] is None:
            continue
        if any(m["selection"] != "none" or m["id"] in changes for m in members):
            continue  # в группе уже есть решение пользователя — не трогаем
        if by_id[group["best"]]["category"] == 3:
            manual += 1  # все экземпляры с признаками недостатков: брать ли такой снимок, решает человек
            continue
        for m in members:
            changes[m["id"]] = "selected" if m["id"] == group["best"] else "excluded"
        groups_done += 1
    if not changes:
        if manual:
            raise InputError(f"В оставшихся группах ({manual}) у всех экземпляров есть признаки недостатков. "
                             "Выберите экземпляр в них вручную.")
        raise InputError("Нет групп без решения: рекомендации применять не к чему.")
    storage.set_selection(changes, f"Рекомендации приняты в группах: {groups_done}")
    return {**snapshot(storage), "groups_done": groups_done, "manual_groups": manual}


# ---------- 4.4 отбор ----------

ACTIONS = {"select": ("selected", "В подборку"), "exclude": ("excluded", "Исключено"),
           "reset": ("none", "Возвращено без решения")}


@app.post("/api/selection")
def selection(payload: dict = Body(...)) -> dict:
    storage = hub.need_ready()
    action = ACTIONS.get(payload.get("action"))
    if not action:
        raise HTTPException(400, "Неизвестное действие.")
    files = {f["id"]: f for f in storage.files() if f["status"] == "ok"}
    given = payload.get("ids") if isinstance(payload.get("ids"), list) else []
    ids = [i for i in given if isinstance(i, int) and not isinstance(i, bool) and i in files]
    skipped = 0
    if payload.get("keep_excluded") and action[0] == "selected":
        # массовое «в подборку» не отменяет исключения, сделанные пользователем раньше (например, дубликаты)
        kept = [i for i in ids if files[i]["selection"] != "excluded"]
        skipped, ids = len(ids) - len(kept), kept
    if not ids:
        if skipped:
            raise InputError("Все показанные снимки вы уже исключили раньше. Чтобы вернуть их в подборку, "
                             "выберите в фильтре «Решение» значение «Исключены».")
        raise InputError("Нет снимков, к которым можно применить действие.")
    changed = storage.set_selection({i: action[0] for i in ids}, f"{action[1]}: {len(ids)} шт.")
    return {**snapshot(storage), "changed": changed, "skipped": skipped}


@app.post("/api/selection/preset")
def selection_preset() -> dict:
    """Быстрый отбор: все снимки без замечаний, по которым решения ещё нет.

    Исключённые пользователем снимки не трогаются. Снимки из групп дубликатов, где экземпляр
    ещё не выбран, тоже не трогаются: иначе в подборку попали бы обе копии.
    """
    storage = hub.need_ready()
    files = [f for f in storage.files() if f["status"] == "ok"]
    clean = [f for f in files if f["category"] == 1]
    in_groups = [f for f in clean if f["selection"] == "none" and (f["exact_group"] or f["similar_group"])]
    ids = [f["id"] for f in clean if f["selection"] == "none" and not (f["exact_group"] or f["similar_group"])]
    info = {"kept_excluded": sum(1 for f in clean if f["selection"] == "excluded"),
            "left_in_groups": len(in_groups)}
    if not ids:
        if in_groups:
            raise InputError(f"Остались только снимки из групп дубликатов без решения ({len(in_groups)} шт.). "
                             "Сначала выберите экземпляры на шаге «Дубликаты».")
        raise InputError("Снимков без замечаний, по которым ещё нет решения, не осталось.")
    changed = storage.set_selection({i: "selected" for i in ids}, f"Отобраны снимки без замечаний: {len(ids)} шт.")
    return {**snapshot(storage), "changed": changed, **info}


@app.post("/api/undo")
def undo() -> dict:
    storage = hub.need_ready()
    undone = storage.undo()
    if not undone:
        raise InputError("Отменять нечего: решений пока не было.")
    return {**snapshot(storage), "undone": undone}


# ---------- 4.5 переименование ----------

def rename_plan(storage: Storage, payload: dict) -> list[dict]:
    order = "date" if payload.get("order") == "date" else "name"
    return renaming.build_plan(storage.files(), str(payload.get("template") or ""),
                               payload.get("start"), storage.dir / "renamed", order)


@app.post("/api/rename/preview")
def rename_preview(payload: dict = Body(...)) -> dict:
    storage = hub.need_ready()
    plan = rename_plan(storage, payload)
    return {"plan": [{k: item[k] for k in ("file_id", "old_name", "rel_path", "new_name", "previous_name")}
                     for item in plan],
            "folder": str(storage.dir / "renamed")}


@app.post("/api/rename/execute")
def rename_execute(payload: dict = Body(...)) -> dict:
    storage = hub.need_ready()
    if payload.get("confirm") is not True:
        raise InputError("Подтвердите операцию: отметьте, что таблица новых имён проверена.")
    plan = rename_plan(storage, payload)  # план строится заново: проверки повторяются перед копированием
    result = renaming.execute(storage, plan, storage.dir / "renamed")
    return {"result": result, **snapshot(storage)}


# ---------- 4.6 реестр и 4.7 статистика ----------

@app.post("/api/batch")
def save_batch(payload: dict = Body(...)) -> dict:
    """Сведения о партии: авторы, дата съёмки и событие. В архивных сканах EXIF обычно пуст."""
    storage = hub.need_ready()
    batch = {}
    for key, title in (("authors", "Авторы"), ("shot_date", "Дата съёмки"), ("event", "Событие")):
        value = " ".join(str(payload.get(key) or "").split())
        if len(value) > 300:
            raise InputError(f"Поле «{title}» слишком длинное: сократите до 300 знаков.")
        batch[key] = value
    storage.set_meta("batch", batch)
    return snapshot(storage)


@app.post("/api/registry")
def registry() -> dict:
    storage = hub.need_ready()
    result = write_registry(storage)
    return {"xlsx": result["xlsx"].name, "csv": result["csv"].name, "rows": result["rows"],
            "folder": str(storage.dir), "stats": result["stats"]}


@app.get("/api/download/{name}")
def download(name: str) -> FileResponse:
    storage = hub.need()
    if not re.fullmatch(r"reestr_[0-9_\-]+\.(xlsx|csv)", name):
        raise HTTPException(404, "Файл не найден")
    path = storage.dir / name
    if not path.is_file():
        raise HTTPException(404, "Файл не найден")
    return FileResponse(path, filename=name)


@app.post("/api/open-folder")
def open_folder(payload: dict = Body(default={})) -> dict:
    """Открывает папку результатов в проводнике этого компьютера."""
    storage = hub.need()
    folder = storage.dir / "renamed" if payload.get("which") == "renamed" else storage.dir
    if not folder.is_dir():
        folder = storage.dir
    try:
        if sys.platform.startswith("win"):
            os.startfile(str(folder))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(folder)])
        else:
            subprocess.Popen(["xdg-open", str(folder)])
    except OSError:
        raise HTTPException(501, f"Не удалось открыть папку автоматически. Откройте её вручную: {folder}")
    return {"folder": str(folder)}


# ---------- страница ----------

@app.get("/api/health")
def health() -> dict:
    return {"ok": True}


@app.get("/")
def index() -> FileResponse:
    return FileResponse(WEB_DIR / "index.html")


app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")
