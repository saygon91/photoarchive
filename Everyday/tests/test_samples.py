from __future__ import annotations

from PIL import Image


def test_samples_cover_required_cases(samples):
    names = {p.relative_to(samples).as_posix() for p in samples.rglob("*") if p.is_file()}
    assert len(names) >= 25
    for must in ("IMG_1025.jpg", "blur_strong.jpg", "dark_room.jpg", "overexposed.jpg",
                 "flat_gray.png", "копии/KOPIYA_bez_nazvaniya.jpg", "IMG_1025_small.jpg",
                 "broken_truncated.jpg", "скан 14 (финал).tif", "Photo_001.png"):
        assert must in names


def test_exact_copy_is_byte_identical(samples):
    assert (samples / "IMG_1025.jpg").read_bytes() == \
        (samples / "копии" / "KOPIYA_bez_nazvaniya.jpg").read_bytes()


def test_tricky_formats(samples):
    with Image.open(samples / "really_png.jpg") as img:
        assert img.format == "PNG"
    with Image.open(samples / "gray16.tif") as img:
        assert img.mode.startswith("I;16")
    with Image.open(samples / "cmyk_print.jpg") as img:
        assert img.mode == "CMYK"
    with Image.open(samples / "multi_page.tiff") as img:
        assert getattr(img, "n_frames", 1) == 2
