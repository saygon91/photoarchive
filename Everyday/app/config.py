"""Настройки по умолчанию: пороги анализа и размеры рабочих копий.

У каждой метрики два порога: «предупреждение» (warn) и «дефект» (bad).
Пользователь меняет их на странице «Анализ»; значения сессии хранятся в session.db.
"""
from __future__ import annotations

from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
PROJECT_DIR = APP_DIR.parent
WEB_DIR = PROJECT_DIR / "web"
OUTPUT_DIR = PROJECT_DIR / "output"

ANALYSIS_SIDE = 1024   # длинная сторона копии, на которой считаются метрики
THUMB_SIDE = 360       # миниатюра в сетке
PREVIEW_SIDE = 1600    # крупный просмотр
EDGE_STEP = 24.0       # перепад яркости, с которого пиксель считается границей

# direction: "low" — плохо, когда значение меньше порога; "high" — когда больше.
THRESHOLDS: dict[str, dict] = {
    "brightness_low": {"metric": "brightness", "direction": "low", "warn": 70.0, "bad": 45.0,
                       "title": "Средняя яркость: слишком тёмный снимок", "unit": "0–255"},
    "dark_share": {"metric": "dark_share", "direction": "high", "warn": 0.40, "bad": 0.65,
                   "title": "Доля очень тёмных точек (темнее 16)", "unit": "доля 0–1"},
    "brightness_high": {"metric": "brightness", "direction": "high", "warn": 190.0, "bad": 215.0,
                        "title": "Средняя яркость: слишком светлый снимок", "unit": "0–255"},
    "bright_share": {"metric": "bright_share", "direction": "high", "warn": 0.35, "bad": 0.60,
                     "title": "Доля пересвеченных точек (светлее 240)", "unit": "доля 0–1"},
    "sharpness": {"metric": "sharpness", "direction": "low", "warn": 120.0, "bad": 40.0,
                  "title": "Резкость (чем меньше, тем сильнее размытие)", "unit": "условные единицы"},
    "contrast": {"metric": "contrast", "direction": "low", "warn": 22.0, "bad": 9.0,
                 "title": "Разброс яркости (однотонность)", "unit": "0–127"},
    "edges": {"metric": "edges", "direction": "low", "warn": 0.020, "bad": 0.004,
              "title": "Доля точек на границах объектов (детальность)", "unit": "доля 0–1"},
}

SIMILAR_DISTANCE = 10  # расстояние Хэмминга между 64-битными dHash, до которого снимки считаются похожими

CATEGORY_TITLES = {
    1: "Без технических замечаний",
    2: "Требует дополнительной проверки",
    3: "Имеет признаки технических недостатков",
}

# Сообщения по каждому порогу: (предупреждение, дефект)
REASONS = {
    "brightness_low": ("Снимок тёмный: недостаточная яркость",
                       "Снимок очень тёмный: недостаточная яркость"),
    "dark_share": ("Много очень тёмных участков",
                   "Большая часть кадра почти чёрная: недостаточная яркость"),
    "brightness_high": ("Снимок слишком светлый: чрезмерная яркость",
                        "Снимок сильно пересвечен: чрезмерная яркость"),
    "bright_share": ("Заметная засветка: много выбеленных участков",
                     "Сильная засветка: большая часть кадра выбелена"),
    "sharpness": ("Недостаточная резкость", "Сильное размытие"),
    "contrast": ("Малый разброс яркости: изображение близко к однотонному",
                 "Почти однотонное изображение"),
    "edges": ("Мало выраженных деталей", "Отсутствуют выраженные детали"),
}


def default_settings() -> dict:
    return {
        "thresholds": {k: {"warn": v["warn"], "bad": v["bad"]} for k, v in THRESHOLDS.items()},
        "similar_distance": SIMILAR_DISTANCE,
    }
