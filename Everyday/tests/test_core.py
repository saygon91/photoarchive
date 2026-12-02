from __future__ import annotations

import csv
import hashlib

import numpy as np
import pytest
from openpyxl import load_workbook
from PIL import Image, ImageFilter

from app import rename
from app.analysis import classify, measure
from app.config import default_settings
from app.duplicates import dhash, group_similar, hamming
from app.pipeline import InputError, check_folder, recompute, register_files, run_processing, scan_folder
from app.registry import COLUMNS, statistics, write_registry
from app.storage import Storage, new_session_dir
from conftest import tree_digest


@pytest.fixture(scope="module")
def session(samples, tmp_path_factory):
    before = tree_digest(samples)
    storage = Storage(new_session_dir(tmp_path_factory.mktemp("output")))
    storage.set_meta("source", str(samples))
    register_files(storage, samples, scan_folder(samples))
    progress = []
    run_processing(storage, lambda done, total: progress.append((done, total)))
    yield storage, before, progress
    storage.close()


def by_path(storage) -> dict:
    return {f["rel_path"]: f for f in storage.files()}


def test_all_files_counted_and_progress_reported(session, samples):
    storage, _, progress = session
    files = storage.files()
    assert len(files) == 27
    assert progress[-1] == (27, 27)
    assert "вложенная/папка/DSC_0001.JPG" in by_path(storage)


def test_broken_files_do_not_stop_processing(session):
    storage, _, _ = session
    files = by_path(storage)
    errors = {p: f["error"] for p, f in files.items() if f["status"] == "error"}
    assert set(errors) == {"broken_truncated.jpg", "not_a_photo.jpg", "empty.png"}
    assert "обрываются" in errors["broken_truncated.jpg"]
    assert "не является изображением" in errors["not_a_photo.jpg"]
    assert "пустой" in errors["empty.png"]
    assert sum(1 for f in files.values() if f["status"] == "ok") == 24
    assert all(f["status"] != "pending" for f in files.values())


def test_format_by_content_size_and_resolution(session, samples):
    files = by_path(session[0])
    assert files["really_png.jpg"]["format"] == "PNG"
    assert files["скан 14 (финал).tif"]["format"] == "TIFF"
    assert files["IMG_1025.jpg"]["format"] == "JPEG"
    assert (files["DSC_4587.jpg"]["width"], files["DSC_4587.jpg"]["height"]) == (2400, 1600)
    assert files["IMG_1025.jpg"]["size"] == (samples / "IMG_1025.jpg").stat().st_size
    assert files["multi_page.tiff"]["frames"] == 2
    # поворот из EXIF учтён: снимок вертикальный
    assert files["rotated_exif.jpg"]["height"] > files["rotated_exif.jpg"]["width"]


def test_16bit_and_cmyk_are_not_black_or_white(session):
    files = by_path(session[0])
    for name in ("gray16.tif", "cmyk_print.jpg", "logo_alpha.png"):
        assert 60 < files[name]["brightness"] < 200, name
    thumb = session[0].dir / "thumbs" / f"{files['gray16.tif']['id']}.jpg"
    with Image.open(thumb) as img:
        assert img.format == "JPEG" and max(img.size) <= 360


def test_quality_categories(session):
    files = by_path(session[0])
    for name in ("IMG_1025.jpg", "DSC_4587.jpg", "Photo_001.png", "скан 14 (финал).tif"):
        assert files[name]["category"] == 1, name
        assert files[name]["reasons"] == []
    expected = {
        "blur_strong.jpg": "sharpness", "dark_room.jpg": "brightness_low",
        "overexposed.jpg": "brightness_high", "flat_gray.png": "contrast", "low_detail.jpg": "edges",
    }
    for name, key in expected.items():
        assert files[name]["category"] == 3, name
        keys = {r["key"] for r in files[name]["reasons"]}
        assert key in keys or {"dark_share", "bright_share"} & keys, (name, keys)
    assert files["dim.jpg"]["category"] == 2
    assert files["встреча_нерезко.jpeg"]["category"] == 2
    # оборванное изображение: низ кадра залит серым
    cut = files["obryv_DSC_0001.jpg"]
    assert cut["category"] == 3 and 0.38 < cut["lost_share"] < 0.42
    assert "lost" in {r["key"] for r in cut["reasons"]}
    assert files["IMG_1025.jpg"]["lost_share"] == 0
    # блик: светлое размытое пятно; у исходного снимка и у засвеченного целиком его нет
    blik = files["Photo_001_blik.jpg"]
    assert blik["category"] == 3 and "glare" in {r["key"] for r in blik["reasons"]}
    assert files["Photo_001.png"]["glare_share"] == 0
    assert "glare" not in {r["key"] for r in files["overexposed.jpg"]["reasons"]}
    # белые поля вокруг изображения — не блик и не обрыв
    assert not {"glare", "lost"} & {r["key"] for r in files["logo_alpha.png"]["reasons"]}


def test_metadata_from_exif(session):
    files = by_path(session[0])
    assert files["IMG_1025.jpg"]["author"] == "Иванов И. И."
    assert files["IMG_1025.jpg"]["shot_date"] == "2019-05-17 10:30:00"
    assert files["Photo_001.png"]["author"] == "" and files["Photo_001.png"]["shot_date"] == ""


def test_exact_and_similar_groups(session):
    files = by_path(session[0])
    original, copy = files["IMG_1025.jpg"], files["копии/KOPIYA_bez_nazvaniya.jpg"]
    assert original["sha256"] == copy["sha256"]
    assert original["exact_group"] and original["exact_group"] == copy["exact_group"]
    assert files["DSC_4587.jpg"]["exact_group"] is None
    assert files["IMG_1025_small.jpg"]["similar_group"] == original["similar_group"] is not None
    assert files["DSC_4587_edit.jpg"]["similar_group"] == files["DSC_4587.jpg"]["similar_group"] is not None
    # копии с дефектом (блик, обрыв) находятся по совпадению остальных участков кадра
    assert files["Photo_001_blik.jpg"]["similar_group"] == files["Photo_001.png"]["similar_group"] is not None
    assert files["obryv_DSC_0001.jpg"]["similar_group"] == \
        files["вложенная/папка/DSC_0001.JPG"]["similar_group"] is not None
    assert files["скан 14 (финал).tif"]["similar_group"] is None


def test_nothing_is_decided_automatically(session):
    assert all(f["selection"] == "none" for f in session[0].files())


def test_sharpness_and_dhash_primitives():
    rng = np.random.default_rng(0)
    sharp = Image.fromarray(rng.integers(0, 255, size=(300, 400), dtype=np.uint8))
    blurred = sharp.filter(ImageFilter.GaussianBlur(4))
    assert measure(np.asarray(sharp))["sharpness"] > 50 * measure(np.asarray(blurred))["sharpness"]
    picture = Image.fromarray((np.linspace(0, 255, 400)[None, :] * np.ones((300, 1))).astype(np.uint8))
    assert hamming(dhash(picture), dhash(picture.resize((200, 150)))) == 0
    assert hamming(dhash(picture), dhash(picture.transpose(Image.Transpose.FLIP_LEFT_RIGHT))) > 30
    assert len(dhash(picture)) == 16


def test_similar_threshold_is_respected():
    files = [
        {"id": 1, "status": "ok", "dhash": "0000000000000000", "sha256": "a", "brightness": 100, "contrast": 40},
        {"id": 2, "status": "ok", "dhash": "000000000000000f", "sha256": "b", "brightness": 100, "contrast": 40},
        {"id": 3, "status": "ok", "dhash": "ffffffffffffffff", "sha256": "c", "brightness": 100, "contrast": 40},
    ]
    assert group_similar(files, 4, extra=0) == [[1, 2]]
    assert group_similar(files, 3, extra=0) == []


def test_thresholds_change_category(session):
    storage = session[0]
    settings = default_settings()
    category, reasons = classify({"brightness": 120, "dark_share": 0, "bright_share": 0,
                                  "sharpness": 50, "contrast": 40, "edges": 0.1},
                                 settings["thresholds"])
    assert category == 2 and reasons[0]["key"] == "sharpness"
    settings["thresholds"]["sharpness"] = {"warn": 5, "bad": 1}
    storage.set_meta("settings", settings)
    recompute(storage)
    assert by_path(storage)["встреча_нерезко.jpeg"]["category"] == 1
    storage.set_meta("settings", default_settings())
    recompute(storage)


def test_selection_and_undo(session):
    storage = session[0]
    files = by_path(storage)
    a, b = files["IMG_1025.jpg"]["id"], files["DSC_4587.jpg"]["id"]
    assert storage.set_selection({a: "selected", b: "selected"}, "тест") == 2
    assert storage.set_selection({a: "excluded"}, "тест 2") == 1
    assert storage.file(a)["selection"] == "excluded"
    assert storage.undo()["label"] == "тест 2"
    assert storage.file(a)["selection"] == "selected"
    storage.undo()
    assert storage.file(a)["selection"] == "none" and storage.file(b)["selection"] == "none"
    assert storage.undo() is None


@pytest.mark.parametrize("template, expected", [
    ("F708_OP1_D25_{n:03}", ("F708_OP1_D25_", 3, "")),
    ("фото-{n}", ("фото-", 1, "")),
    ("A{n:04}_Б", ("A", 4, "_Б")),
    ("F708_{n:03}.jpg", ("F708_", 3, "")),
])
def test_template_ok(template, expected):
    assert rename.parse_template(template) == expected


@pytest.mark.parametrize("template", ["", "   ", "без номера", "{n}{n}", "a/b{n}", "x{m}", "a:{n}", "{n:03"])
def test_template_errors(template):
    with pytest.raises(InputError):
        rename.parse_template(template)


def test_rename_full_cycle(session, samples):
    storage, before, _ = session
    files = by_path(storage)
    target = storage.dir / "renamed"
    with pytest.raises(InputError, match="нет ни одного"):
        rename.build_plan(storage.files(), "F708_OP1_D25_{n:03}", 1, target)
    picked = ["IMG_1025.jpg", "really_png.jpg", "скан 14 (финал).tif", "Photo_001.png"]
    storage.set_selection({files[n]["id"]: "selected" for n in picked}, "тест")
    plan = rename.build_plan(storage.files(), "F708_OP1_D25_{n:03}", 7, target)
    names = {item["old_name"]: item["new_name"] for item in plan}
    assert names == {"IMG_1025.jpg": "F708_OP1_D25_007.jpg", "Photo_001.png": "F708_OP1_D25_008.png",
                     "really_png.jpg": "F708_OP1_D25_009.png", "скан 14 (финал).tif": "F708_OP1_D25_010.tif"}
    assert not target.exists()  # предпросмотр ничего не создаёт
    result = rename.execute(storage, plan, target)
    assert result["copied"] == 4 and result["errors"] == []
    copy = target / "F708_OP1_D25_007.jpg"
    assert hashlib.sha256(copy.read_bytes()).hexdigest() == files["IMG_1025.jpg"]["sha256"]
    assert by_path(storage)["IMG_1025.jpg"]["new_name"] == "F708_OP1_D25_007.jpg"
    # повтор с теми же именами запрещён, существующие файлы не перезаписаны
    stamp = copy.stat().st_mtime_ns
    with pytest.raises(InputError, match="уже есть файлы"):
        rename.build_plan(storage.files(), "F708_OP1_D25_{n:03}", 7, target)
    assert copy.stat().st_mtime_ns == stamp
    with pytest.raises(FileExistsError):
        rename.copy_verified(samples / "DSC_4587.jpg", copy, None)
    assert hashlib.sha256(copy.read_bytes()).hexdigest() == files["IMG_1025.jpg"]["sha256"]
    # исходная папка не изменилась ни на байт
    assert tree_digest(samples) == before


def test_registry_files(session):
    storage = session[0]
    first = write_registry(storage)
    second = write_registry(storage)
    assert first["xlsx"] != second["xlsx"] and first["xlsx"].exists() and second["xlsx"].exists()
    raw = first["csv"].read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    rows = list(csv.reader(raw.decode("utf-8-sig").splitlines(), delimiter=";"))
    assert rows[0] == COLUMNS and len(rows) == 28
    by_name = {r[1]: r for r in rows[1:]}
    assert by_name["IMG_1025.jpg"][2] == "F708_OP1_D25_007.jpg"
    assert by_name["IMG_1025.jpg"][3] == "Иванов И. И."
    assert by_name["IMG_1025.jpg"][4] == "17.05.2019 10:30:00"
    assert by_name["IMG_1025.jpg"][10].startswith("Точный дубликат, группа Т-1")
    assert by_name["IMG_1025.jpg"][11] == "Включён в подборку"
    assert len(by_name["IMG_1025.jpg"][12]) == 64
    assert by_name["empty.png"][8] == "Ошибка обработки" and "пустой" in by_name["empty.png"][9]
    book = load_workbook(first["xlsx"])
    assert book.sheetnames == ["Реестр", "Статистика", "Сведения"]
    assert book["Реестр"].max_row == 28
    stats = statistics(storage.files())
    assert (stats["total"], stats["processed"], stats["errors"]) == (27, 24, 3)
    assert stats["exact_groups"] == 1 and stats["similar_groups"] == 4 and stats["selected"] == 4


def test_folder_input_errors(tmp_path):
    with pytest.raises(InputError, match="пустое"):
        check_folder("  ")
    with pytest.raises(InputError, match="не найдена"):
        check_folder(str(tmp_path / "нет такой папки"))
    file = tmp_path / "a.txt"
    file.write_text("x")
    with pytest.raises(InputError, match="файл, а не папка"):
        check_folder(str(file))
    assert scan_folder(tmp_path / "..") is not None


def test_scanner_dates_are_normalised():
    from app.analysis import _clean_date
    from app.registry import format_date

    assert _clean_date("2009:06:08 12:38: 5") == "2009-06-08 12:38:05"  # сканер пишет пробел вместо нуля
    assert _clean_date("2009:06:08  9: 5: 7") == "2009-06-08 09:05:07"
    assert _clean_date(b"2019:05:17 10:30:00\x00") == "2019-05-17 10:30:00"
    assert _clean_date("2021:11:03") == "2021-11-03"
    assert _clean_date("0000:00:00 00:00:00") == "" and _clean_date(None) == ""
    assert format_date(_clean_date("2009:06:08 12:38: 5")) == "08.06.2009 12:38:05"
    assert sorted([_clean_date("2009:06:08 12:38:55"), _clean_date("2009:06:08 12:38: 5")])[0].endswith(":05")


def test_best_copy_does_not_recommend_excluded():
    from app.duplicates import best_copy

    sharp = {"id": 1, "status": "ok", "category": 1, "width": 100, "height": 100, "sharpness": 50,
             "selection": "excluded"}
    soft = {**sharp, "id": 2, "sharpness": 40, "selection": "none"}
    assert best_copy([{**sharp, "selection": "none"}, soft]) == 1
    assert best_copy([sharp, soft]) == 2
    assert best_copy([sharp, {**soft, "selection": "excluded"}]) == 1  # исключены все — подсказка прежняя


def test_review_fixes(tmp_path):
    from app.analysis import _clean

    # автор в Windows-1251, прочитанный как latin-1, восстанавливается; UTF-8 и латиница не ломаются
    assert _clean("Иванов".encode("cp1251").decode("latin-1")) == "Иванов"
    assert _clean("Иванов".encode("utf-8").decode("latin-1")) == "Иванов"
    assert _clean("Müller") == "Müller" and _clean("John Smith") == "John Smith"

    # сбой чтения исходного файла не удаляет уже существующий файл с целевым именем
    target = tmp_path / "F1_001.jpg"
    target.write_bytes(b"keep me")
    with pytest.raises(FileNotFoundError):
        rename.copy_verified(tmp_path / "missing.jpg", target, None)
    assert target.read_bytes() == b"keep me"
