# Building inference sources

Only inference modules are included. Each directory contains its upstream license.

| Component | Upstream revision | Local changes |
| --- | --- | --- |
| SAMPolyBuild WHU-Mix | [SAMPolyBuild](https://github.com/wchh-2000/SAMPolyBuild/tree/0edf90e3deb5170c141f396db0c77fa5c3295860) | SAM backbone, instance detection heads, feature aggregation and polygon post-processing. Inference-only configuration with MMDetection 3.0.0, MMCV-lite and torchvision NMS/RoIAlign. |
| RS3DAda | [SynRS3D](https://github.com/JTRNEO/SynRS3D/tree/3bfcdaf579310f1467cd61c86e61111c590adb85) | DPT heads and fusion blocks. Instantiate the local ViT-L/14 backbone without Torch Hub. |
| RS3DAda backbone | [DINOv2](https://github.com/facebookresearch/dinov2/tree/85a24602099d397264d5b30461ad7f3bfd726ca1) | ViT-L/14 and its layers with package-relative imports. No training heads or other model factories. |

Both checkpoints include their backbone parameters. Both checkpoint URLs and SHA-256 digests are pinned in ../prepare_models.py.
