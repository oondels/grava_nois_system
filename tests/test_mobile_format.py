from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from src.config.config_loader import reset_config_cache
from src.video.processor import add_image_watermark
from src.workers.processing_worker import ProcessingWorker


class VerticalFormatTests(unittest.TestCase):
    """Testes para VERTICAL_FORMAT: crop 9:16 sem scale forçado."""

    def _create_dummy_file(self, path: Path) -> None:
        path.write_bytes(b"dummy")

    def _run_watermark(self, **kwargs):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            input_video = base / "input.mp4"
            watermark = base / "watermark.png"
            output = base / "output.mp4"
            self._create_dummy_file(input_video)
            self._create_dummy_file(watermark)
            if kwargs.pop("client_logos", False):
                for name, argument in (
                    ("client.png", "secondary_watermark_path"),
                    ("top.png", "top_watermark_path"),
                ):
                    logo = base / name
                    self._create_dummy_file(logo)
                    kwargs[argument] = str(logo)

            with patch("src.video.processor.ffprobe_metadata", return_value=kwargs.pop("meta")), \
                 patch("src.video.processor.subprocess.run") as mock_run:
                add_image_watermark(
                    input_path=str(input_video),
                    watermark_path=str(watermark),
                    output_path=str(output),
                    **kwargs,
                )
                cmd = mock_run.call_args[0][0]
                return " ".join(cmd)

    def test_vertical_format_applies_crop_filter(self) -> None:
        """vertical_format=True insere crop=ih*9/16:ih no filter_complex."""
        meta = {"codec": "h264", "width": 1920, "height": 1080, "fps": 30.0, "duration_sec": 10.0}
        cmd_str = self._run_watermark(vertical_format=True, meta=meta)
        self.assertIn("crop=ih*9/16:ih:(iw-ih*9/16)/2:0", cmd_str)

    def test_vertical_format_no_forced_scale(self) -> None:
        """vertical_format=True não força scale para 1080x1920 — apenas crop."""
        meta = {"codec": "h264", "width": 1920, "height": 1080, "fps": 30.0, "duration_sec": 10.0}
        cmd_str = self._run_watermark(vertical_format=True, meta=meta)
        self.assertNotIn("scale=1080:1920", cmd_str)
        self.assertNotIn("scale=-2:720", cmd_str)

    def test_vertical_format_false_no_crop(self) -> None:
        """vertical_format=False não insere crop."""
        meta = {"codec": "h264", "width": 1920, "height": 1080, "fps": 30.0, "duration_sec": 10.0}
        cmd_str = self._run_watermark(vertical_format=False, meta=meta)
        self.assertNotIn("crop=ih*9/16", cmd_str)

    def test_no_mobile_format_param(self) -> None:
        """add_image_watermark não aceita mais mobile_format — verificação de assinatura."""
        import inspect
        sig = inspect.signature(add_image_watermark)
        self.assertNotIn("mobile_format", sig.parameters)

    def test_client_logos_stay_in_left_corners_in_both_formats(self) -> None:
        for vertical in (False, True):
            with self.subTest(vertical=vertical):
                cmd = self._run_watermark(
                    vertical_format=vertical,
                    client_logos=True,
                    margin=24,
                    rel_width=0.20,
                    meta={"width": 1280, "height": 720},
                )
                self.assertIn("[v1][wm2]overlay=x=24:y=main_h-overlay_h-24[v2]", cmd)
                self.assertIn("[v2][wm_top]overlay=x=24:y=24[v]", cmd)
                primary_width = 81 if vertical else 256
                top_width = 56 if vertical else 179
                bottom_width = 85 if vertical else 268
                self.assertIn(f"[1:v]scale={primary_width}:-1", cmd)
                self.assertIn(f"[2:v]scale={bottom_width}:-1", cmd)
                self.assertIn(f"[3:v]scale={top_width}:-1", cmd)
                self.assertIn("x=(main_w-overlay_w)/2:y=" + ("57" if vertical else "main_h-overlay_h-24"), cmd)


class WorkerBrandingCompatibilityTests(unittest.TestCase):
    """Existing v2 snapshots survive the new branding rollout."""

    def setUp(self) -> None:
        reset_config_cache()

    def tearDown(self) -> None:
        reset_config_cache()

    def _make_worker(self, base: Path, light_mode: bool) -> ProcessingWorker:
        return ProcessingWorker(
            queue_dir=base / "queue_raw",
            out_wm_dir=base / "highlights_wm",
            failed_dir_highlight=base / "failed_clips",
            watermark_path=Path("/dev/null"),
            client_watermark_path=base / "client.png",
            client_top_watermark_path=base / "top.png",
            scan_interval=0,
            light_mode=light_mode,
            retry_failed=False,
        )

    def _place_mp4_with_sidecar(self, queue: Path, name: str) -> Path:
        queue.mkdir(parents=True, exist_ok=True)
        mp4 = queue / name
        mp4.write_bytes(b"\x00" * 64)
        meta = {
            "type": "highlight_raw",
            "file_name": name,
            "size_bytes": 64,
            "sha256": None,
            "status": "queued",
            "attempts": 0,
            "meta": {"width": 1920, "height": 1080, "fps": 30.0, "duration_sec": 10.0},
        }
        (queue / f"{mp4.stem}.json").write_text(json.dumps(meta))
        return mp4

    def test_retry_uses_persisted_layout_and_crop_snapshot(self):
        from src.config.config_loader import OperationalConfig
        from tests.test_watermark_layout import fixture
        config = OperationalConfig()
        config.processing.watermark.layout = fixture()
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            worker = self._make_worker(base, light_mode=True)
            mp4 = self._place_mp4_with_sidecar(worker.queue_dir, 'test.mp4')
            sidecar = mp4.with_suffix('.json')
            snapshot = {'placements': fixture()['default']}
            paths = {'institutional': 'original.png', 'clientBottom': 'bottom.png', 'clientTop': 'top.png'}
            data = json.loads(sidecar.read_text())
            data['watermark_snapshot'] = {'layout': snapshot, 'paths': paths, 'verticalFormat': False}
            sidecar.write_text(json.dumps(data))
            with patch('src.workers.processing_worker.get_effective_config', return_value=config), patch('src.services.watermark_catalog.snapshot_layout', return_value=(snapshot, paths)) as prepare, patch('src.workers.processing_worker.add_image_watermark', side_effect=RuntimeError('encode interrupted')) as encode:
                with self.assertRaisesRegex(RuntimeError, 'encode interrupted'):
                    worker._process_one(mp4, sidecar)
                self.assertIn('watermark_snapshot', json.loads(sidecar.read_text()))
                config.processing.vertical_format = True
                config.processing.watermark.layout['default']['institutional']['opacity'] = .2
                with self.assertRaisesRegex(RuntimeError, 'encode interrupted'):
                    worker._process_one(mp4, sidecar)
                prepare.assert_not_called()
                self.assertFalse(encode.call_args.kwargs['vertical_format'])
                self.assertEqual(encode.call_args.kwargs['watermark_layout']['placements']['institutional']['opacity'], .6)
                self.assertEqual(encode.call_args.kwargs['watermark_path'], 'original.png')

    def test_interrupted_new_encode_reuses_frozen_policy_after_config_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            worker = self._make_worker(Path(tmp), light_mode=False)
            clip = self._place_mp4_with_sidecar(worker.queue_dir, "new.mp4")
            sidecar = clip.with_suffix(".json")
            with patch("src.video.branding.snapshot_branding", return_value={"version": 1}) as freeze, patch(
                "src.video.branding.compose", side_effect=RuntimeError("interrupted")
            ) as encode:
                with self.assertRaisesRegex(RuntimeError, "interrupted"):
                    worker._process_one(clip, sidecar)
                worker.light_mode = True
                with self.assertRaisesRegex(RuntimeError, "interrupted"):
                    worker._process_one(clip, sidecar)
                freeze.assert_called_once()
                self.assertEqual(encode.call_count, 2)
                self.assertFalse(json.loads(sidecar.read_text())["media_policy"]["light_mode"])


if __name__ == "__main__":
    unittest.main()
