"""Fixed arena branding, bounded PNG assets and a single FFmpeg encode pass."""

import hashlib
import os
import struct
import subprocess
import tempfile
from collections import OrderedDict
from pathlib import Path
from threading import RLock

from src.config.video_branding import select_branding, validate_options
from src.utils.logger import logger

MAX_BYTES = 2 * 1024 * 1024
_verified = OrderedDict()
_lock = RLock()


def inspect_png(path):
    """Bound allocation before decoding; cache only hashes, never image pixels."""
    path = Path(path)
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_BYTES:
        raise ValueError("branding_invalid_asset")
    content = path.read_bytes()
    if len(content) < 24 or len(content) > MAX_BYTES or content[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("branding_invalid_png")
    width, height = struct.unpack(">II", content[16:24])
    if not 1 <= width <= 4096 or not 1 <= height <= 4096 or width * height > 4194304:
        raise ValueError("branding_asset_dimensions")
    offset = 8
    while offset + 12 <= len(content):
        length = struct.unpack(">I", content[offset : offset + 4])[0]
        if content[offset + 4 : offset + 8] == b"acTL":
            raise ValueError("branding_animated_png_not_allowed")
        offset += length + 12
        if offset > len(content):
            raise ValueError("branding_invalid_png_chunk")
    digest = hashlib.sha256(content).hexdigest()
    with _lock:
        if digest not in _verified:
            # Decode every new revision, rejecting valid headers with broken pixel data.
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-xerror",
                    "-threads",
                    "1",
                    "-i",
                    str(path),
                    "-frames:v",
                    "1",
                    "-f",
                    "null",
                    "-",
                ],
                check=True,
                capture_output=True,
                timeout=15,
            )
            _verified[digest] = True
            if len(_verified) > 64:
                _verified.popitem(last=False)
        _verified.move_to_end(digest)
    return content, {"sha256": digest, "width": width, "height": height}


def freeze_asset(path, directory):
    """Reuse the existing immutable catalog, so queued clips survive logo updates."""
    content, info = inspect_png(path)
    if Path(path).parent.name == "client-versions" and Path(path).stem != info["sha256"]:
        raise ValueError("branding_catalog_integrity")
    versions = Path(directory) / "client-versions"
    if Path(directory).is_symlink() or versions.is_symlink():
        raise ValueError("branding_symlink")
    versions.mkdir(parents=True, exist_ok=True)
    target = versions / (info["sha256"] + ".png")
    if target.is_symlink():
        raise ValueError("branding_symlink")
    if target.exists():
        if target.read_bytes() != content:
            raise ValueError("branding_catalog_integrity")
    else:
        # Never evict catalog images: pending legacy/v3 jobs may reference them.
        revisions = list(versions.glob("*.png"))
        if (
            len(revisions) >= 128
            or sum(p.stat().st_size for p in revisions) + len(content) > 64 * 1024 * 1024
        ):
            raise ValueError("branding_catalog_capacity")
        fd, name = tempfile.mkstemp(prefix=".branding-", dir=versions)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(name, target)
            from src.infrastructure.filesystem.deferred_repository import sync_directory

            sync_directory(versions)
        finally:
            Path(name).unlink(missing_ok=True)
    return str(target), info


def snapshot_branding(
    primary,
    client_id,
    venue_id,
    catalog=None,
    client_enabled=True,
    remote=None,
    camera_id=None,
    composition_mode=None,
    vertical=False,
):
    if composition_mode == "layout_with_footer_v1":
        import copy

        from src.config.video_branding import DEFAULTS
        from src.config.watermark_layout import validate_layout

        validate_layout(catalog)
        items = copy.deepcopy(catalog["cameras"].get(camera_id, catalog["default"]))
        from src.config.sponsor_banner import validate_branding

        if remote is not None:
            validate_branding(remote)
        tenant_ok = not remote or (remote["clientId"] == client_id and bool(venue_id))

        def freeze_reference(ref, required=False):
            try:
                root = Path(primary).parent
                if (root / "client-versions").is_symlink():
                    raise ValueError("branding_symlink")
                path, info = freeze_asset(root / "client-versions" / (ref["sha256"] + ".png"), root)
                if any(info[k] != ref[k] for k in ("sha256", "width", "height")):
                    raise ValueError("branding_remote_asset_changed")
                return path, info
            except (OSError, ValueError, subprocess.SubprocessError):
                if required:
                    raise ValueError("branding_institutional_unavailable") from None
                logger.warning("Branding: asset opcional ausente/invalido; omitido neste clipe")
                return None, None

        paths, assets = {}, {}
        for slot in ("institutional", "clientBottom", "clientTop"):
            key = "arena" if slot == "clientTop" else slot
            ref = catalog["assets"][slot]
            enabled = items[slot]["enabled"] and (
                slot == "institutional"
                or (client_enabled and catalog["clientEnabled"] and tenant_ok)
            )
            paths[key], assets[key] = (
                freeze_reference(ref, slot == "institutional") if ref and enabled else (None, None)
            )
        banner = (
            remote
            and remote["clientId"] == client_id
            and venue_id
            and remote["cameras"].get(camera_id)
        )
        paths["sponsors"], assets["sponsors"] = (
            freeze_reference(banner)
            if banner and client_enabled and catalog["clientEnabled"]
            else (None, None)
        )
        h = remote["footerHeight"] if remote else DEFAULTS["footerHeight"]
        for item in items.values():
            if banner and item["enabled"] and item["y"] + item["height"] > 1 - h + 1e-9:
                raise ValueError("final_clip_footer_overlap")
        return {
            "version": 3,
            "paths": paths,
            "assets": assets,
            "placements": items,
            "vertical": vertical,
            "options": {**DEFAULTS, "footerHeight": h, "footerOpacity": 0},
            "remote_revision": remote["revision"] if remote else None,
        }
    selected = select_branding(client_id, venue_id) if remote is None else {}
    if remote is not None:
        from src.config.sponsor_banner import validate_branding
        from src.config.video_branding import DEFAULTS

        remote = validate_branding(remote)
        # A remote profile is authoritative, including an explicitly empty banner.
        # Unknown/reassigned tenants never inherit the former customer's artwork.
        selected = {"options": dict(DEFAULTS)}
        if remote["clientId"] == client_id and venue_id:
            asset = remote["cameras"].get(camera_id)
            selected["options"].update(
                footerHeight=remote["footerHeight"], footerOpacity=0, logoOpacity=1
            )
            if asset:
                selected["sponsors"] = "client-versions/" + asset["sha256"] + ".png"
            if remote.get("arena"):
                selected["arena"] = "client-versions/" + remote["arena"]["sha256"] + ".png"
            elif (catalog or {}).get("assets", {}).get("clientTop"):
                selected["arena"] = "catalog:clientTop"
            elif (Path(primary).parent / "client_logo_top_wm.png").is_file():
                selected["arena"] = "client_logo_top_wm.png"
            elif (Path(primary).parent / "client_logo_top.png").is_file():
                selected["arena"] = "client_logo_top.png"
    root = Path(primary).parent
    paths, assets = {}, {}

    def resolve(reference):
        if not isinstance(reference, str):
            raise ValueError("branding_invalid_reference")
        if reference.startswith("catalog:"):
            slot = reference.split(":", 1)[1]
            asset = (catalog or {}).get("assets", {}).get(slot)
            if slot not in {"institutional", "clientTop", "clientBottom"} or not asset:
                raise ValueError("branding_catalog_asset_missing")
            reference = "client-versions/" + asset["sha256"] + ".png"
        path = root / reference
        if (
            Path(reference).is_absolute()
            or ".." in Path(reference).parts
            or path.suffix.lower() != ".png"
        ):
            raise ValueError("branding_unsafe_path")
        if any(part.is_symlink() for part in (path, *path.parents)):
            raise ValueError("branding_symlink")
        path.resolve().relative_to(root.resolve())
        return path

    for slot in ("institutional", "arena", "sponsors"):
        reference = selected.get(slot)
        if slot != "institutional" and (not client_enabled or not reference):
            paths[slot], assets[slot] = None, None
            continue
        try:
            source = resolve(reference) if reference else Path(primary)
            paths[slot], assets[slot] = freeze_asset(source, root)
            expected = None
            if remote and slot == "sponsors":
                expected = remote["cameras"].get(camera_id)
            elif remote and slot == "arena":
                expected = remote.get("arena")
            if expected and assets[slot]["sha256"] != expected["sha256"]:
                raise ValueError("branding_remote_asset_changed")
        except (OSError, ValueError, subprocess.SubprocessError):
            if slot == "institutional":
                raise ValueError("branding_institutional_unavailable") from None
            logger.warning(
                "Branding: asset opcional %s ausente/invalido; omitido neste clipe", slot
            )
            paths[slot], assets[slot] = None, None
    return {
        "version": 2,
        "remote_revision": remote["revision"] if remote else None,
        "options": selected["options"],
        "paths": paths,
        "assets": assets,
        "client_id": client_id,
        "venue_id": venue_id,
    }


def geometry(width, height, options, sponsors, *, overlay=True):
    options = validate_options(options)
    if width < 16 or height < 16:
        raise ValueError("branding_invalid_frame")
    margin = max(1, round(min(width, height) * options["margin"]))
    box_w = max(2, round(width * options["logoWidth"]))
    box_h = max(2, round(height * options["logoHeight"]))
    footer = 0
    if sponsors:
        footer = (
            max(1, round(height * options["footerHeight"]))
            if overlay
            else max(2, round(height * options["footerHeight"] / 2) * 2)
        )
    padding = round(min(width, height) * options["footerPadding"])
    footer_y = height - footer if overlay else height
    return {
        "width": (width + 1) // 2 * 2,
        "height": (height + (0 if overlay else footer) + 1) // 2 * 2,
        "institutional": (margin, margin, box_w, box_h),
        "arena": (width - margin - box_w, margin, box_w, box_h),
        "sponsors": (padding, footer_y + padding, width - 2 * padding, footer - 2 * padding),
        "footer": footer,
        "footer_y": footer_y,
    }


def compose(source, output, snapshot, *, crf=18, preset="medium", threads=1, runner=None):
    from src.video.processor import ffprobe_metadata

    if snapshot.get("version") not in (1, 2, 3):
        raise ValueError("branding_unsupported_snapshot")
    meta = ffprobe_metadata(Path(source))
    options = validate_options(snapshot["options"])
    selected = []
    for slot in (
        ("institutional", "arena", "clientBottom", "sponsors")
        if snapshot["version"] == 3
        else ("institutional", "arena", "sponsors")
    ):
        path = snapshot["paths"].get(slot)
        if not path:
            if slot == "institutional":
                raise ValueError("branding_institutional_unavailable")
            continue
        try:
            _, info = inspect_png(path)
            if info != snapshot["assets"][slot]:
                raise ValueError("branding_asset_changed")
            selected.append((slot, path, info))
        except (OSError, ValueError, subprocess.SubprocessError):
            if slot == "institutional":
                raise ValueError("branding_institutional_unavailable") from None
            logger.warning("Branding: asset opcional %s indisponivel; omitido", slot)
    width, height = int(meta["width"]), int(meta["height"])
    prefix = ""
    if snapshot["version"] == 3 and snapshot.get("vertical"):
        width = max(2, int(min(width, height * 9 / 16)) // 2 * 2)
        height = height // 2 * 2
        prefix = f"crop={width}:{height}:(iw-ow)/2:0,"
    overlay = snapshot["version"] >= 2
    boxes = geometry(
        width, height, options, any(s[0] == "sponsors" for s in selected), overlay=overlay
    )
    color = "0x" + options["background"]
    padding = f"pad={boxes['width']}:{boxes['height']}:0:0:color=black"
    if boxes["footer"]:
        footer_opacity = options["footerOpacity"] if overlay else options["backgroundOpacity"]
        padding += (
            f",drawbox=x=0:y={boxes['footer_y']}:w=iw:h={boxes['footer']}:"
            f"color={color}@{footer_opacity}:t=fill"
        )
    filters = [f"[0:v]{prefix}{padding}[base]"]
    previous = "[base]"
    cmd = ["ffmpeg", "-nostdin", "-y", "-threads", str(threads), "-i", str(source)]
    for i, (slot, path, info) in enumerate(selected, 1):
        cmd.extend(["-threads", "1", "-i", path])
        opacity = options["logoOpacity"]
        if snapshot["version"] == 3 and slot != "sponsors":
            from src.config.watermark_layout import background_filter, image_rect

            placement = snapshot["placements"]["clientTop" if slot == "arena" else slot]
            x, y, bw, bh = image_rect(placement, info["width"], info["height"], width, height)
            opacity = placement["opacity"]
            plate_filter = background_filter(placement, width, height)
            if plate_filter:
                filters.append(f"{previous}{plate_filter}[bg{i}]")
                previous = f"[bg{i}]"
        else:
            x, y, bw, bh = boxes[slot]
        scale = min(bw / info["width"], bh / info["height"])
        w, h = max(1, int(info["width"] * scale)), max(1, int(info["height"] * scale))
        if snapshot["version"] == 3 and slot != "sponsors":
            w, h = bw, bh
        if slot != "sponsors" and snapshot["version"] != 3:
            plate = "0x" + options["logoBackground"]
            filters.append(
                f"{previous}drawbox=x={x}:y={y}:w={bw}:h={bh}:"
                f"color={plate}@{options['backgroundOpacity']}:t=fill[bg{i}]"
            )
            previous = f"[bg{i}]"
        filters.append(f"[{i}:v]scale={w}:{h},format=rgba,colorchannelmixer=aa={opacity}[logo{i}]")
        label = "[v]" if i == len(selected) else f"[out{i}]"
        filters.append(
            f"{previous}[logo{i}]overlay=x={x + (bw - w) // 2}:"
            f"y={y + (bh - h) // 2}:eof_action=repeat{label}"
        )
        previous = label
    cmd.extend(
        [
            "-filter_complex_threads",
            str(threads),
            "-filter_complex",
            ";".join(filters),
            "-map",
            "[v]",
            "-map",
            "0:a?",
            "-c:v",
            "libx264",
            "-crf",
            str(crf),
            "-preset",
            preset,
            "-threads",
            str(threads),
            "-pix_fmt",
            "yuv420p",
            "-fps_mode",
            "passthrough",
            "-c:a",
            "copy",
            "-movflags",
            "+faststart",
            str(output),
        ]
    )
    if runner:
        runner(cmd)
    else:
        subprocess.run(
            cmd, check=True, capture_output=True, timeout=max(300, int(meta["duration_sec"] * 30))
        )
