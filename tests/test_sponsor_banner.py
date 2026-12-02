import base64
import hashlib
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from src.config.sponsor_banner import prepare_branding, validate_branding
from src.video.branding import snapshot_branding


def fixture(asset=None):
    return {
        "version": 1,
        "clientId": str(uuid4()),
        "revision": 1,
        "footerHeight": 80 / 576,
        "cameras": {"camera": asset},
    }


class SponsorBannerTests(unittest.TestCase):
    def test_contract_limits(self):
        value = fixture()
        self.assertEqual(validate_branding(value), value)
        for key, bad in [
            ("revision", True),
            ("footerHeight", float("nan")),
            ("version", 2),
            ("cameras", {"x": {"id": "../image.png"}}),
        ]:
            with self.assertRaises((ValueError, KeyError, TypeError)):
                validate_branding({**value, key: bad})

    def test_converters_preserve_profile_after_recreate(self):
        for repo in ("grava_nois_system", "grava_nois_config"):
            with self.subTest(repo=repo), tempfile.TemporaryDirectory() as folder:
                env, output = Path(folder) / ".env", Path(folder) / "config.json"
                value = fixture()
                env.write_text(
                    "GN_SPONSOR_BANNER_JSON="
                    + json.dumps(value, separators=(",", ":"))
                    + "\nGN_CAMERAS_JSON=[]\nGN_FINAL_CLIP_MODE=layout_with_footer_v1\n"
                )
                script = Path(__file__).resolve().parents[2] / repo / "env_to_config.sh"
                result = subprocess.run(
                    ["bash", str(script), str(env), str(output)], capture_output=True, text=True
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(output.read_text())["processing"]["watermark"]["compositionMode"],"layout_with_footer_v1")
                self.assertEqual(
                    json.loads(output.read_text())["processing"]["watermark"]["branding"], value
                )

    def test_download_reuse_integrity_and_frozen_snapshot(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "official.png"
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=red:s=128x32",
                    "-frames:v",
                    "1",
                    "-threads",
                    "1",
                    str(source),
                ],
                check=True,
            )
            content = source.read_bytes()
            asset = {
                "id": str(uuid4()),
                "sha256": hashlib.sha256(content).hexdigest(),
                "width": 128,
                "height": 32,
            }
            value = fixture(asset)
            reply = {"content": base64.b64encode(content).decode()}
            with patch("src.services.watermark_catalog.post", return_value=reply) as post:
                prepare_branding(value, root)
                prepare_branding(value, root)
                self.assertEqual(post.call_count, 1)
            with patch.dict(os.environ, {"GN_VIDEO_BRANDING_JSON": "invalid local config ignored"}):
                saved = snapshot_branding(
                    source, value["clientId"], "venue", remote=value, camera_id="camera"
                )
                self.assertEqual(saved["assets"]["sponsors"]["sha256"], asset["sha256"])
                self.assertEqual(saved["options"]["footerOpacity"], 0)
                value["revision"] = 2
                value["cameras"]["camera"] = None
                empty = snapshot_branding(
                    source, value["clientId"], "venue", remote=value, camera_id="camera"
                )
                self.assertIsNone(empty["paths"]["sponsors"])
                self.assertEqual(saved["remote_revision"], 1)
                self.assertTrue(Path(saved["paths"]["sponsors"]).exists())
                foreign = snapshot_branding(
                    source, "other", "venue", remote=fixture(asset), camera_id="camera"
                )
                self.assertIsNone(foreign["paths"]["sponsors"])
            immutable = root / "client-versions" / (asset["sha256"] + ".png")
            immutable.write_bytes(b"corrupt")
            with self.assertRaises(ValueError):
                prepare_branding(fixture(asset), root, download=False)

    def test_download_failure_does_not_replace_assets(self):
        asset = {"id": str(uuid4()), "sha256": "a" * 64, "width": 128, "height": 32}
        with tempfile.TemporaryDirectory() as folder:
            with (
                patch("src.services.watermark_catalog.post", side_effect=ValueError("offline")),
                self.assertRaises(ValueError),
            ):
                prepare_branding(fixture(asset), Path(folder))
            self.assertEqual(list(Path(folder).rglob("*.png")), [])
