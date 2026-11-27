"""Fetch the pinned public FasterSeg checkpoint and verify its SHA-256."""
import argparse
import hashlib
import json
import urllib.parse
import urllib.request
from pathlib import Path

FILES = {
    'arch_1.pt': ('12oDzi-sDnD_Y4CBONei_g2SZBMZ6cx-2', '8e8a78306fb6e9852a11f504ea13511e6c94611dc174f8e3c8c5d49580a444bd'),
    'weights1.pt': ('1BgCu1Rz2PvTPJzI_J97hNkr4HvlvI-pE', '7fc946103594e37da51cb8be87623acb0875059c979730564c5ea7da13507b39'),
}


def download(destination):
    destination.mkdir(parents=True, exist_ok=True)
    manifest = {'upstream_commit': '8b301688b870f0eb8a5b93337ca3bc90a28734c4', 'files': {}}
    for name, (identity, expected) in FILES.items():
        path = destination / name
        if not path.exists() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            url = 'https://drive.usercontent.google.com/download?' + urllib.parse.urlencode({'id': identity, 'export': 'download', 'confirm': 't'})
            with urllib.request.urlopen(url, timeout=90) as source:
                data = source.read(32_000_001)
            if hashlib.sha256(data).hexdigest() != expected:
                raise RuntimeError(name + ' 下载内容与固定权重校验值不一致，未保存；请检查网络或 Google Drive 访问')
            path.write_bytes(data)
        manifest['files'][name] = {'bytes': path.stat().st_size, 'sha256': expected}
        print(name + ': SHA-256 verified')
    (destination / 'manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--destination', type=Path, default=Path(__file__).resolve().parents[1] / 'models')
    download(parser.parse_args().destination)
