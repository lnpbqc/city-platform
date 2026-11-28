import numpy as np
import torch
import pytest

from app import inference


@pytest.mark.parametrize('identity, names', [
    ('fasterseg', ['arch_1.pt', 'weights1.pt']),
    ('sparsemask', ['mask_thres_0.001.npy', 'checkpoint_63750.pth.tar']),
])
def test_models_validate_and_load_files_from_model_directory(tmp_path, monkeypatch, identity, names):
    import hashlib
    from app.models import MODEL_SPECS, Models

    paths = [tmp_path / identity / name for name in names]
    for path in paths:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'model fixture')
    spec = MODEL_SPECS[identity]
    expected = hashlib.sha256(b'model fixture').hexdigest()
    monkeypatch.setitem(spec, 'files', [(name, expected) for name, _ in spec['files']])
    seen = []
    predictor = object()

    def factory(*args):
        seen.append(args)
        return predictor

    monkeypatch.setitem(spec, 'factory', factory)
    models = Models(tmp_path)
    assert models.info(identity)['available'] is True
    assert models.load(identity) is predictor
    assert seen == [(*paths, 'cpu')]

    paths[-1].write_bytes(b'corrupt model')
    models = Models(tmp_path)
    assert models.info(identity)['available'] is False
    with pytest.raises(ValueError, match='模型文件校验失败'):
        models.load(identity)


def test_sparsemask_adapter_preserves_upstream_bgr_and_restores_size():
    seen = []

    class Network(torch.nn.Module):
        def forward(self, image):
            seen.append(image.clone())
            return torch.arange(8, dtype=torch.float32).reshape(1, 8, 1, 1).expand(1, 8, 2, 3)

    predictor = inference.SparseMask.__new__(inference.SparseMask)
    predictor.device = torch.device('cpu')
    predictor.model = Network()
    rgb = np.full((5, 7, 3), [20, 70, 180], dtype=np.uint8)
    scores = predictor.logits(rgb)
    assert scores.shape == (8, 5, 7)
    assert np.isfinite(scores).all()
    expected = inference.normalize_rgb(rgb[..., ::-1])
    torch.testing.assert_close(seen[0], expected)
    torch.testing.assert_close(seen[1], expected.flip(-1))
    np.testing.assert_array_equal(scores.argmax(0), np.full((5, 7), 7))


@pytest.mark.parametrize('offset', [0., 1000.])
def test_sparsemask_restores_size_after_upstream_exponentiated_tta_without_overflow(offset):
    logits = torch.full((1, 8, 2, 2), -20.) + offset
    logits[:, 0, :, 0] = 4 + offset
    logits[:, 0, :, 1] = -4 + offset
    logits[:, 1] = 2 + offset
    class Network(torch.nn.Module):
        calls = 0
        def forward(self, image):
            self.calls += 1
            return logits if self.calls == 1 else logits.flip(-1)
    predictor = inference.SparseMask.__new__(inference.SparseMask)
    predictor.device, predictor.model = torch.device('cpu'), Network()
    actual = predictor.logits(np.zeros((2, 3, 3), np.uint8))
    summed = logits.double() * 2
    expected = torch.nn.functional.interpolate((summed - summed.max()).exp(), size=(2, 3), mode='bilinear', align_corners=True)
    assert np.isfinite(actual).all()
    np.testing.assert_array_equal(actual.argmax(0), expected[0].argmax(0).numpy())
    assert actual.argmax(0)[0, 1] == 0, 'logit interpolation would incorrectly choose class 1 at the seam'


def test_sparsemask_loads_learned_weights_strictly_but_ignores_upstream_profile_counters(tmp_path, monkeypatch):
    from app.vendor.sparsemask import sparse_mask_eval_mode

    class Network(torch.nn.Module):
        def __init__(self, *args, **kwargs):
            super().__init__()
            self.weight = torch.nn.Parameter(torch.zeros(1))

    monkeypatch.setattr(sparse_mask_eval_mode, 'SparseMask', Network)
    path = tmp_path / 'mask.npy'
    np.save(path, np.zeros((1, 1)))
    monkeypatch.setattr(inference, 'load_checkpoint', lambda _: {'state_dict': {
        'module.weight': torch.tensor([2.]), 'module.total_ops': torch.tensor([9.]),
        'module.backbone.total_params': torch.tensor([3.])}})
    model = inference.SparseMask(path, path)
    torch.testing.assert_close(model.model.weight, torch.tensor([2.]))
    monkeypatch.setattr(inference, 'load_checkpoint', lambda _: {'state_dict': {}})
    with pytest.raises(RuntimeError, match='Missing key'):
        inference.SparseMask(path, path)


def test_existing_root_fasterseg_weights_remain_usable_with_new_model_directories(tmp_path, monkeypatch):
    import hashlib
    from app.models import MODEL_SPECS, Models
    data = b'pinned checkpoint'
    digest = hashlib.sha256(data).hexdigest()
    paths = []
    for name in ('arch_1.pt', 'weights1.pt'):
        (tmp_path / name).write_bytes(data)
    monkeypatch.setitem(MODEL_SPECS['fasterseg'], 'files', [('fasterseg/arch_1.pt', digest), ('fasterseg/weights1.pt', digest)])
    monkeypatch.setitem(MODEL_SPECS['fasterseg'], 'factory', lambda arch, weights, device: paths.extend([arch, weights]) or object())
    models = Models(tmp_path)
    assert models.info('fasterseg')['available'] is True
    models.load('fasterseg')
    assert paths == [tmp_path / 'arch_1.pt', tmp_path / 'weights1.pt']
