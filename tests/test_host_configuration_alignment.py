"""Cross-check the real host converter/runner with synthetic state and no Docker."""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.config.config_loader import _apply_json, _build_from_env, reset_config_cache
from src.config.config_schema import validate_config_dict
from src.config.operational_env import persist_operational_config
from src.config.settings import load_capture_configs
from src.services.mqtt.device_config_service import apply_pending_config_on_startup, hash_config
from tests import test_device_config_service as config_fixtures
from tests import test_host_action_contract as host_fixtures

CONFIG_REPO = host_fixtures.CONFIG_REPO
from tests.test_watermark_layout import fixture as watermark_fixture

CONVERTERS = [
    Path(__file__).resolve().parents[1] / "env_to_config.sh",
    CONFIG_REPO / "env_to_config.sh",
]


class HostConfigurationAlignmentTests(unittest.TestCase):
    def tearDown(self):
        reset_config_cache()

    def convert(self, script, env, target):
        return subprocess.run(
            ["bash", str(script), str(env), str(target)],
            env={"PATH": os.defpath},
            capture_output=True,
            text=True,
            timeout=10,
        )

    def test_remote_update_and_two_host_recreations_preserve_venues_and_hash(self):
        host = host_fixtures.HostActionContractTests()
        host.setUp()
        self.addCleanup(host.doCleanups)
        fixture = config_fixtures.DeviceConfigServiceTests()
        converter = CONVERTERS[1]
        self.assertTrue(converter.exists(), "sibling config checkout required")
        host.runner.args.converter = str(converter)
        target = Path(host.runner.args.config)
        host.env.write_text(
            "GN_DEVICE_MODE=fixed\nGN_PICO_DOCKER_ACTIONS_ENABLED=1\n"
            "GN_MAX_BUFFER_SECONDS=90\nCAM1=rtsp://camera-one.invalid/live\n"
            "CAM2=rtsp://camera-two.invalid/live\n"
        )
        result = self.convert(converter, host.env, target)
        self.assertEqual(result.returncode, 0, result.stderr)
        desired = json.loads(target.read_text())
        desired.pop("version")
        desired.pop("updatedAt")
        desired["cameras"] = [
            {
                "id": f"cam{i}",
                "name": f"Court {i}",
                "venueId": f"{i}" * 8
                + "-"
                + f"{i}" * 4
                + "-4"
                + f"{i}" * 3
                + "-8"
                + f"{i}" * 3
                + "-"
                + f"{i}" * 12,
                "enabled": True,
                "sourceType": "rtsp",
                "rtspUrl": f"env:CAM{i}",
                "preSegments": 8,
                "postSegments": 4,
            }
            for i in (1, 2)
        ]
        client = config_fixtures._FakeMQTTClient()
        service = fixture._service(host.runtime, client, env_path=host.env)
        payload = fixture._payload(desired)
        service._handle_message(service.desired_topic, json.dumps(payload).encode())
        self.assertEqual(
            client.published[-1][1]["status"],
            "pending_restart",
            client.published[-1][1].get("rejection_reason"),
        )

        def run_converter_only(argv, stage, **kwargs):
            if stage == "config_json":
                result = subprocess.run(
                    argv, env={"PATH": os.defpath}, capture_output=True, text=True, timeout=10
                )
                self.assertEqual(result.returncode, 0, result.stderr)
            else:
                self.assertEqual(argv[0], "docker")  # mocked, never executed

        for cycle in range(2):
            with self.subTest(cycle=cycle):
                self.assertTrue(host.service.request_action("restart_container", source="pico"))
                with (
                    patch.object(host.runner, "run_command", side_effect=run_converter_only),
                    patch.object(host.runner, "ready"),
                    patch.object(host.runner, "check_v3_target"),
                ):
                    host.runner.process()
                applied = apply_pending_config_on_startup(target)
                self.assertEqual(applied is not None, cycle == 0)
                self.assertFalse(service.pending_path.exists())
                rebuilt = json.loads(target.read_text())
                self.assertEqual(hash_config(rebuilt), payload["desired_hash"])
                self.assertEqual(rebuilt["cameras"], desired["cameras"])
                env_values = dict(
                    line.split("=", 1)
                    for line in host.env.read_text().splitlines()
                    if "=" in line and not line.startswith("#")
                )
                reset_config_cache()
                with patch.dict(
                    os.environ, {**env_values, "GN_CONFIG_PATH": str(target)}, clear=True
                ):
                    cameras = load_capture_configs(host.base, 1)
                self.assertEqual(
                    [c.venue_id for c in cameras], [c["venueId"] for c in desired["cameras"]]
                )
                self.assertEqual([c.max_buffer_seconds for c in cameras], [90, 90])
                self.assertTrue(service.publish_state_snapshot())
                self.assertEqual(
                    client.published[-1][1]["reported_config"]["cameras"],
                    [{**c, "picoTriggerToken": None} for c in desired["cameras"]],
                )

    def test_both_converters_preserve_current_contract_and_env_only_fields(self):
        for script in CONVERTERS:
            self.assertTrue(script.exists(), "both local repositories are required")
            for mode in ("fixed", "rental"):
                with (
                    self.subTest(script=script.parent.name, mode=mode),
                    tempfile.TemporaryDirectory() as tmp,
                ):
                    env = Path(tmp) / "synthetic.env"
                    target = Path(tmp) / "config.json"
                    env.write_text(
                        f"GN_DEVICE_MODE={mode}\nGN_MAX_BUFFER_SECONDS=90\nCUSTOM_OPTION=keep\n"
                    )
                    desired = config_fixtures.DeviceConfigServiceTests()._desired_config()
                    desired.update(version=17, updatedAt="2026-11-11T12:00:00Z")
                    desired["processing"].update(
                        deferredEnabled=mode == "fixed",
                        additionalWindows=[{"weekdays": [1, 7], "start": "22:00", "end": "02:00"}],
                    )
                    desired["processing"]["watermark"]["layout"] = watermark_fixture()
                    desired["processing"]["watermark"]["layout"]["clientEnabled"] = False
                    desired["cameras"] = [
                        {
                            "id": "webcam",
                            "sourceType": "v4l2",
                            "enabled": False,
                            "preSegments": 12,
                            "postSegments": 5,
                        }
                    ]
                    if mode == "fixed":
                        desired["cameras"][0]["venueId"] = "22222222-2222-4222-8222-222222222222"
                    persist_operational_config(env, desired)
                    result = self.convert(script, env, target)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    actual = json.loads(target.read_text())
                    self.assertEqual(validate_config_dict(actual), [])
                    self.assertEqual(actual["cameras"], desired["cameras"])
                    self.assertEqual(actual["processing"], desired["processing"])
                    self.assertEqual(actual["version"], 17)
                    self.assertEqual(actual["updatedAt"], desired["updatedAt"])
                    self.assertNotIn("bufferSeconds", actual["capture"])
                    self.assertIn("GN_MAX_BUFFER_SECONDS=90", env.read_text())
                    self.assertIn("CUSTOM_OPTION=keep", env.read_text())
                    with patch.dict(os.environ, {"GN_MAX_BUFFER_SECONDS": "90"}, clear=True):
                        effective = _apply_json(_build_from_env(), actual)
                    self.assertEqual(effective.capture.buffer_seconds, 90)

    def test_both_converters_reject_mapping_without_writing_or_leaking(self):
        for script in CONVERTERS:
            for extra in (
                {"venue_id": "bad"},
                {"venue_id": None},
                {
                    "venue_id": "22222222-2222-4222-8222-222222222222",
                    "venueId": "11111111-1111-4111-8111-111111111111",
                },
            ):
                with self.subTest(script=script, extra=extra), tempfile.TemporaryDirectory() as tmp:
                    env = Path(tmp) / "synthetic.env"
                    target = Path(tmp) / "config.json"
                    env.write_text(
                        "GN_CAMERAS_JSON="
                        + json.dumps(
                            [
                                {
                                    "id": "cam1",
                                    "rtsp_url": "rtsp://fixture:fake-password@camera.invalid/live",
                                    **extra,
                                }
                            ]
                        )
                        + "\n"
                    )
                    target.write_text('{"before":true}')
                    before = env.read_text()
                    result = self.convert(script, env, target)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertNotIn("fake-password", result.stdout + result.stderr)
                    self.assertEqual(target.read_text(), '{"before":true}')
                    self.assertEqual(env.read_text(), before)
                    self.assertFalse(target.with_suffix(".json.bak").exists())

    def test_margin_default_and_explicit_zero_are_consistent(self):
        for value, expected in [(None, 5), ("", 5), ("0", 0), ("24", 24), ("nan", 5)]:
            with (
                self.subTest(value=value),
                patch.dict(
                    os.environ, {} if value is None else {"GN_WM_MARGIN": value}, clear=True
                ),
            ):
                self.assertEqual(_build_from_env().processing.watermark.margin, expected)

    def test_successful_conversion_does_not_print_rtsp_credentials(self):
        for script in CONVERTERS:
            for source in ("GN_CAMERAS_JSON", "GN_RTSP_URLS"):
                with (
                    self.subTest(script=script, source=source),
                    tempfile.TemporaryDirectory() as tmp,
                ):
                    env = Path(tmp) / "synthetic.env"
                    target = Path(tmp) / "config.json"
                    url = "rtsps://fixture:private-fixture-password@camera.invalid/live"
                    value = (
                        json.dumps([{"id": "cam1", "rtsp_url": url}])
                        if source == "GN_CAMERAS_JSON"
                        else url
                    )
                    env.write_text(f"{source}={value}\n")
                    result = self.convert(script, env, target)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertNotIn(
                        "private-fixture-password",
                        result.stdout + result.stderr + target.read_text(),
                    )
                    self.assertTrue(
                        json.loads(target.read_text())["cameras"][0]["rtspUrl"].startswith("env:")
                    )


if __name__ == "__main__":
    unittest.main()
