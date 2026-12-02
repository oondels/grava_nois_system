"""Pixel regressions for black/white plates; all images/video are generated locally."""

import copy
import struct
import subprocess
import tempfile
import unittest
import zlib
from itertools import product
from pathlib import Path
from unittest.mock import patch

from src.config.video_branding import DEFAULTS
from src.config.watermark_layout import background_filter, box_rect, validate_layout
from src.services.watermark_catalog import snapshot_layout
from src.video.branding import compose, inspect_png
from src.video.processor import add_image_watermark, ffprobe_metadata
from tests.test_watermark_layout import fixture


class LogoBackgroundTests(unittest.TestCase):
    def test_optional_field_validation_and_snapshot_isolation(self):
        layout = fixture()
        self.assertNotIn("backgroundOpacity", validate_layout(layout)["default"]["institutional"])
        for value in (-0.1, 1.1, float("nan"), float("inf"), None, True, "1"):
            invalid = copy.deepcopy(layout)
            invalid["default"]["institutional"]["backgroundOpacity"] = value
            with self.assertRaises(ValueError):
                validate_layout(invalid)
        self.assertNotIn("backgroundColor", validate_layout(layout)["default"]["institutional"])
        for color in ("red", "#ffffff", "", None, 1, "white:drawbox=x=0"):
            invalid = copy.deepcopy(layout)
            invalid["default"]["institutional"]["backgroundColor"] = color
            with self.assertRaises(ValueError):
                validate_layout(invalid)
            with self.assertRaises(ValueError):
                background_filter(invalid["default"]["institutional"], 320, 180)
        layout["cameras"]["side"] = copy.deepcopy(layout["default"])
        layout["cameras"]["side"]["institutional"]["backgroundOpacity"] = 0.75
        layout["cameras"]["side"]["institutional"]["backgroundColor"] = "white"
        with (
            tempfile.TemporaryDirectory() as directory,
            patch("src.services.watermark_catalog.validate_bytes"),
        ):
            root = Path(directory) / "client-versions"
            root.mkdir()
            (root / ("a" * 64 + ".png")).write_bytes(b"test")
            saved, _ = snapshot_layout(layout, "side", directory)
            layout["cameras"]["side"]["institutional"]["backgroundOpacity"] = 0
            self.assertEqual(saved["placements"]["institutional"]["backgroundOpacity"], 0.75)
            layout["cameras"]["side"]["institutional"]["backgroundColor"] = "black"
            self.assertEqual(saved["placements"]["institutional"]["backgroundColor"], "white")
            self.assertNotIn("backgroundColor", layout["default"]["institutional"])
            self.assertNotIn("backgroundOpacity", layout["default"]["institutional"])

    def test_plate_and_png_alpha_are_independent_in_both_renderers(self):
        def png(path):
            def chunk(kind, data):
                return (
                    struct.pack(">I", len(data))
                    + kind
                    + data
                    + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
                )

            # Transparent sides and a visible white center, without external assets.
            row = b"\0" + b"\xff\xff\xff\0" * 10 + b"\xff" * 80 + b"\xff\xff\xff\0" * 10
            path.write_bytes(
                b"\x89PNG\r\n\x1a\n"
                + chunk(b"IHDR", struct.pack(">IIBBBBB", 40, 20, 8, 6, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress(row * 20))
                + chunk(b"IEND", b"")
            )

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, logo, output = root / "source.mp4", root / "logo.png", root / "out.mp4"
            png(logo)
            _, info = inspect_png(logo)
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=gray:s=320x180:r=12:d=1",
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
                    str(source),
                ],
                check=True,
                capture_output=True,
            )
            for vertical in (False, True):
                for alpha, color in product((0, 0.5, 1), ("black", "white")):
                    for renderer in ("combined", "layout"):
                        with self.subTest(
                            vertical=vertical, opacity=alpha, color=color, renderer=renderer
                        ):
                            placements = {
                                slot: dict(
                                    enabled=True,
                                    x=0.05 + i * 0.3,
                                    y=0.1,
                                    width=0.2,
                                    height=0.4,
                                    opacity=0.5,
                                    backgroundOpacity=alpha,
                                    backgroundColor=color,
                                )
                                for i, slot in enumerate(
                                    ("institutional", "clientBottom", "clientTop")
                                )
                            }
                            if renderer == "combined":
                                slots = ("institutional", "clientBottom", "arena")
                                snap = dict(
                                    version=3,
                                    vertical=vertical,
                                    options=dict(DEFAULTS),
                                    placements=placements,
                                    paths=dict.fromkeys(slots, str(logo)),
                                    assets=dict.fromkeys(slots, info),
                                )
                                compose(source, output, snap, crf=0, preset="ultrafast")
                            else:
                                for placement in placements.values():
                                    placement.update(imageWidth=40, imageHeight=20)
                                add_image_watermark(
                                    str(source),
                                    str(logo),
                                    str(output),
                                    secondary_watermark_path=str(logo),
                                    top_watermark_path=str(logo),
                                    crf=0,
                                    preset="ultrafast",
                                    threads=1,
                                    vertical_format=vertical,
                                    watermark_layout={"placements": placements},
                                )
                            meta = ffprobe_metadata(output)
                            width, height = (100 if vertical else 320), 180
                            self.assertEqual((meta["width"], meta["height"]), (width, height))
                            self.assertAlmostEqual(meta["duration_sec"], 1, delta=0.1)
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
                                    "-threads",
                                    "1",
                                    "-",
                                ],
                                check=True,
                                capture_output=True,
                            ).stdout
                            for placement in placements.values():
                                x, y, w, h = box_rect(placement, width, height)

                                def pixel(px, py, pixels=pixels, width=width):
                                    return pixels[(py * width + px) * 3]

                                # Full box, including space outside contain and PNG transparency.
                                base = 128 * (1 - alpha) + (255 if color == "white" else 0) * alpha
                                self.assertAlmostEqual(pixel(x + w // 2, y + 4), base, delta=4)
                                self.assertAlmostEqual(pixel(x + 1, y + h // 2), base, delta=4)
                                self.assertAlmostEqual(
                                    pixel(x + w // 2, y + h // 2), base * 0.5 + 255 * 0.5, delta=5
                                )
                                self.assertAlmostEqual(pixel(x + w // 2, y - 4), 128, delta=4)
                            audio = subprocess.run(
                                [
                                    "ffprobe",
                                    "-v",
                                    "error",
                                    "-select_streams",
                                    "a:0",
                                    "-show_entries",
                                    "stream=codec_name",
                                    "-of",
                                    "csv=p=0",
                                    str(output),
                                ],
                                check=True,
                                capture_output=True,
                                text=True,
                            ).stdout.strip()
                            self.assertEqual(audio, "aac")
