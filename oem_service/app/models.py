"""Pinned model catalog and a single resident predictor for the shared worker."""
import gc
import hashlib
from pathlib import Path

import torch

from .inference import FasterSeg, SparseMask

MODEL_SPECS = {
    'fasterseg': {'name': 'FasterSeg', 'version': 'oem-fasterseg-8b301688', 'factory': FasterSeg,
        'files': [('fasterseg/arch_1.pt', '8e8a78306fb6e9852a11f504ea13511e6c94611dc174f8e3c8c5d49580a444bd'),
                  ('fasterseg/weights1.pt', '7fc946103594e37da51cb8be87623acb0875059c979730564c5ea7da13507b39')]},
    'sparsemask': {'name': 'SparseMask', 'version': 'oem-sparsemask-8b301688-5dae062c', 'factory': SparseMask,
        'files': [('sparsemask/mask_thres_0.001.npy', '7e842657a192b2c3a62d533076a571bdedfdfdf15a92f5d7dc27be07acc1c201'),
                  ('sparsemask/checkpoint_63750.pth.tar', '5dae062c73fa43b63519a43a46821047ae40dd2663a8cf79abab4bf224ad13f9')]},
}


class Models:
    def __init__(self, root='models', device='cpu', predictors=None):
        self.root, self.device = Path(root), device
        self.predictors = predictors or {}
        self.errors = {}
        self.paths = {}
        self.loaded_id = None
        self.loaded = None
        for identity, spec in MODEL_SPECS.items():
            if identity in self.predictors:
                continue
            self.paths[identity] = []
            for name, expected in spec['files']:
                path = self.root / name
                if identity == 'fasterseg' and not path.is_file() and (self.root / path.name).is_file():
                    path = self.root / path.name
                self.paths[identity].append(path)
                if not path.is_file():
                    self.errors[identity] = '模型未安装，请准备 ' + spec['name'] + ' 权重'
                    break
                if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
                    self.errors[identity] = spec['name'] + ' 模型文件校验失败'
                    break
            if device.startswith('cuda') and not torch.cuda.is_available():
                self.errors[identity] = '配置的 CUDA 设备不可用'

    def list(self):
        return [{'id': identity, 'name': spec['name'], 'model_version': spec['version'],
                 'available': identity not in self.errors, 'error': self.errors.get(identity, '')}
                for identity, spec in MODEL_SPECS.items()]

    def info(self, identity):
        return next((item for item in self.list() if item['id'] == identity), None)

    def load(self, identity):
        if identity not in MODEL_SPECS:
            raise ValueError('未知识别模型')
        if identity in self.errors:
            raise ValueError(self.errors[identity])
        if self.loaded_id == identity:
            return self.loaded
        self.loaded = self.loaded_id = None
        gc.collect()
        if torch.cuda.is_initialized():
            torch.cuda.empty_cache()
        try:
            spec = MODEL_SPECS[identity]
            self.loaded = (self.predictors[identity] if identity in self.predictors else
                           spec['factory'](*self.paths[identity], self.device))
            self.loaded_id = identity
            return self.loaded
        except Exception as error:
            self.errors[identity] = str(error)
            raise
