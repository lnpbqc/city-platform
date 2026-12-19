"""Load the pinned Pix2Poly WHU and RS3DAda models from local checkpoints."""

from functools import partial
from math import ceil
from types import SimpleNamespace

import numpy as np
from shapely.geometry import Polygon


def load_models(model_dir, device_name):
    outlines = model_dir / "pix2poly-whu-epoch_499.pth"
    heights = model_dir / "RS3DAda_vitl_DPT_height.pth"
    for path in (outlines, heights):
        if not path.is_file():
            raise FileNotFoundError(f"缺少建筑模型文件 {path}")

    import torch

    device = torch.device(("cuda" if torch.cuda.is_available() else "cpu") if device_name == "auto" else device_name)
    if device.type == "cuda" and not torch.cuda.is_available():
        raise RuntimeError("CUDA 不可用，请检查 PyTorch CUDA 环境和 NVIDIA 驱动")

    return load_outlines(outlines, device), load_heights(heights, device), device.type


def load_outlines(checkpoint, device):
    import torch
    from .vendor.pix2poly.model import Decoder, Encoder, EncoderDecoder
    from .vendor.pix2poly.tokenizer import Tokenizer
    from .vendor.pix2poly.utils import permutations_to_polygons, postprocess, test_generate

    side = 224
    cfg = SimpleNamespace(N_VERTICES=144)
    cfg.MAX_LEN = 2 * cfg.N_VERTICES + 2
    tokenizer = Tokenizer(1, side, side, side, cfg.MAX_LEN)
    cfg.PAD_IDX = tokenizer.PAD_code
    encoder = Encoder("vit_small_patch8_224_dino", pretrained=False, out_dim=256)
    decoder = Decoder(cfg, tokenizer.vocab_size, (side // 8) ** 2, 256, 8, 6)
    model = EncoderDecoder(cfg, encoder, decoder)
    state = torch.load(checkpoint, map_location="cpu", weights_only=True, mmap=True)
    model.load_state_dict(state["state_dict"], strict=True)
    del state
    model.eval().to(device)

    def vectorize(images):
        batch = torch.from_numpy(np.stack(images)).permute(0, 3, 1, 2).float().div_(255).to(device)
        with torch.inference_mode():
            encoded = model.encoder(batch)
            # The upstream token loop calls predict once per token. Reuse the image features.
            predictor = SimpleNamespace(predict=lambda _, tokens: model.decoder.predict(encoded, tokens),
                                        scorenet1=model.scorenet1, scorenet2=model.scorenet2)
            # The last step still provides the full feature sequence for vertex matching.
            tokens, matches = test_generate(predictor, batch, tokenizer, max_len=cfg.MAX_LEN - 1)
            vertices = postprocess(tokens, tokenizer)
            corners = torch.full((len(images), cfg.N_VERTICES, 2), tokenizer.PAD_code, dtype=torch.float32)
            for index, points in enumerate(vertices):
                if points is not None and len(points):
                    corners[index, :len(points)] = torch.as_tensor(points)
            return permutations_to_polygons(matches, list(corners), out="torch")

    return partial(predict_outlines, vectorize=vectorize, side=side, pad_code=tokenizer.PAD_code)


def tile_spans(length, size):
    last = max(0, length - size)
    starts = sorted({min(offset, last) for offset in range(0, last + 168, 168)})
    seams = [0] + [(left + right + size) / 2 for left, right in zip(starts, starts[1:])] + [length]
    return list(zip(starts, seams, seams[1:]))


def predict_outlines(image, vectorize, side, pad_code, *, cancelled=lambda: False, progress=None):
    rows, columns = image.shape[:2]
    canvas = np.pad(image, ((0, max(side - rows, 0)), (0, max(side - columns, 0)), (0, 0)), mode="edge")
    windows = [(y, x, north, west, south, east)
               for y, north, south in tile_spans(rows, side)
               for x, west, east in tile_spans(columns, side)]
    result = []
    if progress is not None:
        progress(0, len(windows))
    for offset in range(0, len(windows), 6):
        if cancelled():
            raise InterruptedError("建筑识别已取消")
        batch = windows[offset:offset + 6]
        polygons = vectorize([canvas[y:y + side, x:x + side] for y, x, *_ in batch])
        if cancelled():
            raise InterruptedError("建筑识别已取消")
        for (y, x, north, west, south, east), candidates in zip(batch, polygons, strict=True):
            for points in candidates:
                xy = points[points[:, 0] != pad_code].cpu().numpy()[:, ::-1] + (x, y)
                if len(xy) < 3 or not np.isfinite(xy).all():
                    continue
                polygon = Polygon(xy)
                if polygon.is_valid and polygon.area >= 20:
                    center = polygon.centroid
                    if west <= center.x < east and north <= center.y < south:
                        result.append(polygon)
        if progress is not None:
            progress(offset + len(batch), len(windows))
    return result


def load_heights(checkpoint, device):
    import torch
    from .vendor.synrs3d.dpt import DPT_DINOv2

    model = DPT_DINOv2()
    state = torch.load(checkpoint, map_location="cpu", weights_only=True, mmap=True)
    model.load_state_dict(state, strict=True)
    del state
    model.eval().to(device)

    def predict(chip):
        batch = torch.from_numpy(chip).permute(2, 0, 1).unsqueeze(0).contiguous().to(device)
        with torch.inference_mode():
            return model(batch)["regression"][0, 0].cpu().numpy()

    return partial(predict_heights, predict=predict)


def height_starts(length, side):
    last = length - side
    if last <= 0:
        return [0]
    steps = ceil(last / (side - 128))
    return [round(last * i / steps) for i in range(steps + 1)]


def predict_heights(image, predict, *, cancelled=lambda: False, progress=None):
    rows, columns = image.shape[:2]
    side = min(1022, ((max(rows, columns) + 13) // 14) * 14)
    canvas = np.pad(image, ((0, max(side - rows, 0)), (0, max(side - columns, 0)), (0, 0)), mode="edge")
    mean = np.array((123.675, 116.28, 103.53), dtype=np.float32)
    std = np.array((58.395, 57.12, 57.375), dtype=np.float32)
    estimate = np.zeros(canvas.shape[:2], dtype=np.float32)
    coverage = np.zeros_like(estimate)
    y_starts = height_starts(canvas.shape[0], side)
    x_starts = height_starts(canvas.shape[1], side)
    total = len(y_starts) * len(x_starts)
    completed = 0
    if progress is not None:
        progress(completed, total)
    for y in y_starts:
        for x in x_starts:
            if cancelled():
                raise InterruptedError("建筑估高已取消")
            window = np.s_[y:y + side, x:x + side]
            estimate[window] += predict((canvas[window].astype(np.float32) - mean) / std)
            if cancelled():
                raise InterruptedError("建筑估高已取消")
            coverage[window] += 1
            completed += 1
            if progress is not None:
                progress(completed, total)
    estimate /= coverage
    return estimate[:rows, :columns]
