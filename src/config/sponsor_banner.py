"""Remote, device-scoped references to server-rendered sponsor banners."""

import math
import re
from uuid import UUID


def validate_branding(value):
    def require(ok):
        if not ok:
            raise ValueError("invalid_sponsor_branding")

    require(
        isinstance(value, dict)
        and {"version", "clientId", "revision", "footerHeight", "cameras"}
        <= set(value)
        <= {"version", "clientId", "revision", "footerHeight", "cameras", "arena"}
    )
    require(type(value["version"]) is int and value["version"] == 1)
    require(str(UUID(value["clientId"])) == value["clientId"])
    require(type(value["revision"]) is int and value["revision"] > 0)
    h = value["footerHeight"]
    require(type(h) in (int, float) and math.isfinite(h) and 0.05 <= h <= 0.25)
    require(isinstance(value["cameras"], dict) and len(value["cameras"]) <= 128)
    for camera, asset in [*value["cameras"].items(), ("$arena", value.get("arena"))]:
        require(isinstance(camera, str) and 1 <= len(camera) <= 255)
        if asset is None:
            continue
        require(isinstance(asset, dict) and set(asset) == {"id", "sha256", "width", "height"})
        require(str(UUID(asset["id"])) == asset["id"])
        require(isinstance(asset["sha256"], str) and re.fullmatch("[a-f0-9]{64}", asset["sha256"]))
        require(all(type(asset[k]) is int and 1 <= asset[k] <= 2048 for k in ("width", "height")))
    return value


def load_branding_env():
    import json
    import os

    raw = os.getenv("GN_SPONSOR_BANNER_JSON", "")
    if len(raw.encode()) > 65536:
        raise ValueError("sponsor_branding_too_large")
    return validate_branding(json.loads(raw)) if raw else None


def prepare_branding(value, directory, *, download=True):
    from src.services.watermark_catalog import prepare_references, verify_references

    assets = [*validate_branding(value)["cameras"].values(), value.get("arena")]
    if download:
        prepare_references(assets, directory)
    else:
        verify_references(assets, directory)
