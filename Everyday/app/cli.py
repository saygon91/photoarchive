"""Командная строка ядра (без интерфейса):

    python -m app.cli analyze <папка> [--out <папка результатов>] [--details]

Печатает сводку и пишет реестр в output/<сессия>/. Исходную папку только читает.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .analysis import category_title
from .config import OUTPUT_DIR
from .pipeline import InputError, check_folder, recompute, register_files, run_processing, scan_folder
from .registry import STAT_LINES, write_registry
from .storage import Storage, new_session_dir


def analyze(folder: str, out: Path | None = None, details: bool = False) -> dict:
    source = check_folder(folder)
    paths = scan_folder(source)
    if not paths:
        raise InputError("В папке нет файлов. Выберите папку, в которой лежат фотографии.")
    storage = Storage(new_session_dir(out or OUTPUT_DIR))
    storage.set_meta("source", str(source))
    storage.set_meta("mode", "folder")
    register_files(storage, source, paths)

    def progress(done: int, total: int) -> None:
        if done == total or done % 10 == 0:
            print(f"\r  обработано {done} из {total}", end="", flush=True)

    run_processing(storage, progress)
    print()
    recompute(storage)
    result = write_registry(storage)
    files = storage.files()
    print()
    for key, title in STAT_LINES:
        print(f"  {title:<42} {result['stats'][key]}")
    if details:
        print()
        print(f"  {'файл':<34} {'кат':>3} {'ярк':>5} {'тёмн':>5} {'свет':>5} {'резк':>7} "
              f"{'разбр':>5} {'гран':>6} {'обр':>4} {'блик':>5} {'Т':>2} {'П':>2}  причины")
        for f in files:
            if f["status"] != "ok":
                print(f"  {f['rel_path'][:34]:<34} ошибка: {f['error']}")
                continue
            print(f"  {f['rel_path'][:34]:<34} {f['category']:>3} {f['brightness']:>5.0f} "
                  f"{f['dark_share']:>5.2f} {f['bright_share']:>5.2f} {f['sharpness']:>7.0f} "
                  f"{f['contrast']:>5.1f} {f['edges']:>6.3f} {f['lost_share'] or 0:>4.2f} {f['glare_share'] or 0:>5.3f} {f['exact_group'] or '':>2} "
                  f"{f['similar_group'] or '':>2}  " + "; ".join(r["text"] for r in f["reasons"]))
    else:
        errors = [f for f in files if f["status"] == "error"]
        if errors:
            print()
            print("  Файлы с ошибками обработки:")
            for f in errors:
                print(f"    {f['rel_path']}: {f['error']}")
        for category in (3, 2):
            chosen = [f for f in files if f.get("category") == category]
            if chosen:
                print()
                print(f"  {category_title(category)}:")
                for f in chosen:
                    print(f"    {f['rel_path']}: " + "; ".join(r["text"] for r in f["reasons"]))
    print()
    print("  Реестр XLSX:", result["xlsx"])
    print("  Реестр CSV: ", result["csv"])
    storage.close()
    return result


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")  # консоль Windows может не знать знак «×»
        except (AttributeError, ValueError):
            pass
    parser = argparse.ArgumentParser(prog="python -m app.cli", description="ФотоАрхив: анализ папки")
    sub = parser.add_subparsers(dest="command", required=True)
    cmd = sub.add_parser("analyze", help="проанализировать папку и записать реестр")
    cmd.add_argument("folder", help="папка с фотографиями (только читается)")
    cmd.add_argument("--out", type=Path, default=None, help="папка результатов (по умолчанию output/)")
    cmd.add_argument("--details", action="store_true", help="показать метрики каждого файла")
    args = parser.parse_args(argv)
    try:
        analyze(args.folder, args.out, args.details)
    except InputError as exc:
        print("Ошибка:", exc, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
