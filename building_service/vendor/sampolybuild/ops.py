"""Use torchvision's matching NMS and average RoIAlign with MMCV-lite."""
from types import SimpleNamespace

from mmcv.utils import ext_loader
from torchvision import ops


def nms(boxes, scores, *, iou_threshold, offset=0):
    if offset:
        boxes = boxes.clone()
        boxes[:, 2:] += offset
    return ops.nms(boxes, scores, iou_threshold)


def roi_align_forward(input, rois, output, argmax_y, argmax_x, *, aligned_height,
                      aligned_width, spatial_scale, sampling_ratio, pool_mode, aligned):
    if pool_mode != 1:
        raise NotImplementedError("SAMPolyBuild uses average RoIAlign")
    output.copy_(ops.roi_align(input, rois, (aligned_height, aligned_width),
                               spatial_scale, sampling_ratio, aligned))


def unsupported(name):
    def fail(*args, **kwargs):
        raise NotImplementedError(f"SAMPolyBuild inference does not use MMCV operator {name}")
    return fail


def load_ext(name, functions):
    if name != "_ext":
        raise NotImplementedError(f"Unexpected MMCV extension {name}")
    supported = {"nms": nms, "roi_align_forward": roi_align_forward}
    return SimpleNamespace(**{function: supported.get(function, unsupported(function))
                              for function in functions})


def configure_ops():
    ext_loader.load_ext = load_ext
