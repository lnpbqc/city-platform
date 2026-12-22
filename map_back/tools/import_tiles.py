"""从服务器目录导入一个 3D Tiles 图层。

在 map_back 下使用已配置并完成数据库迁移的后端环境执行：
  uv run --no-sync python tools/import_tiles.py /data/model --name 广州白模
  uv run --no-sync python tools/import_tiles.py /data/parts --name 广州白模 --mode restore
  uv run --no-sync python tools/import_tiles.py /data/areas --name 广州白模 --mode combine

每次只处理指定目录直属的 ZIP 和 .zip.001 等连续分卷。源文件保留。
"""
import argparse
from bisect import bisect_right
from contextlib import ExitStack
import io
import json
import math
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import sys
from tempfile import TemporaryDirectory
from urllib.parse import quote, unquote, urlsplit
from uuid import uuid4
from zipfile import BadZipFile, ZipFile

from fastapi import HTTPException
from sqlalchemy.exc import SQLAlchemyError

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.database import FILES_DIR, STORAGE_DIR, SessionLocal
from app.models import Layer
from app.schemas.layers import LayerInput
from app.services import layers
from app.services.asset_metadata import _IDENTITY, build_metadata
from app.services.assets import inventory_directory, lock_catalog
from app.services.tiles_calibration_geometry import _affine, _rewrite_volume
from app.services.uploads import FILE_LIMIT, read_json


def zip_member_path(item):
    path = PurePosixPath(item.filename)
    if (not path.parts or path.is_absolute() or ".." in path.parts or ":" in item.filename
            or "\\" in item.orig_filename or "\x00" in item.orig_filename
            or stat.S_ISLNK(item.external_attr >> 16) or item.flag_bits & 1):
        raise ValueError(f"不支持的 ZIP 条目：{item.orig_filename}")
    return path


def read_tileset(path):
    doc = read_json(path)
    if (not isinstance(doc, dict) or not isinstance(doc.get("asset"), dict)
            or doc["asset"].get("version") not in ("1.0", "1.1")
            or not isinstance(doc.get("root"), dict)
            or not isinstance(doc["root"].get("boundingVolume"), dict)):
        raise ValueError(f"无效的 3D Tiles 入口：{path}")
    return doc


class Volumes(io.RawIOBase):
    """Expose numbered byte slices as one seekable ZIP without a second disk copy."""

    def __init__(self, paths):
        self.paths = paths
        self.offsets = [0]
        for path in paths:
            size = path.stat().st_size
            if not size:
                raise ValueError(f"空分卷：{path.name}")
            self.offsets.append(self.offsets[-1] + size)
        self.position = 0
        self.stream = None
        self.index = -1

    def readable(self):
        return True

    def seekable(self):
        return True

    def seek(self, offset, whence=0):
        position = (0, self.position, self.offsets[-1])[whence] + offset
        if position < 0:
            raise OSError("分卷读取位置无效")
        self.position = position
        return position

    def readinto(self, buffer):
        i = bisect_right(self.offsets, self.position) - 1
        if i >= len(self.paths):
            return 0
        if i != self.index:
            if self.stream:
                self.stream.close()
            self.stream = self.paths[i].open("rb")
            self.index = i
        self.stream.seek(self.position - self.offsets[i])
        n = self.stream.readinto(buffer)
        if not n:
            raise OSError(f"分卷不完整：{self.paths[i].name}")
        self.position += n
        return n

    def close(self):
        if self.stream:
            self.stream.close()
        super().close()


def archives(folder):
    groups = {}
    for path in sorted(folder.iterdir()):
        match = re.fullmatch(r"(.+\.zip)(?:\.(\d{3,}))?", path.name, re.I)
        if not match or not path.is_file():
            continue
        if path.is_symlink():
            raise ValueError(f"不接受符号链接：{path}")
        name, number = match.groups()
        parts = groups.setdefault(name, {})
        index = int(number) if number else 0
        if index in parts or (number and not index):
            raise ValueError(f"分卷编号无效：{path.name}")
        parts[index] = path
    if not groups:
        raise ValueError("目录中没有 ZIP 或 .zip.001 分卷")
    for name, parts in groups.items():
        if 0 in parts and len(parts) > 1:
            raise ValueError(f"{name} 与同名分卷同时存在")
        if 0 not in parts:
            for expected, actual in enumerate(sorted(parts), 1):
                if actual != expected:
                    raise ValueError(f"缺少分卷 {name}.{expected:03d}")
    return groups


def extract(groups, mode, destination):
    entries = {}
    directories = set()
    needed = count = 0
    with ExitStack() as stack:
        for i, (name, parts) in enumerate(groups.items(), 1):
            source = parts.get(0)
            if source is None:
                source = stack.enter_context(io.BufferedReader(Volumes([parts[k] for k in sorted(parts)])))
            bundle = stack.enter_context(ZipFile(source))
            count += len(bundle.filelist)
            if count > FILE_LIMIT:
                raise ValueError(f"ZIP 条目数超过 {FILE_LIMIT}")
            prefix = PurePosixPath("parts", str(i)) if mode == "combine" else PurePosixPath()
            seen = set()
            for item in bundle.filelist:
                path = prefix / zip_member_path(item)
                key = str(path).casefold()
                if item.is_dir():
                    directories.add(key)
                    continue
                if key in seen:
                    raise ValueError(f"{name} 内重复文件：{path}")
                seen.add(key)
                directories.update(str(parent).casefold() for parent in path.parents)
                entries.setdefault(key, []).append((path, name, bundle, item))
                needed += ((item.file_size + 4095) // 4096) * 4096
        if not entries:
            raise ValueError("压缩包内没有文件")
        top = {key.split('/')[0] for key in entries}
        root = "tileset.json"
        if root not in entries and len(top) == 1:
            root = next(iter(top)) + "/tileset.json"
        for key, records in entries.items():
            if key in directories or (len(records) > 1 and key != root):
                raise ValueError(f"重复文件路径或目录冲突：{key}")
        free = shutil.disk_usage(destination).free
        print(f"预计解压占用 {needed:,} 字节，可用 {free:,} 字节")
        if needed > free:
            raise ValueError("storage 磁盘空间不足")

        roots = []
        for key, records in entries.items():
            for index, (path, name, bundle, item) in enumerate(records, 1):
                target = destination / path
                if len(records) > 1:
                    target = target.with_name(f"root-{index}.json")
                    if target.relative_to(destination).as_posix().casefold() in entries:
                        raise ValueError(f"生成入口与已有文件冲突：{target.name}")
                target.parent.mkdir(parents=True, exist_ok=True)
                with bundle.open(item) as src, target.open("xb") as out:
                    shutil.copyfileobj(src, out, 1024 ** 2)
                if key == root:
                    roots.append((target, name))
    if mode == "combine":
        return [find_entry(destination / "parts" / str(i)) for i in range(1, len(groups) + 1)]
    if len(roots) <= 1:
        return [find_entry(destination)]
    unique = []
    documents = []
    for path, name in roots:
        doc = read_tileset(path)
        if doc in documents:
            print(f"[提示] 跳过 {name} 中相同的根 tileset.json")
            path.unlink()
        else:
            print(f"[提示] 保留 {name} 的入口 {path.name}")
            documents.append(doc)
            unique.append(path)
    if len(unique) == 1:
        unique[0] = unique[0].rename(unique[0].with_name("tileset.json"))
    return unique


def find_entry(folder):
    entry = folder / "tileset.json"
    if not entry.is_file():
        children = list(folder.iterdir())
        if len(children) == 1 and children[0].is_dir():
            entry = children[0] / "tileset.json"
    if not entry.is_file():
        raise ValueError(f"{folder.name} 根目录或唯一顶层目录缺少 tileset.json")
    read_tileset(entry)
    return entry


def check_references(folder, roots, output):
    owners = {}
    for entry in roots:
        visited = set()

        def visit(path, ancestors):
            if path in ancestors or path == output:
                raise ValueError(f"入口循环引用：{path}")
            if path in visited:
                return
            visited.add(path)
            pending = [read_tileset(path)["root"]]
            while pending:
                tile = pending.pop()
                pending.extend(tile.get("children", []))
                for content in [tile.get("content", {}), *tile.get("contents", [])]:
                    uri = content.get("uri") or content.get("url")
                    if not uri:
                        continue
                    parts = urlsplit(uri)
                    if parts.scheme or parts.netloc or "{" in uri:
                        continue
                    file = (path.parent / unquote(parts.path)).resolve()
                    if not file.is_relative_to(folder):
                        raise ValueError(f"瓦片引用越界：{uri}")
                    if file == output or file in ancestors or file == path:
                        raise ValueError(f"入口循环引用：{uri}")
                    if not file.is_file():
                        raise ValueError(f"{path.name} 引用缺失文件：{uri}")
                    owner = owners.setdefault(file, entry)
                    if owner != entry:
                        print(f"[警告] {owner.relative_to(folder)} 与 {entry.relative_to(folder)} "
                              f"重复引用 {file.relative_to(folder)}，继续合并")
                    if file.suffix.lower() == ".json":
                        visit(file, ancestors | {path})

        visit(entry, set())


def volumes(documents):
    # External tilesets keep their transforms. Wrapper volumes must be in world coordinates.
    boxes = []
    for doc in documents:
        root = doc["root"]
        matrix = _affine(root.get("transform", _IDENTITY))
        volume = root["boundingVolume"].copy()
        if "region" in volume:
            matrix = _IDENTITY  # Geographic regions already use world coordinates.
        _rewrite_volume(volume, matrix)
        shape = volume.get("box") or volume["sphere"]
        limits = []
        for i in range(3):
            row = matrix[i:12:4]
            center = matrix[12 + i] + math.sumprod(row, shape[:3])
            if "sphere" in volume:
                radius = shape[3] * math.hypot(*row)
            else:
                radius = sum(abs(math.sumprod(row, shape[j:j + 3])) for j in (3, 6, 9))
            limits.append((center - radius, center + radius))
        boxes.append(limits)

    def box(limits):
        center = [(lo + hi) / 2 for lo, hi in limits]
        x, y, z = [(hi - lo) / 2 for lo, hi in limits]
        return {"box": [*center, x, 0, 0, 0, y, 0, 0, 0, z]}

    union = [(min(lo for lo, hi in axis), max(hi for lo, hi in axis)) for axis in zip(*boxes)]
    return box(union), [box(item) for item in boxes]


def make_entry(folder, roots):
    output = folder / "tileset.json" if len(roots) > 1 else None
    check_references(folder, roots, output)
    if not output:
        return roots[0]
    documents = [read_tileset(path) for path in roots]
    total, children_bounds = volumes(documents)
    children = []
    for path, doc, volume in zip(roots, documents, children_bounds):
        error = doc.get("geometricError", doc["root"].get("geometricError", 0))
        if not isinstance(error, (float, int)) or error < 0:
            raise ValueError(f"无效 geometricError：{path}")
        children.append({"boundingVolume": volume, "geometricError": error,
                         "content": {"uri": quote(path.relative_to(folder).as_posix())}})
    error = max(1, *(child["geometricError"] for child in children))
    merged = {"asset": {"version": "1.1"}, "geometricError": error,
              "root": {"boundingVolume": total, "geometricError": error,
                       "refine": "REPLACE", "children": children}}
    with output.open("x", encoding="utf-8") as stream:
        json.dump(merged, stream, allow_nan=False)
    return output


def check_name(session, name):
    if session.query(Layer.id).filter(Layer.name == name).first():
        raise ValueError(f"已有同名图层：{name}")


def import_tiles(folder, name, mode=None):
    groups = archives(folder)
    if len(groups) > 1 and not mode:
        raise ValueError("多个 ZIP 必须指定 --mode restore 或 --mode combine")
    identity = str(uuid4())
    base_url = f"/data-files/{identity}/"
    body = LayerInput(name=name, type="3dtiles", url=base_url + "tileset.json")
    with SessionLocal() as session:
        check_name(session, body.name)
    temporary = STORAGE_DIR / "tmp"
    temporary.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=temporary, prefix=identity) as work:
        content = Path(work).resolve() / "content"
        content.mkdir()
        roots = extract(groups, mode, content)
        relative = make_entry(content, roots).relative_to(content).as_posix()
        body = LayerInput(name=body.name, type="3dtiles", url=base_url + relative)
        files = inventory_directory(content)
        metadata = build_metadata(content, files, relative, body.type)
        with SessionLocal() as session:
            lock_catalog(session)
            check_name(session, body.name)
            session.info["upload"] = True
            return layers._publish_asset(
                session, body, identity, content, FILES_DIR / identity,
                next(iter(groups)) if len(groups) == 1 else folder.name,
                body.type, "", None, lambda: None, files=metadata["files"], metadata=metadata)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path, help="存放 ZIP 或 ZIP 分卷的目录")
    parser.add_argument("--name", required=True, help="新图层名称")
    parser.add_argument("--mode", choices=["restore", "combine"],
                        help="restore 还原拆包目录，combine 合并完整瓦片集")
    args = parser.parse_args(argv)
    try:
        layer = import_tiles(args.folder, args.name, args.mode)
    except (ValueError, OSError, BadZipFile, RuntimeError, HTTPException, SQLAlchemyError, EOFError) as exc:
        print(f"[错误] {exc}", file=sys.stderr)
        return 1
    print(f"[成功] {layer.name} 图层 ID={layer.id} 入口={layer.url}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
