"""Branding contracts with generated pixels, synthetic clips and isolated delivery."""

import hashlib
import json
import os
import shutil
import struct
import subprocess
import tempfile
import unittest
import zlib
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock, patch

from src.bootstrap.deferred_runtime import DeferredRuntime
from src.config.config_loader import OperationalConfig, reset_config_cache
from src.config.video_branding import DEFAULTS, select_branding, validate_options
from src.domain.capture import CameraId
from src.domain.delivery import ClipJob, ClipJobState
from src.infrastructure.filesystem.deferred_repository import DeferredJobRepository, exclusive_file
from src.infrastructure.media.deferred_media import DeferredMedia
from src.video.branding import compose, geometry, inspect_png, snapshot_branding
from src.video.processor import ffprobe_metadata
from src.workers.processing_worker import ProcessingWorker


def png(path, width=32, height=16, rgba=(255, 0, 0, 255)):
    def chunk(kind, data):
        return (
            struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        )

    raw = (b"\0" + bytes(rgba) * width) * height
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )
    return path


def config(**default):
    return {
        "GN_VIDEO_BRANDING_JSON": json.dumps(
            {"version": 1, "clientId": "client", "default": default}
        )
    }


class BrandingConfigurationTests(unittest.TestCase):
    def test_scope_and_venue_override_do_not_leak_customer_marks(self):
        data = {
            "version": 1,
            "clientId": "a",
            "default": {"arena": "a.png", "sponsors": "s.png"},
            "venues": {"second": {"arena": "b.png"}},
        }
        with patch.dict(os.environ, {"GN_VIDEO_BRANDING_JSON": json.dumps(data)}):
            self.assertEqual(select_branding("a", "first")["sponsors"], "s.png")
            self.assertNotIn("sponsors", select_branding("a", "second"))
            for client, venue in (("other", "first"), (None, "first"), ("a", None)):
                self.assertEqual(select_branding(client, venue), {"options": DEFAULTS})

    def test_geometry_overlays_footer_without_changing_frame_dimensions(self):
        for w, h in ((1920, 1080), (1280, 720), (640, 480), (720, 1280)):
            with self.subTest(w=w, h=h):
                boxes = geometry(w, h, DEFAULTS, True)
                self.assertEqual(boxes["width"], w)
                self.assertEqual(boxes["height"], h)
                self.assertEqual(boxes["height"] % 2, 0)
                self.assertEqual(boxes["sponsors"][1], h - boxes["footer"])
                self.assertGreater(boxes["arena"][0], w / 2)
                self.assertEqual(geometry(w, h, DEFAULTS, False)["height"], h)

    def test_reference_footer_occupies_last_80_of_576_rows(self):
        boxes = geometry(1024, 576, DEFAULTS, True)
        self.assertEqual((boxes["width"], boxes["height"]), (1024, 576))
        self.assertEqual(boxes["sponsors"], (0, 496, 1024, 80))

    def test_invalid_options_cannot_inject_filters_or_unbounded_geometry(self):
        for options in (
            {"background": "black;movie=x"},
            {"logoWidth": True},
            {"footerHeight": 2},
            {"margin": float("nan")},
            {"unknown": 1},
        ):
            with self.subTest(options=options), self.assertRaises(ValueError):
                validate_options(options)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg unavailable")
class BrandingMediaTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.logo = png(self.root / "official.png")
        self.arena = png(self.root / "arena.png", 10, 40, (0, 255, 0, 180))
        self.sponsors = png(self.root / "sponsors.png", 240, 20, (0, 0, 255, 255))
        reset_config_cache()
        self.addCleanup(reset_config_cache)

    def test_unified_layout_keeps_three_slots_and_footer_vertical(self):
        from uuid import uuid4

        from src.video.branding import freeze_asset

        assets = {}
        for slot, path in (
            ("institutional", self.logo),
            ("clientBottom", self.logo),
            ("clientTop", self.arena),
        ):
            _, info = freeze_asset(path, self.root)
            assets[slot] = {"id": str(uuid4()), **info}
        placements = {
            slot: {
                "enabled": True,
                "x": i * 0.3,
                "y": 0.2,
                "width": 0.2,
                "height": 0.2,
                "opacity": 0.7,
            }
            for i, slot in enumerate(assets)
        }
        layout = {
            "version": 2,
            "clientEnabled": True,
            "assets": assets,
            "default": placements,
            "cameras": {},
        }
        _, banner = freeze_asset(self.sponsors, self.root)
        remote = {
            "version": 1,
            "clientId": str(uuid4()),
            "revision": 1,
            "footerHeight": 0.15,
            "cameras": {"camera": {"id": str(uuid4()), **banner}},
        }
        snap = snapshot_branding(
            self.logo,
            remote["clientId"],
            "venue",
            catalog=layout,
            remote=remote,
            camera_id="camera",
            composition_mode="layout_with_footer_v1",
            vertical=True,
        )
        self.assertEqual(snap["version"], 3)
        self.assertEqual(len([p for p in snap["paths"].values() if p]), 4)
        target = self.root / "unified.mp4"
        compose(self.source(), target, snap, preset="ultrafast")
        from src.video.processor import ffprobe_metadata

        meta = ffprobe_metadata(target)
        self.assertEqual((meta["width"], meta["height"]), (100, 180))
        frame = subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-i",
                str(target),
                "-frames:v",
                "1",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "rgb24",
                "-",
            ],
            check=True,
            capture_output=True,
        ).stdout

        def pixel(x, y):
            offset = (y * 100 + x) * 3
            return tuple(frame[offset : offset + 3])

        red = pixel(10, 54)
        self.assertGreater(red[0], red[1] + 40)
        blue = pixel(50, 166)
        self.assertGreater(blue[2], blue[0] + 80)
        background = pixel(50, 110)
        self.assertLess(max(background) - min(background), 10)

        placements["clientBottom"]["y"] = 0.75
        with self.assertRaisesRegex(ValueError, "footer_overlap"):
            snapshot_branding(
                self.logo,
                remote["clientId"],
                "venue",
                catalog=layout,
                remote=remote,
                camera_id="camera",
                composition_mode="layout_with_footer_v1",
            )

    def snapshot(self, **options):
        with patch.dict(os.environ, config(arena="arena.png", sponsors="sponsors.png", **options)):
            return snapshot_branding(self.logo, "client", "venue")

    def source(self, width=320, height=180):
        target = self.root / f"source-{width}.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                f"color=gray:s={width}x{height}:r=12:d=1",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:duration=1",
                "-c:v",
                "libx264",
                "-threads",
                "1",
                "-c:a",
                "aac",
                "-shortest",
                str(target),
            ],
            check=True,
            capture_output=True,
            timeout=30,
        )
        return target

    def test_freeze_survives_revision_change_and_rejects_invalid_optional_assets(self):
        before = self.snapshot()
        png(self.arena, rgba=(1, 2, 3, 255))
        after = self.snapshot()
        self.assertNotEqual(before["assets"]["arena"], after["assets"]["arena"])
        self.assertTrue(Path(before["paths"]["arena"]).exists())
        self.arena.write_bytes(b"invalid")
        self.sponsors.unlink()
        incomplete = self.snapshot()
        self.assertIsNone(incomplete["paths"]["arena"])
        self.assertIsNone(incomplete["paths"]["sponsors"])
        with patch.dict(os.environ, config(arena="../other-client.png")):
            self.assertIsNone(snapshot_branding(self.logo, "client", "venue")["paths"]["arena"])
        self.logo.unlink()
        with self.assertRaisesRegex(ValueError, "institutional"):
            self.snapshot()

    def test_valid_header_with_broken_pixels_is_rejected(self):
        self.arena.write_bytes(self.arena.read_bytes()[:33])
        with self.assertRaises((ValueError, subprocess.SubprocessError)):
            inspect_png(self.arena)

    def test_missing_mandatory_logo_defers_error_until_after_replay_preservation(self):
        runtime = DeferredRuntime.__new__(DeferredRuntime)
        runtime.identity = {"client_id": "client", "venue_id": "venue"}
        runtime.watermarks = (self.root / "missing.png", None, None)
        runtime.dev_mode = True
        with patch(
            "src.bootstrap.deferred_runtime.get_effective_config", return_value=OperationalConfig()
        ):
            policy = runtime.policy()
        self.assertTrue(policy["branding_error"])
        self.assertIsNone(policy["watermark"])

    def test_catalog_bound_does_not_evict_referenced_assets(self):
        snapshot = self.snapshot()
        versions = self.root / "client-versions"
        for i in range(125):
            (versions / f"unused-{i}.png").touch()
        png(self.arena, rgba=(22, 33, 44, 255))
        updated = self.snapshot()
        self.assertIsNone(updated["paths"]["arena"])
        self.assertTrue(Path(snapshot["paths"]["arena"]).is_file())

    def test_catalog_references_and_disabled_customer_marks(self):
        before = self.snapshot()
        catalog = {"assets": {"clientTop": before["assets"]["arena"]}}
        with patch.dict(os.environ, config(arena="catalog:clientTop")):
            snap = snapshot_branding(self.logo, "client", "venue", catalog=catalog)
            self.assertEqual(snap["assets"]["arena"], before["assets"]["arena"])
            disabled = snapshot_branding(
                self.logo, "client", "venue", catalog=catalog, client_enabled=False
            )
            self.assertIsNone(disabled["paths"]["arena"])

    def test_real_geometry_audio_timing_and_pixels_at_three_resolutions(self):
        snapshot = self.snapshot(options={"logoOpacity": 1, "backgroundOpacity": 1})
        for w, h in ((320, 180), (640, 480), (1024, 576)):
            source = self.source(w, h)
            output = self.root / f"final-{w}.mp4"
            compose(source, output, snapshot, preset="ultrafast")
            original, final = ffprobe_metadata(source), ffprobe_metadata(output)
            boxes = geometry(w, h, snapshot["options"], True)
            self.assertEqual((final["width"], final["height"]), (w, boxes["height"]))
            self.assertAlmostEqual(original["duration_sec"], final["duration_sec"], delta=0.05)
            self.assertEqual(original["fps"], final["fps"])
            audio = []
            for path in (source, output):
                audio.append(
                    subprocess.run(
                        [
                            "ffmpeg",
                            "-v",
                            "error",
                            "-i",
                            str(path),
                            "-map",
                            "0:a",
                            "-c",
                            "copy",
                            "-f",
                            "hash",
                            "-",
                        ],
                        check=True,
                        capture_output=True,
                    ).stdout
                )
            self.assertEqual(audio[0], audio[1])
            pixels = subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-i",
                    str(output),
                    "-frames:v",
                    "1",
                    "-f",
                    "rawvideo",
                    "-pix_fmt",
                    "rgb24",
                    "-",
                ],
                check=True,
                capture_output=True,
            ).stdout

            def pixel(x, y, pixels=pixels, w=w):
                return pixels[(y * w + x) * 3 : (y * w + x) * 3 + 3]

            for slot, channel in (("institutional", 0), ("arena", 1), ("sponsors", 2)):
                x, y, bw, bh = boxes[slot]
                value = pixel(x + bw // 2, y + bh // 2)
                self.assertGreater(
                    value[channel], max(value[(channel + 1) % 3], value[(channel + 2) % 3]) + 40
                )
            self.assertLess(max(pixel(w // 2, h // 2)) - min(pixel(w // 2, h // 2)), 8)
            # Full-width opaque footer replaces the scene, including outside the PNG.
            self.assertLess(max(pixel(1, h - 2)), 35)
            self.assertGreater(min(pixel(w // 2, boxes["footer_y"] - 3)), 100)

    def test_existing_v1_snapshot_keeps_extended_footer(self):
        snapshot = self.snapshot(options={"footerHeight": 0.15, "footerPadding": 0.01})
        snapshot["version"] = 1
        source = self.source()
        final = self.root / "legacy-extended.mp4"
        compose(source, final, snapshot, preset="ultrafast")
        self.assertEqual(ffprobe_metadata(final)["height"], 208)

    def test_light_deferred_is_byte_identical_without_thumbnail(self):
        source = self.source()
        repo = DeferredJobRepository(self.root / "jobs")
        job = ClipJob(
            "light",
            CameraId("cam"),
            "artifacts/source.mp4",
            datetime.now(UTC),
            schema_version=3,
            details={"policy": {"media_policy_version": 1, "light_mode": True}},
        )
        local = repo.artifact(job, job.source_location)
        local.parent.mkdir(parents=True)
        shutil.copyfile(source, local)
        media = DeferredMedia(repo, Mock())
        with patch.object(media, "run") as run:
            media.watermark(job, 0)
            ready = replace(
                job, artifact_location="artifacts/final.mp4", state=ClipJobState.WATERMARKED
            )
            media.thumbnail(ready, 0)
        run.assert_not_called()
        self.assertEqual(
            source.read_bytes(), repo.artifact(ready, ready.artifact_location).read_bytes()
        )
        self.assertFalse(local.with_name("thumbnail.jpg").exists())

    def test_worker_upload_metadata_matches_final_and_retry_does_not_recompose(self):
        source = self.source()
        queue = self.root / "queue"
        queue.mkdir()
        clip = queue / "replay.mp4"
        shutil.copyfile(source, clip)
        sidecar = clip.with_suffix(".json")
        sidecar.write_text(json.dumps({"capture_venue_id": "venue", "capture_client_id": "client"}))
        worker = ProcessingWorker(
            queue,
            self.root / "final",
            self.root / "failed",
            self.logo,
            light_mode=False,
            retry_failed=False,
        )
        api = Mock(venue_id="venue")
        api.is_configured.return_value = True
        api.register_clip_metadados.return_value = {}
        api.finalize_clip_uploaded.return_value = {"status": "uploaded"}
        api.extract_clip_registration.return_value = {
            "clip_id": "id",
            "upload_url": "https://example.invalid/upload",
        }
        api.upload_file_to_signed_url.side_effect = RuntimeError("simulated offline")
        with (
            patch.dict(
                os.environ, {**config(arena="arena.png", sponsors="sponsors.png"), "DEV": "false"}
            ),
            patch("src.workers.processing_worker.GravaNoisAPIClient", return_value=api),
        ):
            worker._process_one(clip, sidecar)
            pending = self.root / "failed/upload_failed/replay.mp4"
            metadata = json.loads(pending.with_suffix(".json").read_text())
            self.assertTrue(pending.with_suffix(".jpg").exists())
            payload = api.register_clip_metadados.call_args.args[0]
            self.assertEqual(
                payload["meta"], {**ffprobe_metadata(pending), "size_bytes": pending.stat().st_size}
            )
            self.assertEqual(payload["sha256"], hashlib.sha256(pending.read_bytes()).hexdigest())
            self.assertEqual(metadata["final_size_bytes"], pending.stat().st_size)
            with patch("src.video.branding.compose") as encode:
                worker._process_one(pending, pending.with_suffix(".json"))
            encode.assert_not_called()
            self.assertTrue(pending.exists(), "failed retry must preserve the processed replay")
            api.upload_file_to_signed_url.side_effect = None
            api.upload_file_to_signed_url.return_value = (200, "ok", {"etag": "fixture"})
            worker._process_one(pending, pending.with_suffix(".json"))
            receipt = api.finalize_clip_uploaded.call_args.kwargs
            self.assertEqual(receipt["size_bytes"], metadata["final_size_bytes"])
            self.assertEqual(receipt["sha256"], metadata["final_sha256"])
            self.assertFalse(pending.exists())
            self.assertFalse(pending.with_suffix(".jpg").exists())

    def test_deferred_normal_uses_job_assets_and_final_thumbnail(self):
        source = self.source()
        snapshot = self.snapshot()
        repo = DeferredJobRepository(self.root / "normal-jobs")
        policy = {
            "media_policy_version": 1,
            "light_mode": False,
            "branding": snapshot,
            "crf": 18,
            "preset": "ultrafast",
            "vertical_format": True,
        }
        job = ClipJob(
            "normal",
            CameraId("cam"),
            "artifacts/source.mp4",
            datetime.now(UTC),
            schema_version=3,
            details={"policy": policy},
        )
        local = repo.artifact(job, job.source_location)
        local.parent.mkdir(parents=True)
        shutil.copyfile(source, local)
        for key, slot in (
            ("watermark", "institutional"),
            ("client_watermark", "sponsors"),
            ("top_watermark", "arena"),
        ):
            policy[key] = f"assets/{key}.png"
            target = repo.artifact(job, policy[key])
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(snapshot["paths"][slot], target)
        media = DeferredMedia(repo, Mock())
        with exclusive_file(self.root / "media.lock") as lock:
            metadata = media.watermark(job, lock)
            ready = replace(job, artifact_location="artifacts/final.mp4")
            media.thumbnail(ready, lock)
        self.assertEqual(metadata["width"], 320)
        self.assertEqual(metadata["height"], 180)
        thumb = repo.artifact(ready, "artifacts/thumbnail.jpg")
        self.assertEqual(ffprobe_metadata(thumb)["height"], metadata["height"])

    def test_deferred_unified_uses_four_job_assets_and_final_thumbnail(self):
        source = self.source()
        snapshot = self.snapshot()
        snapshot["version"] = 3
        snapshot["vertical"] = True
        snapshot["paths"]["clientBottom"] = snapshot["paths"]["institutional"]
        snapshot["assets"]["clientBottom"] = snapshot["assets"]["institutional"]
        snapshot["placements"] = {
            slot: {
                "x": i * 0.3,
                "y": 0.1,
                "width": 0.2,
                "height": 0.2,
                "opacity": 1,
                "enabled": True,
            }
            for i, slot in enumerate(("institutional", "clientBottom", "clientTop"))
        }
        repo = DeferredJobRepository(self.root / "normal-jobs")
        policy = {
            "media_policy_version": 1,
            "light_mode": False,
            "branding": snapshot,
            "crf": 18,
            "preset": "ultrafast",
            "vertical_format": True,
        }
        job = ClipJob(
            "normal",
            CameraId("cam"),
            "artifacts/source.mp4",
            datetime.now(UTC),
            schema_version=3,
            details={"policy": policy},
        )
        local = repo.artifact(job, job.source_location)
        local.parent.mkdir(parents=True)
        shutil.copyfile(source, local)
        for key, slot in (
            ("watermark", "institutional"),
            ("client_watermark", "sponsors"),
            ("top_watermark", "arena"),
            ("bottom_watermark", "clientBottom"),
        ):
            policy[key] = f"assets/{key}.png"
            target = repo.artifact(job, policy[key])
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(snapshot["paths"][slot], target)
        media = DeferredMedia(repo, Mock())
        with exclusive_file(self.root / "media.lock") as lock:
            metadata = media.watermark(job, lock)
            ready = replace(job, artifact_location="artifacts/final.mp4")
            media.thumbnail(ready, lock)
        self.assertEqual(metadata["width"], 100)
        self.assertEqual(metadata["height"], 180)
        thumb = repo.artifact(ready, "artifacts/thumbnail.jpg")
        self.assertEqual(ffprobe_metadata(thumb)["height"], metadata["height"])

    def test_missing_optional_assets_keeps_full_frame_without_audio(self):
        source = self.source()
        silent = self.root / "silent.mp4"
        subprocess.run(
            ["ffmpeg", "-v", "error", "-i", str(source), "-c:v", "copy", "-an", str(silent)],
            check=True,
            capture_output=True,
        )
        self.arena.unlink()
        self.sponsors.unlink()
        snapshot = self.snapshot()
        final = self.root / "no-optional.mp4"
        compose(silent, final, snapshot, preset="ultrafast")
        self.assertEqual(ffprobe_metadata(final), ffprobe_metadata(silent))
