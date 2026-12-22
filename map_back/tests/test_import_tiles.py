import json
import os
import subprocess
import sys
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from app.database import FILES_DIR, STORAGE_DIR, SessionLocal
from app.models import Asset, AssetVersion, Layer
from tools import import_tiles as cli


def manifest(uri="tile.glb", x=0):
    return json.dumps({"asset": {"version": "1.1"}, "geometricError": 10,
                       "root": {"boundingVolume": {"sphere": [0, 0, 0, 5]},
                                "transform": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 6378137, x, 0, 1],
                                "geometricError": 0, "content": {"uri": uri}}})


def archive(folder, name, files):
    path = folder / name
    with ZipFile(path, "w") as bundle:
        for key, value in files.items():
            bundle.writestr(key, value)
    return path


@pytest.mark.parametrize("delete_source", [False, True])
def test_volumes_publish_and_reject_repeat(client, tmp_path, delete_source):
    data = b"tile" * 20000
    path = archive(tmp_path, "model.zip", {"model/tileset.json": manifest(), "model/tile.glb": data})
    raw = path.read_bytes()
    path.unlink()
    for i, part in enumerate([raw[:17000], raw[17000:-10], raw[-10:]], 1):
        (tmp_path / f"model.zip.{i:03}").write_bytes(part)
    args = [str(tmp_path), "--name", "区域"]
    if delete_source:
        args.append("--delete-source")
    assert cli.main(args) == 0
    with SessionLocal() as session:
        layer = session.query(Layer).filter_by(name="区域").one()
        asset = session.get(Asset, layer.asset_id)
        version = session.get(AssetVersion, (asset.id, layer.asset_version))
        assert layer.url == asset.entry_url == version.entry_url == f"/data-files/{asset.id}/model/tileset.json"
        assert asset.file_count == version.file_count == 2
        assert client.get(layer.url).json() == json.loads(manifest())
        assert client.get(layer.url.replace("tileset.json", "tile.glb")).content == data
    assert len(list(tmp_path.iterdir())) == (0 if delete_source else 3)
    archive(tmp_path, "again.zip", {"tileset.json": manifest(), "tile.glb": data})
    with pytest.raises(ValueError, match="同名"):
        cli.import_tiles(tmp_path, "区域", "restore", delete_source=True)
    assert (tmp_path / "again.zip").exists()


def test_restore_duplicates_and_overlap(client, tmp_path, capsys):
    archive(tmp_path, "a.zip", {"tileset.json": manifest(), "tile.glb": b"x"})
    archive(tmp_path, "b.zip", {"tileset.json": manifest(), "other.glb": b"y"})
    with pytest.raises(ValueError, match="--mode"):
        cli.import_tiles(tmp_path, "A")
    layer = cli.import_tiles(tmp_path, "A", "restore")
    assert client.get(layer.url).json() == json.loads(manifest())
    assert "跳过" in capsys.readouterr().out
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a.zip", "b.zip"]
    archive(tmp_path, "c.zip", {"tileset.json": manifest(x=100)})
    layer = cli.import_tiles(tmp_path, "B", "restore")
    children = client.get(layer.url).json()["root"]["children"]
    assert [child["content"]["uri"] for child in children] == ["root-1.json", "root-3.json"]
    assert "重复引用" in capsys.readouterr().out


def test_combine(client, tmp_path):
    for i in (1, 2):
        archive(tmp_path, f"{i}.zip", {"tileset.json": manifest(x=i * 100), "tile.glb": bytes([i])})
    layer = cli.import_tiles(tmp_path, "AB", "combine")
    root = client.get(layer.url).json()["root"]
    for i, child in enumerate(root["children"], 1):
        url = layer.url.replace("tileset.json", child["content"]["uri"])
        assert client.get(url).json() == json.loads(manifest(x=i * 100))
        assert client.get(url.replace("tileset.json", "tile.glb")).content == bytes([i])
        assert "transform" not in child
        assert child["boundingVolume"]["box"][:3] == [6378137, i * 100, 0]
    assert root["boundingVolume"]["box"] == [6378137, 150, 0, 5, 0, 0, 0, 55, 0, 0, 0, 5]


def test_command_from_tools(client, tmp_path):
    archive(tmp_path, "test.zip", {"tileset.json": manifest(), "tile.glb": b"data"})
    result = subprocess.run(
        [sys.executable, cli.__file__, str(tmp_path), "--name", "命令行"],
        cwd=tmp_path, capture_output=True, text=True, encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8",
             "MAP_DATABASE_URL": f"sqlite:///{(FILES_DIR.parent / 'catalog.db').as_posix()}"})
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "test.zip").is_file()
    assert "命令行" in result.stdout
    with SessionLocal() as session:
        assert session.query(Layer).filter_by(name="命令行").one().url in result.stdout


def test_region_and_box():
    docs = [json.loads(manifest()), json.loads(manifest())]
    docs[0]["root"]["boundingVolume"] = {"region": [0, 0, .001, .001, 0, 10]}
    docs[1]["root"]["boundingVolume"] = {"box": [0, 0, 0, 1, 0, 0, 0, 2, 0, 0, 0, 3]}
    total, children = cli.volumes(docs)
    assert 6378100 < children[0]["box"][0] < 6378200
    assert children[1]["box"][:3] == [6378137, 0, 0]
    assert total["box"][7] > 3000


def test_preflight_and_rollback(client, tmp_path, monkeypatch, capsys):
    before = set(FILES_DIR.iterdir())
    source = archive(tmp_path, "a.zip", {"tileset.json": manifest(), "tile.glb": b"x"})
    second = archive(tmp_path, "b.zip", {"tile.glb": b"y"})
    with pytest.raises(ValueError, match="重复"):
        cli.import_tiles(tmp_path, "X", "restore")
    second.rename(tmp_path / "b.zip.002")
    with pytest.raises(ValueError, match="缺少分卷"):
        cli.import_tiles(tmp_path, "X", "restore")
    (tmp_path / "b.zip.002").unlink()
    with monkeypatch.context() as patch:
        patch.setattr(cli.shutil, "disk_usage", lambda _: SimpleNamespace(free=1))
        with pytest.raises(ValueError, match="空间不足"):
            cli.import_tiles(tmp_path, "X")
    with monkeypatch.context() as patch:
        def no_space(*args):
            raise OSError("no space")
        patch.setattr(cli.shutil, "copyfileobj", no_space)
        with pytest.raises(OSError, match="no space"):
            cli.import_tiles(tmp_path, "X")

    def fail(*args, **kwargs):
        raise RuntimeError("rollback")
    monkeypatch.setattr(cli.layers, "enqueue", fail)
    with pytest.raises(RuntimeError, match="rollback"):
        cli.import_tiles(tmp_path, "X")
    assert set(FILES_DIR.iterdir()) == before
    assert source.exists()
    recovery = capsys.readouterr().err
    assert any(str(file.parent) in recovery and file.read_bytes() == b"x"
               for file in (STORAGE_DIR / "recovery").glob("*/tile.glb"))
    with SessionLocal() as session:
        assert not session.query(Asset).filter_by(name="X").first()
        assert not session.query(Layer).filter_by(name="X").first()


def test_release_before_next_package(client, tmp_path, monkeypatch):
    first = archive(tmp_path, "a.zip", {"tileset.json": manifest()})
    second = archive(tmp_path, "b.zip", {"tile.glb": b"x"})
    checks = []

    def disk_usage(path):
        checks.append(first.exists())
        return SimpleNamespace(free=4096)

    monkeypatch.setattr(cli.shutil, "disk_usage", disk_usage)
    cli.import_tiles(tmp_path, "分批", "restore", delete_source=True)
    assert checks == [True, False]
    assert not first.exists() and not second.exists()


def test_bad_second_package_retains_first(client, tmp_path, capsys):
    first = archive(tmp_path, "a.zip", {"tileset.json": manifest()})
    bad = archive(tmp_path, "b.zip", {"tile.glb": b"BAD-DATA"})
    raw = bad.read_bytes().replace(b"BAD-DATA", b"BAD-CRC!")
    bad.unlink()
    parts = [tmp_path / f"b.zip.{i:03}" for i in (1, 2)]
    parts[0].write_bytes(raw[:40])
    parts[1].write_bytes(raw[40:])
    last = archive(tmp_path, "c.zip", {"last.glb": b"end"})
    with pytest.raises(cli.BadZipFile):
        cli.import_tiles(tmp_path, "坏包", "restore", delete_source=True)
    assert not first.exists() and last.exists() and all(p.exists() for p in parts)
    recovery = capsys.readouterr().err
    assert any(str(file.parent) in recovery and file.read_text() == manifest()
               for file in (STORAGE_DIR / "recovery").glob("*/tileset.json"))
    assert not any(str(file.parent) in recovery for file in (STORAGE_DIR / "recovery").glob("*/tile.glb"))
