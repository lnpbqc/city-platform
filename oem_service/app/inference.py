"""FasterSeg inference; georeferencing is preserved by the raster caller."""
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import torch

MEAN = (0.4325, 0.4483, 0.3879)
STD = (0.0195, 0.0169, 0.0179)
TILE = 1024
STRIDE = 768


def load_checkpoint(path):
    # The pinned upstream architecture stores a numpy.float64 score alongside
    # tensors. Allow those specific numeric types without enabling pickle code.
    with torch.serialization.safe_globals([np.core.multiarray.scalar, np.dtype, type(np.dtype('float64'))]):
        return torch.load(path, map_location='cpu', weights_only=True)


def normalize_rgb(rgb):
    tensor = torch.from_numpy(np.ascontiguousarray(rgb.transpose(2, 0, 1))).float().div_(255)
    return ((tensor - torch.tensor(MEAN)[:, None, None]) / torch.tensor(STD)[:, None, None])[None]


def starts(length):
    return list(range(0, max(length - TILE, 0), STRIDE)) + [max(0, length - TILE)]


def sliding_predict(rgb, valid_mask, predict_logits, *, cancelled=lambda: False, progress=lambda done, total: None):
    height, width = valid_mask.shape
    if rgb.shape != (height, width, 3) or rgb.dtype != np.uint8:
        raise ValueError('Expected an H×W×3 uint8 RGB image and matching valid mask')
    ys, xs = starts(height), starts(width)
    # Disk-backed accumulators bound RAM use for the 64-million-pixel limit.
    with TemporaryDirectory(prefix='city-oem-') as temporary:
        scores = np.memmap(Path(temporary) / 'scores', mode='w+', dtype='float32', shape=(8, height, width))
        counts = np.memmap(Path(temporary) / 'counts', mode='w+', dtype='uint8', shape=(height, width))
        try:
            done = 0
            for y in ys:
                for x in xs:
                    if cancelled():
                        raise InterruptedError('识别已取消')
                    h, w = min(TILE, height - y), min(TILE, width - x)
                    if valid_mask[y:y+h, x:x+w].any():
                        tile = np.pad(rgb[y:y+h, x:x+w], ((0, TILE-h), (0, TILE-w), (0, 0)), mode='edge')
                        logits = predict_logits(tile)
                        if logits.shape != (8, TILE, TILE) or not np.isfinite(logits).all():
                            raise ValueError('模型返回的类别分数无效')
                        scores[:, y:y+h, x:x+w] += logits[:, :h, :w]
                        counts[y:y+h, x:x+w] += 1
                    done += 1
                    progress(done, len(ys) * len(xs))
            result = np.zeros((height, width), dtype=np.uint8)
            for y in range(0, height, 256):
                end = min(y + 256, height)
                averaged = scores[:, y:end] / np.maximum(counts[y:end], 1)[None]
                result[y:end] = np.where(valid_mask[y:end], averaged.argmax(axis=0) + 1, 0)
            return result
        finally:
            # Release mappings before TemporaryDirectory removes files on Windows.
            scores._mmap.close()
            counts._mmap.close()


class FasterSeg:
    def __init__(self, architecture: Path, weights: Path, device='cpu'):
        from .vendor.fasterseg.model_seg import Network_Multi_Path_Infer

        self.device = torch.device(device)
        state = load_checkpoint(architecture)
        self.model = Network_Multi_Path_Infer(
            [state[f'alpha_1_{i}'].detach() for i in range(3)],
            [None, state['beta_1_1'].detach(), state['beta_1_2'].detach()],
            [state[f'ratio_1_{i}'].detach() for i in range(3)],
            num_classes=8, layers=16, Fch=12,
            width_mult_list=[4/12, 6/12, 8/12, 10/12, 1.],
            stem_head_width=(8/12, 8/12), ignore_skip=False,
        )
        self.model.build_structure([2, 1])
        parameters = load_checkpoint(weights)
        expected = self.model.state_dict()
        self.model.load_state_dict({key: value for key, value in parameters.items() if key in expected}, strict=True)
        self.model.to(self.device).eval()

    @torch.inference_mode()
    def logits(self, rgb):
        image = normalize_rgb(rgb).to(self.device)
        original = self.model(image)
        flipped = self.model(image.flip(-1)).flip(-1)
        # Upstream exp(sum(logits)) has the same argmax. Keep logits here to
        # avoid overflow and average overlapping tiles before classifying.
        return ((original + flipped) / 2)[0].cpu().numpy()

    def predict_tile(self, rgb, valid_mask):
        scores = self.logits(rgb)
        return np.where(valid_mask, scores.argmax(axis=0) + 1, 0).astype(np.uint8)
