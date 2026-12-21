"""Download and verify both author checkpoints."""

import hashlib
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env", encoding="utf-8-sig")
SAMPOLYBUILD_URL = (
    "https://drive.usercontent.google.com/download"
    "?id=1VNyUl2CtV19NqxLhnE4LFw32VUvOD0J9&export=download&confirm=t"
)
RS3DA_URL = ("https://huggingface.co/JTRNEO/RS3DAda/resolve/"
             "c69bc2c6eb5839c5748dc4476df2d7e8cb52cc96/RS3DAda_vitl_DPT_height.pth")


def public_file(url):
    headers = {"User-Agent": "city-building-service"}
    return urlopen(Request(url, headers=headers), timeout=60)


def fetch_sampolybuild(output):
    with public_file(SAMPOLYBUILD_URL) as response:
        shutil.copyfileobj(response, output, length=1024 * 1024)


def fetch_rs3da(output):
    with public_file(RS3DA_URL) as response:
        shutil.copyfileobj(response, output, length=1024 * 1024)


def verified(path, checksum):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest() == checksum


def prepare(root):
    root.mkdir(parents=True, exist_ok=True)
    checkpoints = (
        ("sampolybuild-whumix.pth", "fe8c61c1e79cf013401878b1da062a8db8ebc171f6f7d4d38e61794b58e0b9b0", fetch_sampolybuild),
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
    (root / "pix2poly-whu-epoch_499.pth").unlink(missing_ok=True)


if __name__ == "__main__":
    prepare(ROOT / os.environ.get("BUILDING_MODEL_DIR", "models"))
