"""Tests for ProcessingWorker in multi-camera setup.

Validates that workers with separate queue_dirs operate independently
and do not cross-contaminate each other's artefacts.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.config.config_loader import reset_config_cache
from src.workers.processing_worker import ProcessingWorker


def _make_worker(
    queue_dir: Path,
    failed_dir: Path,
    *,
    light_mode: bool = True,
    client_watermark_path: Path | None = None,
) -> ProcessingWorker:
    """Create a ProcessingWorker with no retry loop."""
    return ProcessingWorker(
        queue_dir=queue_dir,
        out_wm_dir=queue_dir / "_wm_unused",
        failed_dir_highlight=failed_dir,
        watermark_path=Path("/dev/null"),
        client_watermark_path=client_watermark_path,
        scan_interval=0,
        light_mode=light_mode,
        retry_failed=False,
    )


def _place_mp4(queue_dir: Path, name: str) -> Path:
    """Create a minimal fake mp4 in queue_dir."""
    p = queue_dir / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"\x00" * 64)
    return p


def _fake_add_watermark(**kwargs):
    """Side effect for add_image_watermark: creates the output file."""
    Path(kwargs["output_path"]).write_bytes(b"fake_wm_output")


@patch("src.workers.processing_worker.add_image_watermark", side_effect=_fake_add_watermark)
@patch("src.workers.processing_worker.ffprobe_metadata", return_value={"duration_sec": 5.0})
@patch("src.workers.processing_worker.GravaNoisAPIClient")
class WorkerMultiCameraTests(unittest.TestCase):
    def setUp(self):
        reset_config_cache()
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()
        reset_config_cache()

    def test_worker_sends_unmapped_camera_snapshot(self, mock_api_cls, _ffprobe, _wm):
        client = mock_api_cls.return_value
        client.is_configured.return_value = True
        client.venue_id = "current-court"
        client.extract_clip_registration.return_value = {"clip_id": "clip", "upload_url": "https://example.test/upload"}
        client.upload_file_to_signed_url.return_value = (200, "ok", {})
        queue = self.base / "queue"
        clip = _place_mp4(queue, "highlight.mp4")
        clip.with_suffix(".json").write_text(json.dumps({
            "camera_id": "cam01", "camera_metadata_enabled": True,
            "camera_assignment_enabled": False, "capture_venue_id": "captured-court",
            "created_at": "2026-01-01T12:00:00Z", "status": "queued",
        }))
        with patch.dict(os.environ, {"DEV": ""}):
            _make_worker(queue, self.base / "failed")._scan_once()
        payload = client.register_clip_metadados.call_args.args[0]
        self.assertEqual(payload["camera_id"], "cam01")
        self.assertEqual(payload["venue_id"], "captured-court")

    def test_worker_processes_file_in_own_queue(self, mock_api_cls, _ffprobe, _wm):
        """Worker scans its own queue_dir and processes the mp4 it finds."""
        mock_api_cls.return_value.is_configured.return_value = False

        queue = self.base / "queue_raw" / "cam01"
        failed = self.base / "failed_clips" / "cam01"
        queue.mkdir(parents=True, exist_ok=True)

        mp4 = _place_mp4(queue, "highlight_cam01_test.mp4")
        worker = _make_worker(queue, failed)

        with patch.dict(os.environ, {"DEV": ""}):
            worker._scan_once()

        # File must have been consumed: either moved to upload_failed or removed
        upload_failed = failed / "upload_failed" / mp4.name
        self.assertTrue(
            upload_failed.exists() or not mp4.exists(),
            "Worker must process its own file (move to upload_failed or delete)",
        )

    def test_worker_ignores_other_camera_queue(self, mock_api_cls, _ffprobe, _wm):
        """Worker does NOT touch files belonging to a different camera's queue_dir."""
        mock_api_cls.return_value.is_configured.return_value = False

        queue_cam01 = self.base / "queue_raw" / "cam01"
        queue_cam02 = self.base / "queue_raw" / "cam02"
        failed_cam01 = self.base / "failed_clips" / "cam01"
        queue_cam01.mkdir(parents=True, exist_ok=True)
        queue_cam02.mkdir(parents=True, exist_ok=True)

        mp4_cam02 = _place_mp4(queue_cam02, "highlight_cam02_test.mp4")

        worker_cam01 = _make_worker(queue_cam01, failed_cam01)
        worker_cam01._scan_once()

        # cam02 file must be completely untouched
        self.assertTrue(mp4_cam02.exists(), "cam02 mp4 must not be moved by cam01 worker")
        sidecar_cam02 = queue_cam02 / "highlight_cam02_test.json"
        self.assertFalse(sidecar_cam02.exists(), "cam01 worker must not create cam02 sidecar")

    def test_two_workers_process_independently(self, mock_api_cls, _ffprobe, _wm):
        """Two workers each process their own file without cross-contamination."""
        mock_api_cls.return_value.is_configured.return_value = False

        queue_cam01 = self.base / "queue_raw" / "cam01"
        queue_cam02 = self.base / "queue_raw" / "cam02"
        failed_cam01 = self.base / "failed_clips" / "cam01"
        failed_cam02 = self.base / "failed_clips" / "cam02"
        queue_cam01.mkdir(parents=True, exist_ok=True)
        queue_cam02.mkdir(parents=True, exist_ok=True)

        mp4_cam01 = _place_mp4(queue_cam01, "highlight_cam01_test.mp4")
        mp4_cam02 = _place_mp4(queue_cam02, "highlight_cam02_test.mp4")

        worker_cam01 = _make_worker(queue_cam01, failed_cam01)
        worker_cam02 = _make_worker(queue_cam02, failed_cam02)

        with patch.dict(os.environ, {"DEV": ""}):
            worker_cam01._scan_once()
            worker_cam02._scan_once()

        uf_cam01 = failed_cam01 / "upload_failed" / mp4_cam01.name
        uf_cam02 = failed_cam02 / "upload_failed" / mp4_cam02.name

        self.assertTrue(
            uf_cam01.exists() or not mp4_cam01.exists(),
            "cam01 file must be processed",
        )
        self.assertTrue(
            uf_cam02.exists() or not mp4_cam02.exists(),
            "cam02 file must be processed",
        )

    def test_dev_mode_preserves_file_after_processing(self, mock_api_cls, _ffprobe, _wm):
        """In DEV mode, the mp4 and sidecar remain locally preserved."""
        mock_api_cls.return_value.is_configured.return_value = False

        queue = self.base / "queue_raw" / "cam01"
        failed = self.base / "failed_clips" / "cam01"
        queue.mkdir(parents=True, exist_ok=True)

        mp4 = _place_mp4(queue, "highlight_cam01_dev.mp4")
        worker = _make_worker(queue, failed)

        with patch.dict(os.environ, {"DEV": "true"}):
            worker._scan_once()

        self.assertTrue(mp4.exists(), "DEV mode: mp4 must remain in queue")
        sidecar = queue / "highlight_cam01_dev.json"
        self.assertTrue(sidecar.exists(), "DEV mode: sidecar must remain in queue")
        meta = json.loads(sidecar.read_text())
        self.assertEqual(meta.get("status"), "dev_local_preserved")

    def test_no_api_moves_file_to_upload_failed(self, mock_api_cls, _ffprobe, _wm):
        """Without API configured, processed file is moved to upload_failed/."""
        mock_api_cls.return_value.is_configured.return_value = False

        queue = self.base / "queue_raw" / "cam02"
        failed = self.base / "failed_clips" / "cam02"
        queue.mkdir(parents=True, exist_ok=True)

        mp4 = _place_mp4(queue, "highlight_cam02_noapitest.mp4")
        worker = _make_worker(queue, failed)

        with patch.dict(os.environ, {"DEV": "", "API_BASE_URL": ""}):
            worker._scan_once()

        upload_failed_path = failed / "upload_failed" / mp4.name
        self.assertTrue(upload_failed_path.exists(), "File must land in upload_failed/ when no API")
        self.assertFalse(mp4.exists(), "Original mp4 must be removed from queue")

    def test_upload_failed_sidecar_has_camera_context(self, mock_api_cls, _ffprobe, _wm):
        """Sidecar moved to upload_failed must retain file_name with camera_id."""
        mock_api_cls.return_value.is_configured.return_value = False

        queue = self.base / "queue_raw" / "cam03"
        failed = self.base / "failed_clips" / "cam03"
        queue.mkdir(parents=True, exist_ok=True)

        mp4 = _place_mp4(queue, "highlight_cam03_sidecar.mp4")
        worker = _make_worker(queue, failed)

        with patch.dict(os.environ, {"DEV": "", "API_BASE_URL": ""}):
            worker._scan_once()

        sidecar_path = failed / "upload_failed" / "highlight_cam03_sidecar.json"
        self.assertTrue(sidecar_path.exists(), "Sidecar must be moved alongside mp4")
        meta = json.loads(sidecar_path.read_text())
        self.assertIn("cam03", meta["file_name"], "Sidecar file_name must include camera_id")

    def test_hq_mode_composes_once_and_thumbnails_final(self, mock_api_cls, _ffprobe, _wm):
        mock_api_cls.return_value.is_configured.return_value = False
        queue = self.base / "queue"
        clip = _place_mp4(queue, "hq.mp4")
        worker = _make_worker(queue, self.base / "failed", light_mode=False)
        def encode(source, output, snapshot, **kwargs):
            Path(output).write_bytes(b"final-composition")
        def thumbnail(source, output):
            self.assertEqual(Path(source).read_bytes(), b"final-composition")
            Path(output).write_bytes(b"jpeg")
        with patch("src.video.branding.snapshot_branding", return_value={"paths": {}}), patch(
            "src.video.branding.compose", side_effect=encode
        ) as compose, patch("src.workers.processing_worker.generate_thumbnail", side_effect=thumbnail) as thumb, patch.dict(
            os.environ, {"DEV": "true", "GN_HQ_PRESET": "medium"}
        ):
            worker._scan_once()
            worker._process_one(clip, clip.with_suffix(".json"))
        self.assertEqual(compose.call_count, 1)
        self.assertEqual(compose.call_args.kwargs["preset"], "medium")
        self.assertEqual(thumb.call_count, 1)
        _wm.assert_not_called()
        sidecar = json.loads(clip.with_suffix(".json").read_text())
        self.assertEqual(sidecar["final_size_bytes"], len(b"final-composition"))

    def test_light_mode_copies_without_watermark_or_thumbnail(self, mock_api_cls, _ffprobe, _wm):
        queue = self.base / "queue"
        clip = _place_mp4(queue, "light.mp4")
        worker = _make_worker(queue, self.base / "failed", light_mode=True)
        with patch("src.video.branding.compose") as compose, patch(
            "src.workers.processing_worker.generate_thumbnail"
        ) as thumb, patch("src.video.branding.snapshot_branding") as snapshot, patch.dict(os.environ, {"DEV": "true"}):
            worker._scan_once()
        compose.assert_not_called()
        snapshot.assert_not_called()
        thumb.assert_not_called()
        _wm.assert_not_called()
        self.assertEqual(clip.read_bytes(), (worker.out_wm_dir / clip.name).read_bytes())


if __name__ == "__main__":
    unittest.main()
