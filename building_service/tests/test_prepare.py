from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from building_service import prepare_models


class PrepareTests(TestCase):
    def test_prepares_only_weights_and_reuses_verified_files(self):
        with TemporaryDirectory() as work, patch.object(prepare_models, "public_file") as remote, \
                patch.object(prepare_models, "fetch_sampolybuild") as sam, \
                patch.object(prepare_models, "fetch_rs3da") as rs, \
                patch("hashlib.file_digest") as digest:
            root = Path(work)
            digest.return_value.hexdigest.side_effect = [
                "fe8c61c1e79cf013401878b1da062a8db8ebc171f6f7d4d38e61794b58e0b9b0",
                "6c1c6843c3583604227896583acfee621dd841cbadd49c023d3d32bcc4b3565b",
            ] * 2
            (root / "pix2poly-whu-epoch_499.pth").write_bytes(b"old")
            remote.side_effect = AssertionError("unexpected source download")
            prepare_models.prepare(root)
            prepare_models.prepare(root)
            sam.assert_called_once()
            rs.assert_called_once()
            self.assertEqual({p.name for p in root.iterdir()}, {
                "sampolybuild-whumix.pth", "RS3DAda_vitl_DPT_height.pth",
            })

    def test_replaces_only_the_bad_weight_after_verifying_the_download(self):
        with TemporaryDirectory() as work, patch.object(prepare_models, "fetch_sampolybuild") as sam, \
                patch.object(prepare_models, "fetch_rs3da") as rs, patch.object(prepare_models, "verified") as verified:
            root = Path(work)
            path = root / "sampolybuild-whumix.pth"
            path.write_bytes(b"corrupt")
            (root / "RS3DAda_vitl_DPT_height.pth").write_bytes(b"ready")
            sam.side_effect = lambda output: output.write(b"replacement")
            verified.side_effect = [False, False, False, True, True]
            with self.assertRaisesRegex(ValueError, "校验失败"):
                prepare_models.prepare(root)
            self.assertEqual(path.read_bytes(), b"corrupt")
            prepare_models.prepare(root)
            self.assertEqual(path.read_bytes(), b"replacement")
            rs.assert_not_called()
