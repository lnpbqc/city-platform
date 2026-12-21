"""Load the complete published SAMPolyBuild WHU-Mix checkpoint for inference."""
from copy import deepcopy
from functools import partial

import torch
from torch import nn
from mmengine.config import ConfigDict
from mmengine.registry import DefaultScope

from .ops import configure_ops

configure_ops()
from mmdet.registry import MODELS
from mmdet.structures import DetDataSample
from . import heads, necks  # Register the upstream custom detection and feature heads.
from .config import DATA_PREPROCESSOR, PANOPTIC_HEAD
from .sam.image_encoder import ImageEncoderViT
from .sam.mask_poly_decoder import MaskPolyDecoder
from .sam.prompt_encoder import PromptEncoder
from .sam.sam import Sam
from .sam.transformer import TwoWayTransformer


def backbone():
    return Sam(
        image_encoder=ImageEncoderViT(
            depth=12, embed_dim=768, img_size=1024, mlp_ratio=4,
            norm_layer=partial(nn.LayerNorm, eps=1e-6), num_heads=12,
            patch_size=16, qkv_bias=True, use_rel_pos=True,
            global_attn_indexes=[2, 5, 8, 11], window_size=14,
            out_chans=256, selected_imgfeats=range(1, 13, 2),
        ),
        prompt_encoder=PromptEncoder(
            embed_dim=256, image_embedding_size=(64, 64),
            input_image_size=(1024, 1024), mask_in_chans=16,
        ),
        mask_decoder=MaskPolyDecoder(
            num_multimask_outputs=3, transformer=TwoWayTransformer(
                depth=2, embedding_dim=256, mlp_dim=2048, num_heads=8,
            ), transformer_dim=256, iou_head_depth=3, iou_head_hidden_dim=256,
            add_edge=True, upconv=True,
        ),
    )


class SAMPolyBuild(nn.Module):
    def __init__(self):
        super().__init__()
        DefaultScope.get_instance("building-sampolybuild", scope_name="mmdet")
        self.data_preprocessor = MODELS.build(ConfigDict(deepcopy(DATA_PREPROCESSOR)))
        self.backbone = backbone()
        self.panoptic_head = MODELS.build(ConfigDict(deepcopy(PANOPTIC_HEAD)))

    @torch.inference_mode()
    def predict(self, rgb):
        sample = DetDataSample(metainfo={"img_id": 0, "img_path": "tile",
                                        "ori_shape": (1024, 1024), "img_shape": (1024, 1024),
                                        "scale_factor": (1., 1.)})
        image = torch.from_numpy(rgb[:, :, ::-1].copy()).permute(2, 0, 1)
        data = self.data_preprocessor({"inputs": [image], "data_samples": [sample]}, False)
        features = self.backbone.image_encoder(data["inputs"])
        result = self.panoptic_head.predict(features, data["data_samples"], self.backbone)[0].pred_instances
        if len(result) == 0:
            return []
        return [(points, float(score)) for points, score in
                zip(result.polygons, result.scores.cpu().numpy(), strict=True)]


def load_model(checkpoint, device):
    model = SAMPolyBuild()
    with torch.serialization.safe_globals([range, ConfigDict]):
        state = torch.load(checkpoint, map_location="cpu", weights_only=True, mmap=True)
    model.load_state_dict(state["state_dict"], strict=True)
    del state
    model.eval().to(device)
    model.data_preprocessor.to(device)
    return model
