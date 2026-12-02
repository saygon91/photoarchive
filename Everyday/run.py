"""Запуск ФотоАрхива одной командой:  python run.py

Поднимает локальный сервер на 127.0.0.1 и открывает страницу в браузере.
Наружу сервер не слушает: адрес 127.0.0.1 доступен только с этого компьютера.
"""
from __future__ import annotations

import socket
import sys
import threading
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

HOST = "127.0.0.1"
FIRST_PORT = 8000


def free_port(first: int = FIRST_PORT, tries: int = 20) -> int:
    for port in range(first, first + tries):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            try:
                probe.bind((HOST, port))
            except OSError:
                continue
            return port
    raise SystemExit(f"Не нашлось свободного порта от {first} до {first + tries - 1}.")


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")  # консоль Windows может не знать отдельные знаки
        except (AttributeError, ValueError):
            pass
    if sys.version_info < (3, 10):
        raise SystemExit("Нужен Python 3.11 или новее (на 3.10 — с requirements-loose.txt, см. README). "
                         "Сейчас: " + sys.version.split()[0])
    try:
        import uvicorn
        from app.api import app
    except ImportError as exc:
        raise SystemExit(
            f"Не установлены библиотеки ({exc}).\n"
            "Выполните:  python -m pip install -r requirements.txt"
        )
    port = free_port()
    url = f"http://{HOST}:{port}"
    print()
    print("  ФотоАрхив запущен:", url, flush=True)
    if port != FIRST_PORT:
        print(f"  (порт {FIRST_PORT} занят другой программой, поэтому выбран {port})")
    print("  Чтобы остановить, нажмите Ctrl+C в этом окне.")
    print(flush=True)
    if "--no-browser" not in sys.argv:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host=HOST, port=port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
