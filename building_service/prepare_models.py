"""Download and verify both author checkpoints."""

import hashlib
import os
from pathlib import Path
import shutil
import struct
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen
import zlib

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env", encoding="utf-8-sig")
PIX2POLY_ARCHIVE = (
    "https://drive.usercontent.google.com/download"
    "?id=1oEs2n81nMAzdY4G9bdrji13pOKk6MOET&export=download&authuser=0&confirm=t"
)
RS3DA_URL = ("https://huggingface.co/JTRNEO/RS3DAda/resolve/"
             "c69bc2c6eb5839c5748dc4476df2d7e8cb52cc96/RS3DAda_vitl_DPT_height.pth")


def public_file(url, *, start=None, end=None):
    headers = {"User-Agent": "city-building-service"}
    if start is not None:
        headers["Range"] = f"bytes={start}-{end}"
    response = urlopen(Request(url, headers=headers), timeout=60)
    if start is not None and (response.status != 206 or
                              not response.headers.get("Content-Range", "").startswith(f"bytes {start}-{end}/")):
        response.close()
        raise OSError("Pix2Poly 权重服务器未返回请求的文件区间")
    return response


def fetch_pix2poly(output):
    # Stored location of the WHU checkpoint in the authors' published runs_share.zip.
    offset, compressed_size = 701172865, 348493407
    with public_file(PIX2POLY_ARCHIVE, start=offset, end=offset + 29) as response:
        header = response.read(30)
    if not header.startswith(b"PK\x03\x04") or len(header) != 30:
        raise ValueError("Pix2Poly 公开归档已更改，请核对 WHU 权重入口")
    name_size, extra_size = struct.unpack_from("<HH", header, 26)
    first = offset + 30 + name_size + extra_size
    unpacker = zlib.decompressobj(-15)
    with public_file(PIX2POLY_ARCHIVE, start=first, end=first + compressed_size - 1) as response:
        for chunk in iter(lambda: response.read(1024 * 1024), b""):
            output.write(unpacker.decompress(chunk))
        output.write(unpacker.flush())
    if not unpacker.eof:
        raise OSError("Pix2Poly 权重传输不完整")


def fetch_rs3da(output):
    with public_file(RS3DA_URL) as response:
        shutil.copyfileobj(response, output, length=1024 * 1024)


def verified(path, checksum):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest() == checksum


def prepare(root):
    root.mkdir(parents=True, exist_ok=True)
    checkpoints = (
        ("pix2poly-whu-epoch_499.pth", "2c93c2761e735c3af5662dd528114909755cea2d096de766bf781e4bc3f91668", fetch_pix2poly),
        ("RS3DAda_vitl_DPT_height.pth", "6c1c6843c3583604227896583acfee621dd841cbadd49c023d3d32bcc4b3565b", fetch_rs3da),
    )
    for name, checksum, fetch in checkpoints:
        destination = root / name
        if not destination.is_file() or not verified(destination, checksum):
            with TemporaryDirectory(dir=root) as work:
                source = Path(work) / name
                with source.open("wb") as output:
                    fetch(output)
                if not verified(source, checksum):
                    raise ValueError(f"权重校验失败 {name}")
                source.replace(destination)
        print(f"{name} SHA-256 已校验", flush=True)


if __name__ == "__main__":
    prepare(ROOT / os.environ.get("BUILDING_MODEL_DIR", "models"))
