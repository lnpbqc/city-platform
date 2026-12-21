"""Load the pinned SAMPolyBuild WHU-Mix and RS3DAda models from local checkpoints."""

from functools import partial
from math import ceil

import numpy as np
from shapely.geometry import Polygon


def load_models(model_dir, device_name):
    outlines = model_dir / "sampolybuild-whumix.pth"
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
    from .vendor.sampolybuild.model import load_model

    model = load_model(checkpoint, device)
    return partial(predict_outlines, predict=model.predict)


def tile_spans(length, size):
    starts = height_starts(length, size)
    seams = [0] + [(left + right + size) / 2 for left, right in zip(starts, starts[1:])] + [length]
    return list(zip(starts, seams, seams[1:]))


def predict_outlines(image, predict, *, cancelled=lambda: False, progress=None):
    from PIL import Image

    side = 512
    rows, columns = image.shape[:2]
    canvas = np.pad(image, ((0, max(side - rows, 0)), (0, max(side - columns, 0)), (0, 0)), mode="edge")
    windows = [(y, x, north, west, south, east)
               for y, north, south in tile_spans(rows, side)
               for x, west, east in tile_spans(columns, side)]
    result = []
    if progress is not None:
        progress(0, len(windows))
    for completed, (y, x, north, west, south, east) in enumerate(windows, 1):
        if cancelled():
            raise InterruptedError("建筑识别已取消")
        tile = canvas[y:y + side, x:x + side]
        resized = np.asarray(Image.fromarray(tile).resize((1024, 1024), Image.Resampling.BILINEAR))
        candidates = predict(resized)
        if cancelled():
            raise InterruptedError("建筑识别已取消")
        for points, score in candidates:
            if points is None or len(points) < 3 or score < 0.7 or not np.isfinite(points).all():
                continue
            polygon = Polygon(points * (side / 1024) + (x, y))
            if polygon.is_valid and polygon.area >= 20:
                center = polygon.centroid
                if west <= center.x < east and north <= center.y < south:
                    result.append(polygon)
        if progress is not None:
            progress(completed, len(windows))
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
