# Building inference sources

Only inference modules are included. Each directory contains its upstream license.

| Component | Upstream revision | Local changes |
| --- | --- | --- |
| Pix2Poly WHU | [Pix2Poly](https://github.com/yeshwanth95/Pix2Poly/tree/4e4c00359b41f31fe80f7fbdab0fa50eb7a46ab8) | Model layers, token decoding, greedy generation and polygon conversion. Relative imports and device selection from input tensors. |
| RS3DAda | [SynRS3D](https://github.com/JTRNEO/SynRS3D/tree/3bfcdaf579310f1467cd61c86e61111c590adb85) | DPT heads and fusion blocks. Instantiate the local ViT-L/14 backbone without Torch Hub. |
| RS3DAda backbone | [DINOv2](https://github.com/facebookresearch/dinov2/tree/85a24602099d397264d5b30461ad7f3bfd726ca1) | ViT-L/14 and its layers with package-relative imports. No training heads or other model factories. |

The RS3DAda checkpoint includes backbone parameters. Both checkpoint URLs and SHA-256 digests are pinned in ../prepare_models.py.
