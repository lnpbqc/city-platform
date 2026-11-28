"""Fetch the pinned public FasterSeg checkpoint and verify its SHA-256."""
import argparse
import hashlib
import json
import urllib.parse
import urllib.request
from pathlib import Path

FILES = {
    'fasterseg/arch_1.pt': ('12oDzi-sDnD_Y4CBONei_g2SZBMZ6cx-2', '8e8a78306fb6e9852a11f504ea13511e6c94611dc174f8e3c8c5d49580a444bd'),
    'fasterseg/weights1.pt': ('1BgCu1Rz2PvTPJzI_J97hNkr4HvlvI-pE', '7fc946103594e37da51cb8be87623acb0875059c979730564c5ea7da13507b39'),
}
SPARSE_FILES = {
    'sparsemask/mask_thres_0.001.npy': ('1WwE2pIHTb7xGql7xQ9TxeZ1pZmk2JhCl', '7e842657a192b2c3a62d533076a571bdedfdfdf15a92f5d7dc27be07acc1c201'),
    'sparsemask/checkpoint_63750.pth.tar': ('170o8NNBrrIBJqFdoeYCJoyKHvuub0v2k', '5dae062c73fa43b63519a43a46821047ae40dd2663a8cf79abab4bf224ad13f9'),
}


def download(destination, model='fasterseg'):
    destination.mkdir(parents=True, exist_ok=True)
    manifest_path = destination / 'manifest.json'
    manifest = (json.loads(manifest_path.read_text(encoding='utf-8')) if manifest_path.exists() else
                {'upstream_commit': '8b301688b870f0eb8a5b93337ca3bc90a28734c4', 'files': {}})
    selected = FILES if model == 'fasterseg' else SPARSE_FILES if model == 'sparsemask' else {**FILES, **SPARSE_FILES}
    for name, (identity, expected) in selected.items():
        path = destination / name
        if not path.exists() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            url = 'https://drive.usercontent.google.com/download?' + urllib.parse.urlencode({'id': identity, 'export': 'download', 'confirm': 't'})
            with urllib.request.urlopen(url, timeout=90) as source:
                data = source.read(128_000_001)
            if hashlib.sha256(data).hexdigest() != expected:
                raise RuntimeError(name + ' 下载内容与固定权重校验值不一致，未保存；请检查网络或 Google Drive 访问')
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        manifest['files'][name] = {'bytes': path.stat().st_size, 'sha256': expected}
        if name.startswith('fasterseg/'):
            manifest['files'].pop(name.split('/', 1)[1], None)
        print(name + ': SHA-256 verified')
    (destination / 'manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--destination', type=Path, default=Path(__file__).resolve().parents[1] / 'models')
    parser.add_argument('--model', choices=['fasterseg', 'sparsemask', 'all'], default='fasterseg')
    args = parser.parse_args()
    download(args.destination, args.model)
