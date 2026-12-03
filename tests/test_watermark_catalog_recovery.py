"""Catalog recovery with synthetic files and HTTP doubles, never a remote API."""

import copy
import hashlib
import io
import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError

from src.services import watermark_catalog as catalog


def fixture():
    content = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + struct.pack(">II", 200, 100)
    asset = {
        "id": "11111111-1111-4111-8111-111111111111",
        "sha256": hashlib.sha256(content).hexdigest(),
        "width": 200,
        "height": 100,
    }
    placements = {
        slot: {
            "enabled": slot != "clientTop",
            "x": x,
            "y": 0.02,
            "width": 0.2,
            "height": 0.1,
            "opacity": 0.8,
        }
        for slot, x in zip(catalog.SLOTS, (0.02, 0.4, 0.7), strict=True)
    }
    layout = {
        "version": 2,
        "clientEnabled": True,
        "assets": {"institutional": asset, "clientBottom": copy.deepcopy(asset), "clientTop": None},
        "default": placements,
        "cameras": {"front": copy.deepcopy(placements)},
    }
    return content, layout


class CatalogTransportTests(unittest.TestCase):
    def test_http_errors_only_expose_status_and_allowlisted_reason(self):
        for status, body, missing in [
            (404, {"message": "watermark_asset_not_found", "private": "DO_NOT_LOG"}, True),
            (404, {"message": "other DO_NOT_LOG"}, False),
            (401, {"message": "watermark_asset_not_found"}, False),
            (413, "<html>DO_NOT_LOG</html>", False),
        ]:
            with self.subTest(status=status, body=body):
                raw = (json.dumps(body) if isinstance(body, dict) else body).encode()
                response = HTTPError(
                    "https://private.invalid", status, "DO_NOT_LOG", {}, io.BytesIO(raw)
                )
                opener = MagicMock()
                opener.open.side_effect = response
                with (
                    patch.dict("os.environ", {"GN_API_BASE": "https://api.example.test"}),
                    patch.object(catalog, "sign_request", return_value=MagicMock(headers={})),
                    patch.object(catalog.urllib.request, "build_opener", return_value=opener),
                    self.assertRaises(catalog.CatalogHTTPError) as caught,
                ):
                    catalog.post("runtime", {})
                self.assertEqual(caught.exception.status, status)
                self.assertEqual(caught.exception.missing_asset, missing)
                self.assertNotIn("DO_NOT_LOG", str(caught.exception))
                self.assertNotIn("private.invalid", str(caught.exception))


class InventoryRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.content, self.layout = fixture()
        self.config = {"processing": {"watermark": {"layout": self.layout}}}
        versions = self.root / "client-versions"
        versions.mkdir()
        self.logo = versions / (self.layout["assets"]["institutional"]["sha256"] + ".png")
        self.logo.write_bytes(self.content)

    def test_missing_catalog_recovers_identical_bytes_without_editing_config_or_files(self):
        original = copy.deepcopy(self.config)
        runtime_payloads = []
        slots = []

        def post(action, payload):
            if action == "runtime":
                runtime_payloads.append(copy.deepcopy(payload))
                if len(runtime_payloads) == 1:
                    raise catalog.CatalogHTTPError(404, True)
                return {"synced": True}
            self.assertEqual(action, "import")
            slots.append(payload["slot"])
            self.assertEqual(catalog.base64.b64decode(payload["content"]), self.content)
            return {
                **self.layout["assets"][payload["slot"]],
                "id": f"22222222-2222-4222-8222-{len(slots):012d}",
            }

        with patch.object(catalog, "post", side_effect=post):
            catalog.sync_inventory(self.config, self.root, {})
        self.assertEqual(slots, ["institutional", "clientBottom"])
        self.assertEqual(len(runtime_payloads), 2)
        self.assertNotEqual(runtime_payloads[0]["assets"], runtime_payloads[1]["assets"])
        self.assertIsNone(runtime_payloads[1]["assets"]["clientTop"])
        self.assertEqual(runtime_payloads[0]["frames"], runtime_payloads[1]["frames"])
        self.assertEqual(self.config, original)
        self.assertEqual(self.logo.read_bytes(), self.content)
        self.assertEqual(list((self.root / "client-versions").iterdir()), [self.logo])

    def test_valid_inventory_does_not_reimport(self):
        with patch.object(catalog, "post", return_value={"synced": True}) as post:
            catalog.sync_inventory(self.config, self.root, {})
        self.assertEqual([call.args[0] for call in post.call_args_list], ["runtime"])

    def test_other_http_failures_never_trigger_recovery(self):
        for error in (
            catalog.CatalogHTTPError(404),
            catalog.CatalogHTTPError(401),
            catalog.CatalogHTTPError(429),
            catalog.CatalogHTTPError(500),
        ):
            with (
                self.subTest(error=str(error)),
                patch.object(catalog, "post", side_effect=error) as post,
            ):
                with self.assertRaises(catalog.CatalogHTTPError):
                    catalog.sync_inventory(self.config, self.root, {})
                self.assertEqual(post.call_count, 1)

    def test_absent_corrupt_or_symlinked_local_file_cannot_be_imported(self):
        for mode in ("missing", "corrupt", "symlink"):
            with self.subTest(mode=mode):
                self.logo.unlink(missing_ok=True)
                if mode == "corrupt":
                    self.logo.write_bytes(b"bad")
                elif mode == "symlink":
                    target = self.root / "other.png"
                    target.write_bytes(self.content)
                    self.logo.symlink_to(target)
                with patch.object(catalog, "post") as post:
                    with self.assertRaises((ValueError, FileNotFoundError)):
                        catalog.recover_inventory_assets(self.layout, self.root)
                    post.assert_not_called()

    def test_changed_or_malformed_import_response_is_not_published(self):
        for mutation in ({"sha256": "b" * 64}, {"width": 199}, {"id": "not-a-uuid"}):
            reply = {**self.layout["assets"]["institutional"], **mutation}
            with (
                self.subTest(mutation=mutation),
                patch.object(
                    catalog,
                    "post",
                    side_effect=[
                        catalog.CatalogHTTPError(404, True),
                        reply,
                    ],
                ) as post,
            ):
                with self.assertRaises(ValueError):
                    catalog.sync_inventory(self.config, self.root, {})
                self.assertEqual(post.call_count, 2)

    def test_failed_republication_does_not_loop_or_modify_configuration(self):
        original = copy.deepcopy(self.config)
        asset = self.layout["assets"]["institutional"]
        with patch.object(
            catalog,
            "post",
            side_effect=[
                catalog.CatalogHTTPError(404, True),
                asset,
                asset,
                catalog.CatalogHTTPError(404, True),
            ],
        ) as post:
            with self.assertRaises(catalog.CatalogHTTPError):
                catalog.sync_inventory(self.config, self.root, {})
            self.assertEqual(post.call_count, 4)
        self.assertEqual(self.config, original)
