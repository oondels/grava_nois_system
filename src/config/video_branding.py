"""Local, tenant-scoped branding configuration; no remote schema or network calls."""

import json
import math
import os
import re

DEFAULTS = {
    "margin": 0.02,
    "logoWidth": 0.20,
    "logoHeight": 0.12,
    "footerHeight": 80 / 576,
    "footerPadding": 0.0,
    "background": "181818",
    "logoBackground": "ffffff",
    "backgroundOpacity": 0.85,
    "footerOpacity": 1.0,
    "logoOpacity": 1.0,
}
LIMITS = {
    "margin": (0.005, 0.05),
    "logoWidth": (0.05, 0.35),
    "logoHeight": (0.03, 0.20),
    "footerHeight": (0.05, 0.25),
    "footerPadding": (0, 0.02),
    "backgroundOpacity": (0.5, 1),
    "footerOpacity": (0, 1),
    "logoOpacity": (0.1, 1),
}


def validate_options(values):
    options = {**DEFAULTS, **values}
    if set(options) != set(DEFAULTS):
        raise ValueError("branding_unknown_option")
    for key, (low, high) in LIMITS.items():
        value = options[key]
        if (
            isinstance(value, bool)
            or not isinstance(value, int | float)
            or not math.isfinite(value)
            or not low <= value <= high
        ):
            raise ValueError("branding_invalid_" + key)
    for key in ("background", "logoBackground"):
        if not isinstance(options[key], str) or not re.fullmatch(r"[0-9a-fA-F]{6}", options[key]):
            raise ValueError("branding_invalid_background")
    return options


def select_branding(client_id, venue_id):
    """A venue override replaces the default identity, never inherits other sponsors."""
    raw = os.getenv("GN_VIDEO_BRANDING_JSON", "")
    if not raw:
        return {"options": dict(DEFAULTS)}
    if len(raw.encode()) > 65536:
        raise ValueError("branding_config_too_large")
    data = json.loads(raw)
    if (
        not isinstance(data, dict)
        or isinstance(data.get("version"), bool)
        or data.get("version") != 1
        or set(data) - {"version", "clientId", "default", "venues"}
        or not isinstance(data.get("clientId"), str)
    ):
        raise ValueError("branding_invalid_config")
    if not client_id or data["clientId"] != client_id or not venue_id:
        # Unknown tenant (including tenantless rental) cannot inherit customer marks.
        return {"options": dict(DEFAULTS)}
    venues = data.get("venues", {})
    if not isinstance(venues, dict) or len(venues) > 128:
        raise ValueError("branding_invalid_venues")
    selected = venues.get(venue_id, data.get("default", {}))
    if not isinstance(selected, dict) or set(selected) - {
        "institutional",
        "arena",
        "sponsors",
        "options",
    }:
        raise ValueError("branding_invalid_selection")
    return {**selected, "options": validate_options(selected.get("options", {}))}
