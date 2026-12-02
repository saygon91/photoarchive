"""Генератор синтетического набора снимков для проверки ФотоАрхива.

Запуск:  python tools/make_samples.py [папка]
По умолчанию создаёт папку samples/ рядом с run.py. Сеть не нужна, набор всегда одинаковый.
Все картинки рисуются кодом: чужих фотографий и готовых файлов в наборе нет.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent.parent


def scene(seed: int, size: tuple[int, int] = (1600, 1200)) -> Image.Image:
    """Резкая «фотография»: градиентный фон, много фигур и линий, мелкая фактура."""
    rng = np.random.default_rng(seed)
    w, h = size
    y = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None] * np.ones((1, w), dtype=np.float32)
    x = np.ones((h, 1), dtype=np.float32) * np.linspace(0.0, 1.0, w, dtype=np.float32)[None, :]
    c = rng.uniform(60, 150, size=3)
    base = np.stack(
        [c[0] + 70 * y + 30 * x, c[1] + 50 * y - 20 * x, c[2] - 40 * y + 40 * x], axis=-1
    )
    img = Image.fromarray(np.clip(base, 0, 255).astype(np.uint8))
    draw = ImageDraw.Draw(img)
    for _ in range(70):
        x0, y0 = int(rng.integers(0, w)), int(rng.integers(0, h))
        dx, dy = int(rng.integers(w // 40, w // 5)), int(rng.integers(h // 40, h // 5))
        color = tuple(int(v) for v in rng.integers(20, 235, size=3))
        kind = int(rng.integers(0, 3))
        if kind == 0:
            draw.rectangle([x0, y0, x0 + dx, y0 + dy], fill=color)
        elif kind == 1:
            draw.ellipse([x0, y0, x0 + dx, y0 + dy], fill=color)
        else:
            draw.line([x0, y0, x0 + dx, y0 - dy], fill=color, width=int(rng.integers(2, 7)))
    arr = np.asarray(img).astype(np.float32)
    arr += rng.normal(0, 7, size=(h, w, 1)).astype(np.float32)
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))


def adjust(img: Image.Image, gain: float = 1.0, offset: float = 0.0) -> Image.Image:
    arr = np.asarray(img).astype(np.float32) * gain + offset
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))


def exif_bytes(artist: str | None = None, date: str | None = None, model: str | None = None,
               orientation: int | None = None) -> Image.Exif:
    exif = Image.Exif()
    if artist:
        exif[0x013B] = artist.encode("utf-8")  # как пишут камеры и редакторы: UTF-8
    if model:
        exif[0x010F] = "Synthetic"
        exif[0x0110] = model
    if orientation:
        exif[0x0112] = orientation
    if date:
        exif.get_ifd(0x8769)[0x9003] = date
    return exif


def make_samples(out: Path) -> list[tuple[str, str]]:
    """Создаёт набор и возвращает список (файл, что ожидается от программы)."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "копии").mkdir(exist_ok=True)
    (out / "вложенная" / "папка").mkdir(parents=True, exist_ok=True)
    notes: list[tuple[str, str]] = []

    def note(name: str, text: str) -> None:
        notes.append((name, text))

    s1 = scene(1)
    s1.save(out / "IMG_1025.jpg", quality=92,
            exif=exif_bytes("Иванов И. И.", "2019:05:17 10:30:00", "Камера-1"))
    note("IMG_1025.jpg", "без замечаний; автор и дата съёмки в реестре")

    s2 = scene(2, (2400, 1600))
    s2.save(out / "DSC_4587.jpg", quality=92, exif=exif_bytes("Сейтказы А.", "2021:11:03 15:02:44"))
    note("DSC_4587.jpg", "без замечаний")

    scene(3, (1200, 900)).save(out / "Photo_001.png")
    note("Photo_001.png", "без замечаний, формат PNG")

    scene(4).save(out / "скан 14 (финал).tif", compression="tiff_lzw")
    note("скан 14 (финал).tif", "без замечаний, формат TIFF, кириллица и пробелы в имени")

    scene(5).filter(ImageFilter.GaussianBlur(1.0)).save(out / "встреча_нерезко.jpeg", quality=90)
    note("встреча_нерезко.jpeg", "недостаточная резкость — требует проверки")

    scene(6).filter(ImageFilter.GaussianBlur(9)).save(out / "blur_strong.jpg", quality=90)
    note("blur_strong.jpg", "сильное размытие — категория 3")

    adjust(scene(7), gain=0.10).save(out / "dark_room.jpg", quality=90)
    note("dark_room.jpg", "недостаточная яркость — категория 3")

    adjust(scene(8), gain=0.56).save(out / "dim.jpg", quality=90)
    note("dim.jpg", "тёмный снимок — требует проверки")

    adjust(scene(9), gain=1.6, offset=150).save(out / "overexposed.jpg", quality=90)
    note("overexposed.jpg", "засветка — категория 3")

    rng = np.random.default_rng(10)
    flat = np.clip(128 + rng.normal(0, 1.0, size=(900, 1200, 3)), 0, 255).astype(np.uint8)
    Image.fromarray(flat).save(out / "flat_gray.png")
    note("flat_gray.png", "почти однотонное изображение — категория 3")

    gx = np.linspace(90, 150, 1400, dtype=np.float32)[None, :] * np.ones((1000, 1), dtype=np.float32)
    Image.fromarray(np.stack([gx, gx + 5, gx + 12], axis=-1).astype(np.uint8)).save(
        out / "low_detail.jpg", quality=92)
    note("low_detail.jpg", "нет выраженных деталей")

    (out / "копии" / "KOPIYA_bez_nazvaniya.jpg").write_bytes((out / "IMG_1025.jpg").read_bytes())
    note("копии/KOPIYA_bez_nazvaniya.jpg", "точный дубликат IMG_1025.jpg под другим именем")

    s1.resize((800, 600), Image.Resampling.LANCZOS).save(out / "IMG_1025_small.jpg", quality=60)
    note("IMG_1025_small.jpg", "визуально похож на IMG_1025.jpg (уменьшен и пережат)")

    adjust(s2, gain=1.05, offset=12).save(out / "DSC_4587_edit.jpg", quality=80)
    note("DSC_4587_edit.jpg", "визуально похож на DSC_4587.jpg (изменена яркость)")

    full = (out / "DSC_4587.jpg").read_bytes()
    (out / "broken_truncated.jpg").write_bytes(full[: len(full) // 3])
    note("broken_truncated.jpg", "ошибка обработки: файл обрезан")

    (out / "not_a_photo.jpg").write_bytes("Это текстовый файл, а не фотография.\n".encode("utf-8") * 20)
    note("not_a_photo.jpg", "ошибка обработки: не изображение")

    (out / "empty.png").write_bytes(b"")
    note("empty.png", "ошибка обработки: пустой файл")

    scene(11, (1000, 750)).save(out / "really_png.jpg", format="PNG")
    note("really_png.jpg", "формат PNG, хотя расширение .jpg; при переименовании получит .png")

    scene(12, (1000, 750)).save(out / "multi_page.tiff", save_all=True,
                                append_images=[scene(13, (1000, 750))])
    note("multi_page.tiff", "многостраничный TIFF: берётся первый кадр")

    g = np.asarray(scene(14, (1200, 900)).convert("L")).astype(np.uint16) * 257
    Image.fromarray(g).save(out / "gray16.tif")
    note("gray16.tif", "16-битный TIFF: без замечаний, превью не чёрное и не белое")

    scene(15, (1200, 900)).convert("CMYK").save(out / "cmyk_print.jpg", quality=90)
    note("cmyk_print.jpg", "CMYK: превью с нормальными цветами")

    rgba = scene(16, (900, 900)).convert("RGBA")
    mask = Image.new("L", rgba.size, 0)
    ImageDraw.Draw(mask).ellipse([60, 60, 840, 840], fill=255)
    rgba.putalpha(mask)
    rgba.save(out / "logo_alpha.png")
    note("logo_alpha.png", "PNG с прозрачностью: фон превью белый; много белого — требует проверки")

    scene(17, (1200, 1600)).rotate(90, expand=True).save(
        out / "rotated_exif.jpg", quality=90, exif=exif_bytes(orientation=6))
    note("rotated_exif.jpg", "повёрнут через EXIF: превью стоит вертикально")

    scene(18, (320, 240)).save(out / "small_320.jpg", quality=85)
    note("small_320.jpg", "малое разрешение 320×240")

    s19 = scene(19)
    s19.save(out / "вложенная" / "папка" / "DSC_0001.JPG", quality=92)
    note("вложенная/папка/DSC_0001.JPG", "файл во вложенной папке: найден при обходе")

    cut = np.asarray(s19).copy()
    cut[int(cut.shape[0] * 0.6):] = 128  # так выглядит оборванный JPEG: низ залит серым
    Image.fromarray(cut).save(out / "obryv_DSC_0001.jpg", quality=92)
    note("obryv_DSC_0001.jpg", "нижние 40 % кадра залиты серым — категория 3; похож на DSC_0001.JPG")

    glare = np.asarray(scene(3, (1200, 900))).astype(np.float32)
    yy, xx = np.mgrid[0:900, 0:1200]
    spot = np.exp(-(((xx - 420) / 240.0) ** 2 + ((yy - 380) / 216.0) ** 2))[..., None]
    alpha = np.clip(1.8 * spot, 0, 1)  # блик выбеливает середину и размывает детали вокруг
    Image.fromarray(np.clip(glare * (1 - alpha) + 255 * alpha, 0, 255).astype(np.uint8)).save(
        out / "Photo_001_blik.jpg", quality=90)
    note("Photo_001_blik.jpg", "блик — категория 3; копия Photo_001.png, попадает с ней в одну группу")
    return notes


def main() -> int:
    try:
        sys.stdout.reconfigure(errors="replace")  # консоль Windows может не знать знак «×»
    except (AttributeError, ValueError):
        pass
    out = Path(sys.argv[1]).expanduser() if len(sys.argv) > 1 else ROOT / "samples"
    notes = make_samples(out)
    print(f"Создано файлов: {len(notes)}")
    print(f"Папка: {out.resolve()}")
    print()
    for name, text in notes:
        print(f"  {name:<34} {text}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
