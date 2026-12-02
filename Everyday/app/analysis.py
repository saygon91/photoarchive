"""Чтение изображений и оценка технического качества.

Исходные файлы открываются только на чтение. Метрики считаются на уменьшенной копии
(длинная сторона до 1024 точек) в градациях серого — на numpy, без OpenCV.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, UnidentifiedImageError

from .config import ANALYSIS_SIDE, CATEGORY_TITLES, EDGE_STEP, REASONS, THRESHOLDS

# Сканы архивных документов бывают очень большими; предел защищает от «бомб», но не мешает сканам.
Image.MAX_IMAGE_PIXELS = 600_000_000

FORMAT_TITLES = {"JPEG": "JPEG", "MPO": "JPEG", "PNG": "PNG", "TIFF": "TIFF", "BMP": "BMP",
                 "GIF": "GIF", "WEBP": "WEBP", "JPEG2000": "JPEG 2000"}
FORMAT_EXT = {"JPEG": ".jpg", "MPO": ".jpg", "PNG": ".png", "TIFF": ".tif", "BMP": ".bmp",
              "GIF": ".gif", "WEBP": ".webp", "JPEG2000": ".jp2"}

_T = Image.Transpose
ORIENTATION = {2: _T.FLIP_LEFT_RIGHT, 3: _T.ROTATE_180, 4: _T.FLIP_TOP_BOTTOM, 5: _T.TRANSPOSE,
               6: _T.ROTATE_270, 7: _T.TRANSVERSE, 8: _T.ROTATE_90}


class ImageProblem(Exception):
    """Файл не удалось обработать. Текст — причина на русском для пользователя."""


def _clean(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        for enc in ("utf-8", "cp1251", "latin-1"):
            try:
                value = value.decode(enc)
                break
            except UnicodeDecodeError:
                continue
    elif isinstance(value, (tuple, list)):
        value = ", ".join(_clean(v) for v in value)
    text = str(value)
    try:  # Pillow читает строки EXIF как latin-1; на деле там чаще UTF-8
        fixed = text.encode("latin-1").decode("utf-8")
        if fixed != text:
            text = fixed
    except (UnicodeEncodeError, UnicodeDecodeError):
        pass
    return text.replace("\x00", "").strip()


def _clean_date(value) -> str:
    text = _clean(value)
    if len(text) >= 10 and text[4] == ":" and text[7] == ":":
        text = text[:4] + "-" + text[5:7] + "-" + text[8:]
    if text.startswith("0000"):
        return ""
    return text


def read_meta(img: Image.Image) -> dict:
    """Автор, дата съёмки и камера из EXIF (запасной вариант — IPTC). Нет данных — пустые строки."""
    author = date = camera = ""
    orientation = 1
    try:
        exif = img.getexif()
        author = _clean(exif.get(0x013B))
        maker, model = _clean(exif.get(0x010F)), _clean(exif.get(0x0110))
        camera = model if (not maker or maker.lower() in model.lower()) else f"{maker} {model}".strip()
        orientation = int(exif.get(0x0112) or 1)
        sub = exif.get_ifd(0x8769)
        date = _clean_date(sub.get(0x9003) or sub.get(0x9004))
    except Exception:
        pass
    if not author or not date:
        try:
            from PIL import IptcImagePlugin
            iptc = IptcImagePlugin.getiptcinfo(img) or {}
            if not author:
                author = _clean(iptc.get((2, 80)))
            if not date:
                raw = _clean(iptc.get((2, 55)))
                if len(raw) == 8 and raw.isdigit() and not raw.startswith("0000"):
                    date = f"{raw[:4]}-{raw[4:6]}-{raw[6:]}"
        except Exception:
            pass
    return {"author": author, "shot_date": date, "camera": camera, "orientation": orientation}


def to_rgb8(img: Image.Image) -> Image.Image:
    """Приводит любое изображение к RGB 8 бит: 16 бит, CMYK, палитра, прозрачность."""
    mode = img.mode
    if mode.startswith("I;16") or mode in ("I", "F"):
        arr = np.asarray(img).astype(np.float64)
        arr = np.nan_to_num(arr, nan=0.0, posinf=0.0, neginf=0.0)
        hi, lo = (float(arr.max()), float(arr.min())) if arr.size else (0.0, 0.0)
        if mode == "F":
            arr = arr * 255.0 if 0.0 <= lo and hi <= 1.0 else (arr - lo) / max(hi - lo, 1e-9) * 255.0
        elif hi > 65535:
            arr = arr / hi * 255.0
        elif hi > 255:
            arr = arr / 257.0
        return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8)).convert("RGB")
    if mode == "RGB":
        return img.copy()
    if mode in ("RGBA", "LA", "PA", "RGBa", "La") or (mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        canvas = Image.new("RGB", rgba.size, (255, 255, 255))
        canvas.paste(rgba, mask=rgba.getchannel("A"))
        return canvas
    return img.convert("RGB")


def shrink(img: Image.Image, side: int) -> Image.Image:
    w, h = img.size
    longest = max(w, h)
    if longest <= side:
        return img
    scale = side / longest
    size = (max(1, round(w * scale)), max(1, round(h * scale)))
    return img.resize(size, Image.Resampling.LANCZOS, reducing_gap=2.0)


def open_rgb(path: Path, max_side: int | None = None) -> tuple[Image.Image, dict]:
    """Открывает файл на чтение и возвращает (RGB-копию с учётом поворота EXIF, сведения о файле).

    Формат определяется по содержимому. У многостраничного TIFF берётся первый кадр.
    max_side разрешает JPEG декодироваться сразу уменьшенным — это только ускорение.
    """
    try:
        img = Image.open(path)
    except UnidentifiedImageError:
        raise ImageProblem("Файл повреждён или не является изображением: формат не распознаётся")
    except FileNotFoundError:
        raise ImageProblem("Файл не найден: возможно, его переместили после начала работы")
    except PermissionError:
        raise ImageProblem("Нет прав на чтение файла")
    except Image.DecompressionBombError:
        raise ImageProblem("Изображение слишком большое для обработки")
    except Exception as exc:
        raise ImageProblem(f"Файл не удалось открыть ({type(exc).__name__})")
    with img:
        meta = read_meta(img)
        width, height = img.size
        info = {
            "format": FORMAT_TITLES.get(img.format or "", img.format or "неизвестен"),
            "pil_format": img.format or "",
            "mode": img.mode,
            "frames": int(getattr(img, "n_frames", 1) or 1),
            **meta,
        }
        if meta["orientation"] in (5, 6, 7, 8):
            width, height = height, width
        info["width"], info["height"] = width, height
        try:
            if max_side and img.format in ("JPEG", "MPO"):
                img.draft(None, (max_side * 2, max_side * 2))
            img.load()
            rgb = to_rgb8(img)
        except MemoryError:
            raise ImageProblem("Не хватило памяти, чтобы прочитать изображение")
        except Image.DecompressionBombError:
            raise ImageProblem("Изображение слишком большое для обработки")
        except Exception as exc:
            if "truncated" in str(exc).lower():
                raise ImageProblem("Файл повреждён: данные изображения обрываются (записан не полностью)")
            raise ImageProblem("Файл повреждён: не удалось прочитать данные изображения")
    method = ORIENTATION.get(meta["orientation"])
    if method is not None:
        rgb = rgb.transpose(method)
    return rgb, info


def measure(gray: np.ndarray) -> dict:
    """Метрики качества по серой копии (значения 0–255)."""
    g = gray.astype(np.float32)
    result = {
        "brightness": float(g.mean()),
        "dark_share": float((g < 16).mean()),
        "bright_share": float((g > 240).mean()),
        "contrast": float(g.std()),
        "sharpness": 0.0,
        "edges": 0.0,
        "lost_share": 0.0,
    }
    # Оборванный JPEG декодер дорисовывает ровной серой заливкой: считаем однотонные строки снизу.
    flat_rows = 0
    for value in g.std(axis=1)[::-1]:
        if value >= 2.0:
            break
        flat_rows += 1
    if flat_rows < g.shape[0]:
        result["lost_share"] = flat_rows / g.shape[0]
    if g.shape[0] >= 3 and g.shape[1] >= 3:
        center = g[1:-1, 1:-1]
        laplacian = g[:-2, 1:-1] + g[2:, 1:-1] + g[1:-1, :-2] + g[1:-1, 2:] - 4.0 * center
        result["sharpness"] = float(laplacian.var())
        gx = g[1:-1, 2:] - g[1:-1, :-2]
        gy = g[2:, 1:-1] - g[:-2, 1:-1]
        result["edges"] = float((np.hypot(gx, gy) > EDGE_STEP).mean())
    return result


def analyse_image(rgb: Image.Image) -> tuple[dict, Image.Image]:
    """Возвращает метрики и серую рабочую копию (она же нужна для dHash)."""
    gray = shrink(rgb, ANALYSIS_SIDE).convert("L")
    return measure(np.asarray(gray)), gray


def _fmt(value: float) -> str:
    if abs(value) < 1:
        return f"{value:.3f}".rstrip("0").rstrip(".") or "0"
    return f"{value:.0f}"


def classify(metrics: dict, thresholds: dict) -> tuple[int, list[dict]]:
    """Категория (1–3) и причины. thresholds: {ключ: {"warn": x, "bad": y}}."""
    found: dict[str, dict] = {}
    for key, spec in THRESHOLDS.items():
        limits = thresholds.get(key) or spec
        value = metrics.get(spec["metric"])
        if value is None:
            continue
        warn, bad = float(limits["warn"]), float(limits["bad"])
        low = spec["direction"] == "low"
        level = 0
        if (value < bad) if low else (value > bad):
            level = 2
        elif (value < warn) if low else (value > warn):
            level = 1
        if level:
            limit = bad if level == 2 else warn
            sign = "меньше" if low else "больше"
            found[key] = {
                "key": key, "level": level, "text": REASONS[key][level - 1],
                "detail": f"значение {_fmt(value)} {sign} порога {_fmt(limit)}",
            }
            if key == "lost":
                found[key]["text"] += f" (около {round(value * 100)} % высоты)"
    # Одна причина на явление: из пары «средняя яркость / доля точек» остаётся более сильная.
    for a, b in (("brightness_low", "dark_share"), ("brightness_high", "bright_share")):
        if a in found and b in found:
            weaker = a if found[a]["level"] < found[b]["level"] else b
            del found[weaker]
    # У почти однотонного кадра резкость мала по определению — «размытие» для него не причина.
    if found.get("contrast", {}).get("level") == 2:
        found.pop("sharpness", None)
    reasons = sorted(found.values(), key=lambda r: -r["level"])
    category = 1 + max((r["level"] for r in reasons), default=0)
    return category, reasons


def category_title(category: int | None) -> str:
    return CATEGORY_TITLES.get(category or 0, "Ошибка обработки")
