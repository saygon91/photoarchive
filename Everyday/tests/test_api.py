"""Проверка сервера настоящими HTTP-запросами: сервер поднимается на свободном порту 127.0.0.1."""
from __future__ import annotations

import json
import socket
from pathlib import Path
import threading
import time
import urllib.error
import urllib.request
import uuid

import pytest
import uvicorn

from conftest import tree_digest


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    from app import api, config, pipeline

    output = tmp_path_factory.mktemp("api_output")
    for module in (api, config, pipeline):
        module.OUTPUT_DIR = output
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    srv = uvicorn.Server(uvicorn.Config(api.app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            urllib.request.urlopen(base + "/api/health", timeout=1)
            break
        except OSError:
            time.sleep(0.05)
    yield base, output
    srv.should_exit = True
    thread.join(timeout=5)


def call(base: str, path: str, body=None, raw: bytes | None = None, headers: dict | None = None):
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    request = urllib.request.Request(base + path, data=data, method="POST" if data is not None else "GET")
    for key, value in (headers or ({"Content-Type": "application/json"} if body is not None else {})).items():
        request.add_header(key, value)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = response.read()
            kind = response.headers.get("Content-Type", "")
            return response.status, (json.loads(payload) if "json" in kind else payload)
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read() or b"{}")


def wait_done(base: str) -> None:
    for _ in range(400):
        status, progress = call(base, "/api/progress")
        if progress["stage"] in ("done", "error"):
            assert progress["stage"] == "done", progress
            return
        time.sleep(0.05)
    raise AssertionError("обработка не завершилась")


def test_page_and_assets_are_local(server):
    base, _ = server
    status, page = call(base, "/")
    assert status == 200 and "ФотоАрхив".encode() in page
    for asset in ("/static/app.js", "/static/lang.js", "/static/kz.js", "/static/en.js", "/static/styles.css"):
        status, body = call(base, asset)
        assert status == 200
        assert b"http://" not in body and b"https://" not in body  # ни CDN, ни внешних адресов


def test_input_errors_are_readable(server):
    base, _ = server
    assert call(base, "/api/files")[0] == 409
    status, data = call(base, "/api/scan", {"path": ""})
    assert status == 400 and "пустое" in data["detail"]
    status, data = call(base, "/api/scan", {"path": "/нет/такой/папки"})
    assert status == 400 and "не найдена" in data["detail"]


def test_abandoned_upload_does_not_block(server, tmp_path):
    base, _ = server
    assert call(base, "/api/upload/start", raw=b"")[0] == 200  # вкладку закрыли, загрузка не завершена
    status, data = call(base, "/api/scan", {"path": str(tmp_path)})
    assert status == 400 and "нет файлов" in data["detail"]  # не 409: новая работа не заблокирована
    assert call(base, "/api/upload/cancel", raw=b"")[0] == 200


def test_empty_folder(server, tmp_path):
    base, _ = server
    status, data = call(base, "/api/scan", {"path": str(tmp_path)})
    assert status == 400 and "нет файлов" in data["detail"]


def test_full_cycle_by_folder_path(server, samples):
    base, output = server
    before = tree_digest(samples)
    status, data = call(base, "/api/scan", {"path": str(samples)})
    assert status == 200 and data["total"] == 27
    wait_done(base)
    status, snap = call(base, "/api/files")
    assert snap["stats"]["total"] == 27 and snap["stats"]["errors"] == 3
    assert all("src_path" not in f and "sig" not in f for f in snap["files"])
    by_name = {f["name"]: f for f in snap["files"]}

    # превью: JPEG даже для TIFF
    tif = by_name["скан 14 (финал).tif"]
    for path in (f"/api/thumb/{tif['id']}", f"/api/preview/{tif['id']}"):
        status, body = call(base, path)
        assert status == 200 and body[:2] == b"\xff\xd8"
    assert call(base, f"/api/preview/{by_name['empty.png']['id']}")[0] == 404

    # пороги: неверные значения отклоняются, верные пересчитывают категории
    bad = {"thresholds": {"sharpness": {"warn": 10, "bad": 50}}}
    status, data = call(base, "/api/settings", bad)
    assert status == 400 and "порог дефекта" in data["detail"]
    status, data = call(base, "/api/settings", {"thresholds": {"sharpness": {"warn": 5000, "bad": 4000}}})
    assert status == 200 and data["stats"]["defects"] > snap["stats"]["defects"]
    status, data = call(base, "/api/settings", {"reset": True})
    assert data["stats"]["defects"] == snap["stats"]["defects"]

    # дубликаты: выбор экземпляра и отмена
    exact = next(g for g in snap["groups"] if g["kind"] == "exact")
    keep = exact["members"][1]
    status, data = call(base, "/api/groups/choose", {"kind": "exact", "number": exact["number"], "file_id": keep})
    chosen = {f["id"]: f["selection"] for f in data["files"]}
    assert chosen[keep] == "selected" and chosen[exact["members"][0]] == "excluded"
    status, data = call(base, "/api/undo", raw=b"")
    assert all(f["selection"] == "none" for f in data["files"])
    assert call(base, "/api/undo", raw=b"")[0] == 400

    # рекомендации принимаются только по команде и отменяются целиком
    status, data = call(base, "/api/groups/accept", raw=b"")
    assert status == 200 and data["groups_done"] >= 4 and data["manual_groups"] == 0
    assert all(f["category"] != 3 for f in data["files"] if f["selection"] == "selected")
    blik = next(f for f in data["files"] if f["name"] == "Photo_001_blik.jpg")
    cut = next(f for f in data["files"] if f["name"] == "obryv_DSC_0001.jpg")
    assert cut["selection"] == "excluded" and blik["selection"] in ("selected", "excluded")
    call(base, "/api/undo", raw=b"")

    # массовый и быстрый отбор не возвращают в подборку дубликаты, исключённые на шаге «Дубликаты»
    other = exact["members"][0]
    call(base, "/api/groups/choose", {"kind": "exact", "number": exact["number"], "file_id": keep})
    status, data = call(base, "/api/selection", {"ids": [other, keep], "action": "select", "keep_excluded": True})
    assert status == 200 and data["skipped"] == 1
    assert {f["id"]: f["selection"] for f in data["files"]}[other] == "excluded"
    status, data = call(base, "/api/selection", {"ids": [other], "action": "select", "keep_excluded": True})
    assert status == 400 and "уже исключили" in data["detail"]
    status, data = call(base, "/api/selection/preset", raw=b"")
    assert status == 200 and data["changed"] > 0 and data["kept_excluded"] == 1 and data["left_in_groups"] > 0
    after = {f["id"]: f for f in data["files"]}
    assert after[other]["selection"] == "excluded" and after[keep]["selection"] == "selected"
    for f in data["files"]:
        if f["selection"] == "selected" and f["id"] != keep:
            assert f["category"] == 1 and not f["exact_group"] and not f["similar_group"], f["name"]
    best = {g["label"]: g["best"] for g in data["groups"]}
    assert other not in best.values()  # исключённый экземпляр не рекомендуется
    call(base, "/api/undo", raw=b"")
    status, data = call(base, "/api/undo", raw=b"")
    assert all(f["selection"] == "none" for f in data["files"])

    # отбор и переименование
    assert call(base, "/api/rename/preview", {"template": "A_{n:03}", "start": 1})[0] == 400  # подборка пуста
    ids = [by_name[n]["id"] for n in ("IMG_1025.jpg", "Photo_001.png", "really_png.jpg")]
    assert call(base, "/api/selection", {"ids": [[1, 2], "x", None], "action": "select"})[0] == 400
    status, data = call(base, "/api/selection", {"ids": ids + [by_name["empty.png"]["id"]], "action": "select"})
    assert status == 200 and data["changed"] == 3  # файл с ошибкой в подборку не попадает
    status, data = call(base, "/api/rename/preview", {"template": "без номера", "start": 1})
    assert status == 400 and "{n:03}" in data["detail"]
    status, data = call(base, "/api/rename/preview", {"template": "F708_OP1_D25_{n:03}", "start": "x"})
    assert status == 400 and "целым числом" in data["detail"]
    payload = {"template": "F708_OP1_D25_{n:03}", "start": 1}
    status, data = call(base, "/api/rename/preview", payload)
    assert [p["new_name"] for p in data["plan"]] == ["F708_OP1_D25_001.jpg", "F708_OP1_D25_002.png",
                                                     "F708_OP1_D25_003.png"]
    assert call(base, "/api/rename/execute", payload)[0] == 400  # без подтверждения нельзя
    status, data = call(base, "/api/rename/execute", {**payload, "confirm": True})
    assert status == 200 and data["result"]["copied"] == 3 and not data["result"]["errors"]
    status, data = call(base, "/api/rename/execute", {**payload, "confirm": True})
    assert status == 400 and "уже есть файлы" in data["detail"]

    # сведения о партии: подставляются только там, где в файле данных нет
    status, data = call(base, "/api/batch", {"authors": "  Фотослужба   архива ", "shot_date": "17.05.1989",
                                             "event": "Митинг"})
    assert status == 200 and data["batch"]["authors"] == "Фотослужба архива"
    assert call(base, "/api/batch", {"authors": "я" * 301})[0] == 400

    # реестр
    status, reg = call(base, "/api/registry", raw=b"")
    assert status == 200 and reg["rows"] == 27
    import csv as _csv
    rows = list(_csv.reader(call(base, f"/api/download/{reg['csv']}")[1].decode("utf-8-sig").splitlines(), delimiter=";"))
    by_file = {r[1]: r for r in rows[1:]}
    assert by_file["IMG_1025.jpg"][3] == "Иванов И. И." and by_file["IMG_1025.jpg"][4].startswith("17.05.2019")
    assert by_file["Photo_001.png"][3] == "Фотослужба архива" and by_file["Photo_001.png"][4] == "17.05.1989"
    assert by_file["empty.png"][15] == "Митинг"
    status, body = call(base, f"/api/download/{reg['csv']}")
    assert status == 200 and body.startswith(b"\xef\xbb\xbf") and b"F708_OP1_D25_001.jpg" in body
    assert call(base, "/api/download/session.db")[0] == 404
    session = Path(snap["session"]["folder"])  # папка именно этой сессии: в output есть и другие
    assert sorted(p.name for p in (session / "renamed").iterdir()) == [
        "F708_OP1_D25_001.jpg", "F708_OP1_D25_002.png", "F708_OP1_D25_003.png"]
    assert tree_digest(samples) == before  # исходная папка не изменилась


def test_upload_from_browser(server, samples):
    base, output = server
    assert call(base, "/api/upload/start", raw=b"")[0] == 200
    boundary = uuid.uuid4().hex
    parts = []
    for rel in ("IMG_1025.jpg", "копии/KOPIYA_bez_nazvaniya.jpg", "broken_truncated.jpg", "../../evil.jpg"):
        source = samples / rel if "evil" not in rel else samples / "small_320.jpg"
        name = rel.split("/")[-1]
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="paths"\r\n\r\nМоя папка/{rel}\r\n'.encode())
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="files"; filename="{name}"\r\n'
                     f"Content-Type: application/octet-stream\r\n\r\n".encode() + source.read_bytes() + b"\r\n")
    raw = b"".join(parts) + f"--{boundary}--\r\n".encode()
    status, data = call(base, "/api/upload/files", raw=raw,
                        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    assert status == 200 and data["saved"] == 4
    status, data = call(base, "/api/upload/finish", raw=b"")
    assert status == 200 and data["total"] == 4
    wait_done(base)
    status, snap = call(base, "/api/files")
    assert snap["stats"]["total"] == 4 and snap["stats"]["errors"] == 1 and snap["stats"]["exact_groups"] == 1
    session = sorted(output.iterdir())[-1]
    assert (session / "input" / "Моя папка" / "копии" / "KOPIYA_bez_nazvaniya.jpg").is_file()
    assert (session / "input" / "Моя папка" / "evil.jpg").is_file()  # «..» из пути убраны
    assert not (output.parent / "evil.jpg").exists()


def test_demo_set_in_one_click(server, tmp_path):
    from app import api

    base, _ = server
    api.SAMPLES_DIR = tmp_path / "samples"
    status, data = call(base, "/api/demo", raw=b"")
    assert status == 200 and data["total"] == 27
    wait_done(base)
    status, snap = call(base, "/api/files")
    assert snap["stats"]["total"] == 27 and snap["stats"]["errors"] == 3
    assert snap["session"]["elapsed"] is not None
    stamp = (api.SAMPLES_DIR / "IMG_1025.jpg").stat().st_mtime_ns
    assert call(base, "/api/demo", raw=b"")[0] == 200  # повторный запуск берёт готовый набор, не пересоздаёт
    wait_done(base)
    assert (api.SAMPLES_DIR / "IMG_1025.jpg").stat().st_mtime_ns == stamp
