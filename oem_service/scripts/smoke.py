"""Run a real non-square image, without loading its reference labels."""
import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np
import rasterio
import torch

from app.inference import sliding_predict
from app.models import Models

parser = argparse.ArgumentParser()
parser.add_argument('--models', type=Path, required=True)
parser.add_argument('--image', type=Path, required=True)
parser.add_argument('--output', type=Path, required=True)
parser.add_argument('--device', default='cpu')
parser.add_argument('--model', choices=['fasterseg', 'sparsemask'], default='fasterseg')
args = parser.parse_args()
torch.set_num_threads(4)
started = time.perf_counter()
catalog = Models(args.models, args.device)
model = catalog.load(args.model)
with rasterio.open(args.image) as source:
    rgb = source.read([1, 2, 3]).transpose(1, 2, 0)[:777, :913]
    valid = np.ones(rgb.shape[:2], dtype=bool)
    valid[:12, :19] = False
    result = sliding_predict(rgb, valid, model.logits)
assert result.shape == rgb.shape[:2]
assert np.all(result[~valid] == 0)
assert 1 <= result[valid].min() <= result[valid].max() <= 8
args.output.parent.mkdir(parents=True, exist_ok=True)
np.save(args.output.with_suffix('.npy'), result)
report = {
    'model_id': args.model, 'model_version': catalog.info(args.model)['model_version'],
    'device': str(model.device), 'torch': torch.__version__,
    'image': str(args.image), 'image_sha256': hashlib.sha256(args.image.read_bytes()).hexdigest(),
    'input_shape': list(rgb.shape), 'output_shape': list(result.shape),
    'class_counts': {str(int(key)): int(count) for key, count in zip(*np.unique(result, return_counts=True))},
    'elapsed_seconds': round(time.perf_counter() - started, 3),
}
args.output.write_text(json.dumps(report, indent=2), encoding='utf-8')
print(json.dumps(report, indent=2), flush=True)
