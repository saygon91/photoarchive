"""Состояние сессии в SQLite: output/<сессия>/session.db.

В базе лежат сведения о файлах, настройки порогов, журнал решений пользователя и журнал копирования.
Сами фотографии в базу не попадают.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime
from pathlib import Path

from .config import default_settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY,
    rel_path TEXT NOT NULL, name TEXT NOT NULL, src_path TEXT NOT NULL,
    size INTEGER, sha256 TEXT,
    status TEXT NOT NULL DEFAULT 'pending', error TEXT,
    format TEXT, pil_format TEXT, width INTEGER, height INTEGER, mode TEXT, frames INTEGER,
    author TEXT, shot_date TEXT, camera TEXT,
    brightness REAL, dark_share REAL, bright_share REAL, sharpness REAL, contrast REAL, edges REAL,
    lost_share REAL, glare_share REAL, sig TEXT,
    dhash TEXT, category INTEGER, reasons TEXT NOT NULL DEFAULT '[]',
    exact_group INTEGER, similar_group INTEGER,
    selection TEXT NOT NULL DEFAULT 'none', new_name TEXT
);
CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch INTEGER NOT NULL, ts TEXT NOT NULL, label TEXT NOT NULL,
    file_id INTEGER NOT NULL, old TEXT NOT NULL, new TEXT NOT NULL, undone INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS renames (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL, file_id INTEGER NOT NULL, new_name TEXT NOT NULL, target TEXT NOT NULL,
    sha256 TEXT, ok INTEGER NOT NULL, error TEXT
);
"""

FILE_COLUMNS = {
    "rel_path", "name", "src_path", "size", "sha256", "status", "error", "format", "pil_format",
    "width", "height", "mode", "frames", "author", "shot_date", "camera", "brightness", "dark_share",
    "bright_share", "sharpness", "contrast", "edges", "lost_share", "glare_share", "sig", "dhash", "category", "reasons", "exact_group",
    "similar_group", "selection", "new_name",
}
SELECTIONS = ("none", "selected", "excluded")


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def new_session_dir(output_root: Path) -> Path:
    """Создаёт новую папку сессии. Существующую папку никогда не использует повторно."""
    output_root.mkdir(parents=True, exist_ok=True)
    base = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    for n in range(1, 1000):
        candidate = output_root / (base if n == 1 else f"{base}_{n}")
        try:
            candidate.mkdir(exist_ok=False)
            return candidate
        except FileExistsError:
            continue
    raise RuntimeError("Не удалось создать папку сессии")


class Storage:
    def __init__(self, session_dir: Path):
        self.dir = Path(session_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.conn = sqlite3.connect(self.dir / "session.db", check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        with self.lock, self.conn:
            self.conn.executescript(SCHEMA)
            have = {r["name"] for r in self.conn.execute("PRAGMA table_info(files)")}
            for column, kind in (("lost_share", "REAL"), ("glare_share", "REAL"), ("sig", "TEXT")):
                if column not in have:  # сессии, созданные более ранней версией
                    self.conn.execute(f"ALTER TABLE files ADD COLUMN {column} {kind}")

    @property
    def name(self) -> str:
        return self.dir.name

    def close(self) -> None:
        with self.lock:
            self.conn.close()

    # --- настройки и служебные значения ---
    def get_meta(self, key: str, default=None):
        with self.lock:
            row = self.conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return json.loads(row["value"]) if row else default

    def set_meta(self, key: str, value) -> None:
        with self.lock, self.conn:
            self.conn.execute("INSERT INTO meta(key, value) VALUES(?, ?) "
                              "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                              (key, json.dumps(value, ensure_ascii=False)))

    def settings(self) -> dict:
        saved = self.get_meta("settings") or {}
        result = default_settings()
        for key, limits in (saved.get("thresholds") or {}).items():
            if key in result["thresholds"]:
                result["thresholds"][key].update(limits)
        if "similar_distance" in saved:
            result["similar_distance"] = int(saved["similar_distance"])
        return result

    # --- файлы ---
    def add_files(self, rows: list[dict]) -> None:
        with self.lock, self.conn:
            self.conn.executemany(
                "INSERT INTO files(rel_path, name, src_path, size) VALUES(?, ?, ?, ?)",
                [(r["rel_path"], r["name"], r["src_path"], r.get("size")) for r in rows])

    def update_file(self, file_id: int, **fields) -> None:
        unknown = set(fields) - FILE_COLUMNS
        if unknown:
            raise KeyError(f"Неизвестные поля: {unknown}")
        if "reasons" in fields and not isinstance(fields["reasons"], str):
            fields["reasons"] = json.dumps(fields["reasons"], ensure_ascii=False)
        sets = ", ".join(f"{k} = ?" for k in fields)
        with self.lock, self.conn:
            self.conn.execute(f"UPDATE files SET {sets} WHERE id = ?", (*fields.values(), file_id))

    def update_many(self, column: str, values: dict[int, object]) -> None:
        if column not in FILE_COLUMNS:
            raise KeyError(column)
        with self.lock, self.conn:
            self.conn.executemany(f"UPDATE files SET {column} = ? WHERE id = ?",
                                  [(v, k) for k, v in values.items()])

    @staticmethod
    def _row(row: sqlite3.Row) -> dict:
        data = dict(row)
        data["reasons"] = json.loads(data.get("reasons") or "[]")
        return data

    def files(self) -> list[dict]:
        with self.lock:
            rows = self.conn.execute("SELECT * FROM files ORDER BY id").fetchall()
        return [self._row(r) for r in rows]

    def file(self, file_id: int) -> dict | None:
        with self.lock:
            row = self.conn.execute("SELECT * FROM files WHERE id = ?", (file_id,)).fetchone()
        return self._row(row) if row else None

    def count(self, where: str = "1=1") -> int:
        with self.lock:
            return self.conn.execute(f"SELECT COUNT(*) FROM files WHERE {where}").fetchone()[0]

    # --- решения пользователя и их отмена ---
    def set_selection(self, changes: dict[int, str], label: str) -> int:
        """Записывает решения одним действием (его можно отменить целиком). Возвращает число изменений."""
        with self.lock, self.conn:
            current = {r["id"]: r["selection"] for r in
                       self.conn.execute("SELECT id, selection FROM files")}
            real = [(fid, current[fid], new) for fid, new in changes.items()
                    if fid in current and new in SELECTIONS and current[fid] != new]
            if not real:
                return 0
            batch = (self.conn.execute("SELECT COALESCE(MAX(batch), 0) FROM decisions").fetchone()[0]) + 1
            ts = now_text()
            self.conn.executemany(
                "INSERT INTO decisions(batch, ts, label, file_id, old, new) VALUES(?, ?, ?, ?, ?, ?)",
                [(batch, ts, label, fid, old, new) for fid, old, new in real])
            self.conn.executemany("UPDATE files SET selection = ? WHERE id = ?",
                                  [(new, fid) for fid, _, new in real])
            return len(real)

    def last_decision(self) -> dict | None:
        with self.lock:
            row = self.conn.execute(
                "SELECT batch, label, ts, COUNT(*) AS n FROM decisions WHERE undone = 0 "
                "GROUP BY batch ORDER BY batch DESC LIMIT 1").fetchone()
        return dict(row) if row else None

    def undo(self) -> dict | None:
        """Отменяет последнее неотменённое действие: возвращает файлам прежние статусы."""
        with self.lock, self.conn:
            last = self.last_decision()
            if not last:
                return None
            rows = self.conn.execute(
                "SELECT file_id, old FROM decisions WHERE batch = ? AND undone = 0",
                (last["batch"],)).fetchall()
            self.conn.executemany("UPDATE files SET selection = ? WHERE id = ?",
                                  [(r["old"], r["file_id"]) for r in rows])
            self.conn.execute("UPDATE decisions SET undone = 1 WHERE batch = ?", (last["batch"],))
            return last

    def log_rename(self, file_id: int, new_name: str, target: str, sha256: str | None,
                   ok: bool, error: str | None = None) -> None:
        with self.lock, self.conn:
            self.conn.execute(
                "INSERT INTO renames(ts, file_id, new_name, target, sha256, ok, error) "
                "VALUES(?, ?, ?, ?, ?, ?, ?)",
                (now_text(), file_id, new_name, target, sha256, int(ok), error))
