#!/usr/bin/env python3
"""Offline synthetic branding preview; never reads dotenv, cameras or real queues."""

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    root = args.output.resolve()
    root.mkdir(parents=True, exist_ok=False)
    path = os.environ.get("PATH", os.defpath)
    os.environ.clear()
    os.environ.update(
        PATH=path, GN_LOG_DIR=str(root / "logs"), GN_CONFIG_PATH=str(root / "absent.json")
    )
    import dotenv

    dotenv.load_dotenv = lambda *args, **kwargs: False
    repo = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(repo))
    from src.video.branding import compose, snapshot_branding
    from src.video.processor import ffprobe_metadata, generate_thumbnail

    def run(*command):
        subprocess.run(["ffmpeg", "-v", "error", "-nostdin", *command], check=True, timeout=60)

    assets = root / "demonstration-assets"
    assets.mkdir()
    shutil.copyfile(repo / "files/replay_grava_nois_wm.png", assets / "official.png")
    for name, size, text, font_size in (
        ("arena", "320x140", "ARENA DEMO", "32"),
        (
            "sponsors",
            "1280x100",
            "PATROCINADOR A     |     PATROCINADOR B     |     PATROCINADOR C",
            "27",
        ),
    ):
        run(
            "-f",
            "lavfi",
            "-i",
            f"color=c=0x183528:s={size}",
            "-vf",
            f"drawtext=text='{text}':fontcolor=white:fontsize={font_size}:x=(w-tw)/2:y=(h-th)/2",
            "-frames:v",
            "1",
            "-threads",
            "1",
            str(assets / (name + ".png")),
        )
    os.environ["GN_VIDEO_BRANDING_JSON"] = json.dumps(
        {
            "version": 1,
            "clientId": "demonstration-only",
            "default": {"arena": "arena.png", "sponsors": "sponsors.png"},
        }
    )
    snapshot = snapshot_branding(assets / "official.png", "demonstration-only", "synthetic-court")
    report = {
        "kind": "synthetic demonstration; no camera/hardware qualification",
        "platform": platform.platform(),
        "processor": platform.machine(),
        "cases": [],
    }
    for width, height in ((1024, 576), (640, 480)):
        before = root / f"before-{width}x{height}.mp4"
        after = root / f"after-{width}x{height}.mp4"
        run(
            "-f",
            "lavfi",
            "-i",
            f"testsrc2=size={width}x{height}:rate=24:duration=3",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=3",
            "-vf",
            "drawtext=text='DEMONSTRACAO - VIDEO SINTETICO':"
            "fontcolor=white:fontsize=20:x=(w-tw)/2:y=h/2",
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "18",
            "-threads",
            "1",
            "-c:a",
            "aac",
            "-shortest",
            str(before),
        )
        started = time.monotonic()
        compose(before, after, snapshot, threads=1)
        elapsed = time.monotonic() - started
        for clip in (before, after):
            generate_thumbnail(clip, clip.with_suffix(".jpg"))
        report["cases"].append(
            {
                "input": ffprobe_metadata(before),
                "output": ffprobe_metadata(after),
                "encode_seconds": round(elapsed, 3),
                "threads": 1,
                "preset": "medium",
                "crf": 18,
                "size_bytes": after.stat().st_size,
                "sha256": hashlib.sha256(after.read_bytes()).hexdigest(),
            }
        )
    (root / "validation.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
