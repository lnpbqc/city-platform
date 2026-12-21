from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import numpy as np
import rasterio
from rasterio.enums import ColorInterp
from rasterio.transform import from_origin
from rasterio.warp import transform_bounds
from shapely.geometry import box, shape

from building_service.inference import infer_geotiff


class BuildingInferenceTests(TestCase):
    def test_outline_coordinates_threshold_and_overlap_ownership(self):
        from building_service.predictors import predict_outlines

        calls = []
        points = np.array([[20, 20], [60, 20], [60, 60], [20, 60]])

        def predict(image):
            self.assertEqual(image.shape, (1024, 1024, 3))
            calls.append(image)
            return [(points, 0.8), (points + 100, 0.69)]

        result = predict_outlines(np.zeros((512, 896, 3), dtype=np.uint8), predict)
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(result), 1)  # The second tile's left edge belongs to the first tile.
        self.assertEqual(result[0].bounds, (10, 10, 30, 30))

    def test_detected_boxes_without_valid_polygons_return_empty_instances(self):
        import torch
        from types import SimpleNamespace
        from unittest.mock import patch
        from mmengine.config import ConfigDict
        from mmengine.structures import InstanceData
        from building_service.vendor.sampolybuild.model import heads
        SAMAnchorPromptRoIHead = heads.SAMAnchorPromptRoIHead

        def finish(mask_preds, results_list, **kwargs):
            self.assertEqual(len(mask_preds), 1)
            self.assertEqual(len(results_list[0]), 0)
            return results_list

        head = SimpleNamespace(expand_scale=0.1, mask_size=96, max_distance=11,
                               test_cfg=ConfigDict(mask_thr_binary=0.5), pos_process_time=0,
                               _mask_forward=lambda *a, **k: {
                                   "mask_preds": torch.zeros((1, 1, 96, 96)),
                                   "poly_preds": {"vmap": torch.zeros((1, 1, 24, 24)),
                                                  "voff": torch.zeros((1, 2, 24, 24))}},
                               mask_head=SimpleNamespace(predict_by_feat=finish))
        meta = {"ori_shape": (1024, 1024), "scale_factor": (1., 1.)}
        results = InstanceData(bboxes=torch.tensor([[10., 10., 40., 40.]]),
                               scores=torch.tensor([0.8]), labels=torch.tensor([0]))
        with patch("building_service.vendor.sampolybuild.heads.GetPolygons",
                   return_value=([None], np.zeros(1), np.zeros(1, dtype=bool))):
            output = SAMAnchorPromptRoIHead.predict_mask(head, [meta], [results])
        self.assertEqual(len(output[0]), 0)

    def test_outline_progress_counts_completed_tiles(self):
        from building_service.predictors import predict_outlines

        progress = []
        predict_outlines(np.zeros((600, 600, 3), dtype=np.uint8), lambda image: [],
                         progress=lambda done, total: progress.append((done, total)))
        self.assertEqual(progress, [(0, 4), (1, 4), (2, 4), (3, 4), (4, 4)])

    def test_height_cancellation_stops_before_the_next_tile(self):
        from building_service.predictors import predict_heights
        calls = []
        def predict(chip):
            calls.append(chip.shape)
            return np.zeros(chip.shape[:2], dtype=np.float32)
        with self.assertRaises(InterruptedError):
            predict_heights(np.zeros((1036, 1036, 3), dtype=np.uint8), predict, cancelled=lambda: bool(calls))
        self.assertEqual(len(calls), 1)

    def test_height_progress_counts_completed_windows(self):
        from building_service.predictors import predict_heights

        progress = []
        image = np.zeros((1036, 1036, 3), dtype=np.uint8)
        result = predict_heights(image, lambda chip: np.ones(chip.shape[:2], dtype=np.float32),
                                 progress=lambda done, total: progress.append((done, total)))
        self.assertEqual(progress, [(0, 4), (1, 4), (2, 4), (3, 4), (4, 4)])
        np.testing.assert_array_equal(result, 1)

    def test_outline_cancellation_stops_before_the_next_tile(self):
        from building_service.predictors import predict_outlines
        calls = []

        def predict(image):
            calls.append(image.shape)
            return []

        with self.assertRaises(InterruptedError):
            predict_outlines(np.zeros((600, 600, 3), dtype=np.uint8), predict,
                             cancelled=lambda: bool(calls))
        self.assertEqual(calls, [(1024, 1024, 3)])

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "input.tif"

    def test_crops_valid_pixels_and_preserves_adjacent_buildings(self):
        pixels = np.zeros((4, 32, 32), dtype=np.uint8)
        pixels[:3] = np.array([31, 61, 91], dtype=np.uint8)[:, None, None]
        pixels[3, 3:11, 5:13] = 255
        pixels[3, 4, 6] = 0
        with rasterio.open(self.path, "w", driver="GTiff", width=32, height=32, count=4,
                           dtype="uint8", crs="EPSG:3857", transform=from_origin(100, 200, 1, 1)) as target:
            target.write(pixels)

        def outlines(rgb):
            self.assertEqual(rgb.shape, (8, 8, 3))
            self.assertEqual(rgb[0, 0].tolist(), [31, 61, 91])
            self.assertEqual(rgb[1, 1].tolist(), [0, 0, 0])
            return [box(0, 0, 4, 8), box(4, 0, 9, 8)]

        def elevation(rgb):
            heights = np.full(rgb.shape[:2], 12, dtype=np.float32)
            heights[:, :4] = 6
            heights[1, 1] = 9999
            return heights

        features = infer_geotiff(self.path, outlines, elevation)["features"]
        self.assertEqual(len(features), 2)
        self.assertEqual([f["properties"]["model_height_estimate_m"] for f in features], [6, 12])
        self.assertTrue(all(f["properties"]["footprint_model"] == "SAMPolyBuild WHU-Mix" for f in features))
        self.assertTrue(all("map_extrude_height_m" not in f["properties"] for f in features))
        first, second = [shape(f["geometry"]) for f in features]
        self.assertTrue(first.is_valid and second.is_valid)
        self.assertEqual(first.intersection(second).area, 0)
        self.assertEqual(len(first.interiors), 1)
        np.testing.assert_allclose(second.bounds, transform_bounds("EPSG:3857", "EPSG:4326", 109, 189, 113, 197))

    def test_empty_outline_skips_height_inference(self):
        with rasterio.open(self.path, "w", driver="GTiff", width=8, height=8, count=3,
                           dtype="uint8", crs="EPSG:3857", transform=from_origin(100, 200, 1, 1)) as target:
            target.write(np.full((3, 8, 8), 41, dtype=np.uint8))

        result = infer_geotiff(self.path, lambda _: [], lambda _: self.fail("no buildings to estimate"))
        self.assertEqual(result, {"type": "FeatureCollection", "features": []})

    def test_accepts_4096_pixels_with_original_pixel_coordinates(self):
        with rasterio.open(self.path, "w", driver="GTiff", width=4096, height=16, count=3,
                           dtype="uint8", crs="EPSG:3857", transform=from_origin(100, 200, 1, 1)) as target:
            target.write(np.full((3, 16, 4096), 41, dtype=np.uint8))
        def outlines(rgb):
            self.assertEqual(rgb.shape, (16, 4096, 3))
            return [box(1016, 2, 1040, 8), box(4080, 2, 4096, 8)]
        result = infer_geotiff(self.path, outlines, lambda rgb: np.full(rgb.shape[:2], 12))
        self.assertEqual(len(result["features"]), 2)
        for feature, x0, x1 in zip(result["features"], (1016, 4080), (1040, 4096)):
            np.testing.assert_allclose(shape(feature["geometry"]).bounds,
                                       transform_bounds("EPSG:3857", "EPSG:4326", x0 + 100, 192, x1 + 100, 198))
            self.assertEqual(feature["properties"]["model_height_estimate_m"], 12)

    def test_rejects_a_valid_window_larger_than_4096(self):
        with rasterio.open(self.path, "w", driver="GTiff", width=4097, height=8, count=3,
                           dtype="uint8", crs="EPSG:3857", transform=from_origin(100, 200, 1, 1)) as target:
            target.write(np.full((3, 8, 4097), 41, dtype=np.uint8))

        with self.assertRaisesRegex(ValueError, "4096"):
            infer_geotiff(self.path, None, None)

    def test_height_tiles_cover_a_wide_or_tall_image_without_gaps(self):
        from building_service.predictors import predict_heights
        for rows, cols in [(1024, 1024), (76, 4096), (2601, 1047)]:
            with self.subTest(size=(rows, cols)):
                rgb = np.zeros((rows, cols, 3), dtype=np.uint8)
                rgb[:, :, 0] = np.arange(cols) % 251
                rgb[:, :, 1] = (np.arange(rows) % 253)[:, None]
                calls = []
                def chip_prediction(chip):
                    calls.append(chip.shape)
                    values = chip[:, :, :2] * [58.395, 57.12] + [123.675, 116.28]
                    return np.rint(values).sum(axis=2)
                with np.errstate(divide="raise", invalid="raise"):
                    output = predict_heights(rgb, chip_prediction)
                np.testing.assert_array_equal(output, rgb[:, :, :2].sum(axis=2))
                self.assertTrue(all(h == w <= 1022 and h % 14 == 0 for h, w, _ in calls))

    def test_rejects_non_alpha_fourth_band(self):
        with rasterio.open(self.path, "w", driver="GTiff", width=8, height=8, count=4,
                           dtype="uint8", crs="EPSG:3857", transform=from_origin(100, 200, 1, 1)) as target:
            target.colorinterp = (ColorInterp.red, ColorInterp.green, ColorInterp.blue, ColorInterp.undefined)
            target.write(np.full((4, 8, 8), 41, dtype=np.uint8))
        with self.assertRaisesRegex(ValueError, "RGBA"):
            infer_geotiff(self.path, lambda _: [], None)

    def test_supplied_footprints_keep_geometry_and_use_only_valid_pixels(self):
        pixels = np.full((4, 12, 12), 255, dtype=np.uint8)
        pixels[3, :2] = 0
        pixels[3, 2, 2] = 0
        transform = from_origin(100, 200, 1, 1)
        with rasterio.open(self.path, "w", driver="GTiff", width=12, height=12, count=4,
                           dtype="uint8", crs="EPSG:3857", transform=transform) as dst:
            dst.write(pixels)
        from rasterio.warp import transform_geom
        from shapely.geometry import mapping, MultiPolygon

        def feature(geometry):
            return {"type": "Feature", "id": "b1", "properties": {"name": "楼一"},
                    "geometry": transform_geom("EPSG:3857", "EPSG:4326", mapping(geometry))}

        original = feature(MultiPolygon([box(102, 196, 104, 199), box(105, 196, 106, 198)]))
        outside = feature(box(100, 199, 101, 200))
        footprints = {"type": "FeatureCollection", "features": [original, outside]}
        def elevation(rgb):
            heights = np.full(rgb.shape[:2], 90.)
            heights[:2, 2:4] = 12
            heights[0, 2] = 900
            heights[:2, 5] = 12
            return heights

        result = infer_geotiff(self.path, None, elevation, footprints=footprints)
        self.assertEqual(len(result["features"]), 1)
        item = result["features"][0]
        self.assertEqual(item["geometry"], original["geometry"])
        self.assertEqual(item["id"], "b1")
        self.assertEqual(item["properties"]["name"], "楼一")
        self.assertEqual(item["properties"]["model_height_estimate_m"], 12)
        self.assertEqual(item["properties"]["footprint_model"], "provided")
        with self.assertRaisesRegex(ValueError, "重叠"):
            infer_geotiff(self.path, None, None, footprints={**footprints, "features": [outside]})
