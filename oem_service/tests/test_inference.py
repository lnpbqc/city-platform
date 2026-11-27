import numpy as np
import pytest

from app.inference import MEAN, STD, normalize_rgb, sliding_predict


def test_normalization_keeps_rgb_order_and_upstream_statistics():
    rgb = np.array([[[255, 128, 0]]], dtype=np.uint8)
    tensor = normalize_rgb(rgb)
    assert tuple(tensor.shape) == (1, 3, 1, 1)
    np.testing.assert_allclose(
        tensor.numpy()[0, :, 0, 0],
        (np.array([1, 128 / 255, 0]) - np.array(MEAN)) / np.array(STD),
        rtol=1e-5,
    )


def test_sliding_prediction_restores_non_square_dimensions_and_nodata():
    rgb = np.zeros((1063, 1577, 3), dtype=np.uint8)
    valid = np.ones(rgb.shape[:2], dtype=bool)
    valid[:12, :19] = False
    calls = []

    def logits(tile):
        assert tile.shape == (1024, 1024, 3)
        calls.append(1)
        scores = np.zeros((8, 1024, 1024), dtype=np.float32)
        scores[5] = 2
        return scores

    result = sliding_predict(rgb, valid, logits)
    assert result.shape == valid.shape
    assert len(calls) == 4
    assert np.all(result[valid] == 6)
    assert np.all(result[~valid] == 0)


def test_overlap_averages_scores_before_classification():
    rgb = np.zeros((1024, 1792, 3), dtype=np.uint8)
    rgb[:, 768:, 0] = 255

    def logits(tile):
        scores = np.zeros((8, 1024, 1024), dtype=np.float32)
        scores[1 if tile[0, 0, 0] else 0] = 4 if tile[0, 0, 0] else 2
        return scores

    result = sliding_predict(rgb, np.ones(rgb.shape[:2], bool), logits)
    assert np.all(result[:, :768] == 1)
    assert np.all(result[:, 768:] == 2)


def test_cancellation_stops_between_tiles():
    def cancelled():
        return True

    with pytest.raises(InterruptedError):
        sliding_predict(np.zeros((10, 20, 3), np.uint8), np.ones((10, 20), bool),
                        lambda _: pytest.fail('must not run'), cancelled=cancelled)


def test_legacy_numpy_scalar_architecture_loads_with_weights_only(tmp_path):
    import torch
    from app.inference import load_checkpoint

    path = tmp_path / 'architecture.pt'
    torch.save({'score': np.float64(0.5), 'alpha': torch.ones(3)}, path)
    result = load_checkpoint(path)
    assert result['score'] == 0.5
    assert result['alpha'].tolist() == [1, 1, 1]
