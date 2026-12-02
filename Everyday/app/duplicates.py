"""Поиск дубликатов: точные (SHA-256) и визуально похожие (dHash 64 бит + union-find)."""
from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np
from PIL import Image


def sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            block = fh.read(chunk)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def dhash(gray: Image.Image) -> str:
    """Разностный хэш: картинка сжимается до 9×8, каждый бит — «правый сосед светлее левого»."""
    small = np.asarray(gray.convert("L").resize((9, 8), Image.Resampling.LANCZOS), dtype=np.int16)
    bits = (small[:, 1:] > small[:, :-1]).flatten()
    value = 0
    for bit in bits:
        value = (value << 1) | int(bit)
    return f"{value:016x}"


def signature(gray: Image.Image) -> str:
    """Уменьшенная копия 16×16 (256 значений яркости) для сверки участков двух снимков."""
    small = gray.convert("L").resize((16, 16), Image.Resampling.BOX)
    return small.tobytes().hex()


def parts_match(a: dict, b: dict) -> float:
    """Доля совпавших участков двух снимков (0–1). Оборванная серая часть кадра не учитывается.

    Нужна для пар, где часть кадра испорчена (блик, обрыв): остальная картинка совпадает,
    хотя dHash из-за дефекта расходится сильнее обычного.
    """
    if not a.get("sig") or not b.get("sig"):
        return 0.0
    rows = 16 - max(int(np.ceil(16 * (a.get("lost_share") or 0.0))),
                    int(np.ceil(16 * (b.get("lost_share") or 0.0))))
    if rows < 6:
        return 0.0
    first = np.frombuffer(bytes.fromhex(a["sig"]), dtype=np.uint8).astype(np.int16).reshape(16, 16)
    second = np.frombuffer(bytes.fromhex(b["sig"]), dtype=np.uint8).astype(np.int16).reshape(16, 16)
    return float((np.abs(first[:rows] - second[:rows]) < 10).mean())


def hamming(a: str, b: str) -> int:
    return (int(a, 16) ^ int(b, 16)).bit_count()


class UnionFind:
    def __init__(self, items):
        self.parent = {item: item for item in items}

    def find(self, item):
        root = item
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[item] != root:
            self.parent[item], item = root, self.parent[item]
        return root

    def union(self, a, b) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[max(ra, rb)] = min(ra, rb)


def group_exact(files: list[dict]) -> list[list[int]]:
    """Группы файлов с одинаковым содержимым (SHA-256), независимо от имени."""
    by_hash: dict[str, list[int]] = {}
    for f in files:
        if f.get("sha256"):
            by_hash.setdefault(f["sha256"], []).append(f["id"])
    return sorted((sorted(ids) for ids in by_hash.values() if len(ids) > 1), key=lambda g: g[0])


def group_similar(files: list[dict], max_distance: int, extra: int = 8,
                  min_match: float = 0.5) -> list[list[int]]:
    """Группы визуально похожих снимков: расстояние Хэмминга между dHash не больше порога.

    Пары чуть дальше порога (до порог + extra) тоже объединяются, если у них совпадает
    не меньше половины участков кадра (parts_match) — так находятся копии с бликом или обрывом.

    Группа, где все файлы побайтно одинаковы, сюда не попадает — это точные дубликаты.
    """
    items = [f for f in files if f.get("status") == "ok" and f.get("dhash")]
    if len(items) < 2:
        return []
    ids = [f["id"] for f in items]
    hashes = np.array([int(f["dhash"], 16) for f in items], dtype=np.uint64)
    brightness = np.array([f.get("brightness") or 0.0 for f in items], dtype=np.float32)
    flat = np.array([(f.get("contrast") or 0.0) < 12.0 for f in items], dtype=bool)
    uf = UnionFind(ids)
    for i in range(len(items) - 1):
        xor = hashes[i + 1:] ^ hashes[i]
        dist = np.unpackbits(xor.view(np.uint8).reshape(-1, 8), axis=1).sum(axis=1)
        close = dist <= max_distance
        # У почти однотонных кадров хэш случаен или пуст: требуем ещё и близкую яркость.
        weak = flat[i + 1:] | flat[i]
        close &= ~weak | (np.abs(brightness[i + 1:] - brightness[i]) <= 12.0)
        for j in np.nonzero(close)[0]:
            uf.union(ids[i], ids[i + 1 + int(j)])
        if extra > 0:
            for j in np.nonzero((dist > max_distance) & (dist <= max_distance + extra) & ~weak)[0]:
                other = items[i + 1 + int(j)]
                if parts_match(items[i], other) >= min_match:
                    uf.union(ids[i], other["id"])
    groups: dict[int, list[int]] = {}
    for fid in ids:
        groups.setdefault(uf.find(fid), []).append(fid)
    sha = {f["id"]: f.get("sha256") for f in items}
    result = [sorted(g) for g in groups.values() if len(g) > 1 and len({sha[i] for i in g}) > 1]
    return sorted(result, key=lambda g: g[0])


def best_copy(members: list[dict]) -> int | None:
    """Подсказка: лучший экземпляр — без технических замечаний, затем с наибольшим разрешением,
    при равенстве — самый резкий. Это только рекомендация, выбирает пользователь."""
    ok = [m for m in members if m.get("status") == "ok"]
    if not ok:
        return None
    # Экземпляр, который пользователь уже исключил, не советуем, пока есть другие.
    ok = [m for m in ok if m.get("selection") != "excluded"] or ok
    return max(ok, key=lambda m: (-(m.get("category") or 3),
                                  (m.get("width") or 0) * (m.get("height") or 0),
                                  m.get("sharpness") or 0.0, -m["id"]))["id"]
