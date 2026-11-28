import hashlib
import io
import json
import urllib.parse

import pytest

from scripts import download_models


@pytest.mark.parametrize('model', ['fasterseg', 'sparsemask', 'all'])
def test_download_uses_model_directories_and_reuses_verified_files(tmp_path, monkeypatch, model):
    payloads = {}
    for attribute in ['FILES', 'SPARSE_FILES']:
        fixtures = {}
        for name, (identity, _) in getattr(download_models, attribute).items():
            data = identity.encode()
            payloads[identity] = data
            fixtures[name] = (identity, hashlib.sha256(data).hexdigest())
        monkeypatch.setattr(download_models, attribute, fixtures)
    requests = []

    def urlopen(url, timeout):
        identity = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)['id'][0]
        requests.append(identity)
        return io.BytesIO(payloads[identity])

    monkeypatch.setattr(download_models.urllib.request, 'urlopen', urlopen)
    destination = tmp_path / 'models'
    destination.mkdir()
    retained = {'bytes': 3, 'sha256': 'existing-record'}
    existing_files = {'sparsemask/existing.npy': retained}
    if model in ['fasterseg', 'all']:
        existing_files.update({'arch_1.pt': retained, 'weights1.pt': retained})
    (destination / 'manifest.json').write_text(json.dumps({
        'upstream_commit': 'existing-commit',
        'files': existing_files,
    }), encoding='utf-8')

    download_models.download(destination, model)
    expected_names = set()
    if model in ['fasterseg', 'all']:
        expected_names.update(['fasterseg/arch_1.pt', 'fasterseg/weights1.pt'])
    if model in ['sparsemask', 'all']:
        expected_names.update(['sparsemask/mask_thres_0.001.npy', 'sparsemask/checkpoint_63750.pth.tar'])
    manifest = json.loads((destination / 'manifest.json').read_text(encoding='utf-8'))
    assert set(manifest['files']) == expected_names | {'sparsemask/existing.npy'}
    assert manifest['files']['sparsemask/existing.npy'] == retained
    assert manifest['upstream_commit'] == 'existing-commit'
    for name in expected_names:
        data = (destination / name).read_bytes()
        assert manifest['files'][name] == {'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
    assert not (destination / 'arch_1.pt').exists()
    assert not (destination / 'weights1.pt').exists()
    assert len(requests) == len(expected_names)

    requests.clear()
    download_models.download(destination, model)
    assert requests == []
    assert json.loads((destination / 'manifest.json').read_text(encoding='utf-8')) == manifest
