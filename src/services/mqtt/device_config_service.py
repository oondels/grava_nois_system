from __future__ import annotations

import copy
import hashlib
import hmac
import json
import logging
import os
import shutil
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid5, NAMESPACE_URL

from src.config.config_loader import (
    configuration_transaction,
    get_config_path,
    get_effective_config,
    reset_config_cache,
)
from src.config.config_schema import validate_config_dict
from src.config.env_backup_retention import prune_env_backups
from src.config.operational_env import persist_operational_config, restore_env_content
from src.security.hmac import hmac_sha256_base64
from src.services.docker_action_request import DockerActionRequestService
from src.services.config_restart import ConfigRestart
from src.services.mqtt.mqtt_client import MQTTClient, mqtt_logger
from src.utils.logger import setup_logger

REMOTE_CONFIG_SCHEMA_VERSION = 1
_HASH_PREFIX = "sha256:"
_SIGNATURE_VERSION = "hmac-sha256-v1"

_ALLOWED_TOP_LEVEL_KEYS = {
    "version",
    "updatedAt",
    "capture",
    "cameras",
    "triggers",
    "processing",
    "operationWindow",
    "mqtt",
}

_REQUIRED_REMOTE_CONFIG_KEYS = {
    "capture",
    "cameras",
    "triggers",
    "processing",
    "operationWindow",
    "mqtt",
}

_ALLOWED_KEYS_BY_PATH: dict[tuple[str, ...], set[str]] = {
    (): _ALLOWED_TOP_LEVEL_KEYS,
    ("capture",): {"segmentSeconds", "preSegments", "postSegments", "rtsp", "v4l2"},
    ("capture", "rtsp"): {
        "maxRetries",
        "timeoutSeconds",
        "startupCheckSeconds",
        "profile",
        "reencode",
        "fps",
        "gop",
        "preset",
        "crf",
        "useWallclockTimestamps",
        "lowLatencyInput",
        "lowDelayCodecFlags",
    },
    ("capture", "v4l2"): {"device", "framerate", "videoSize"},
    ("cameras", "*"): {
        "id",
        "venueId",
        "name",
        "enabled",
        "sourceType",
        "rtspUrl",
        "picoTriggerToken",
        "preSegments",
        "postSegments",
    },
    ("triggers",): {"source", "maxWorkers", "pico", "gpio"},
    ("triggers", "pico"): {"globalToken"},
    ("triggers", "gpio"): {"pin", "debounceMs", "cooldownSeconds"},
    ("processing",): {
        "deferredEnabled",
        "additionalWindows",
        "lightMode",
        "maxAttempts",
        "verticalFormat",
        "hqCrf",
        "hqPreset",
        "lmCrf",
        "lmPreset",
        "watermark",
    },
    ("processing", "additionalWindows", "*"): {"weekdays", "start", "end"},
    ("processing", "watermark"): {
        "relativeWidth", "opacity", "margin", "layout", "branding", "compositionMode"
    },
    ("operationWindow",): {"timeZone", "start", "end"},
    ("mqtt",): {
        "enabled",
        "broker",
        "keepaliveSeconds",
        "heartbeatIntervalSeconds",
        "topicPrefix",
        "qos",
        "retainPresence",
    },
    ("mqtt", "broker"): {"host", "port", "tls"},
}

_FORBIDDEN_KEY_MARKERS = {
    "secret",
    "password",
    "passwd",
    "token",
    "username",
    "privatekey",
    "private_key",
    "apikey",
    "api_key",
}

_ALLOWED_TOKEN_PATHS = {
    ("cameras", "*", "picoTriggerToken"),
    ("triggers", "pico", "globalToken"),
}

_RESTART_PATHS = {
    ("capture",),
    ("cameras",),
    ("triggers", "source"),
    ("triggers", "maxWorkers"),
    ("triggers", "pico", "globalToken"),
    ("triggers", "gpio", "pin"),
    ("processing", "deferredEnabled"),
    ("processing", "lightMode"),
    ("processing", "maxAttempts"),
    ("processing", "verticalFormat"),
    ("mqtt", "enabled"),
    ("mqtt", "broker"),
    ("mqtt", "keepaliveSeconds"),
    ("mqtt", "topicPrefix"),
    ("mqtt", "qos"),
    ("mqtt", "retainPresence"),
}

_MQTT_AUDIT_CONSOLE_LEVEL = logging.CRITICAL + 1
mqtt_audit_logger = setup_logger(
    name="grava_nois_mqtt_audit",
    file_name="mqtt_audit.log",
    console_level=_MQTT_AUDIT_CONSOLE_LEVEL,
    file_level=logging.INFO,
)


def _audit_log(event: str, **fields: Any) -> None:
    payload = {"event": event, **fields}
    mqtt_audit_logger.info(json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str))


class RemoteConfigError(Exception):
    """Erro de validação ou aplicação de configuração remota."""


class DeviceConfigService:
    """Handles desired config messages without enabling arbitrary commands."""

    def __init__(
        self,
        mqtt_client: MQTTClient,
        *,
        device_id: str,
        client_id: str | None,
        venue_id: str | None,
        desired_topic: str,
        reported_topic: str,
        request_topic: str | None = None,
        state_topic: str | None = None,
        config_path: Path | None = None,
        env_path: Path | None = None,
        device_secret: str | None = None,
        agent_version: str = "local-dev",
    ):
        self.mqtt_client = mqtt_client
        self.device_id = device_id
        self.client_id = client_id
        self.venue_id = venue_id
        self.desired_topic = desired_topic
        self.reported_topic = reported_topic
        self.request_topic = request_topic
        self.state_topic = state_topic or reported_topic.replace("/reported", "/state")
        self.config_path = config_path or get_config_path()
        configured_env_path = env_path or os.getenv("GN_HOST_ENV_PATH")
        self.env_path = Path(configured_env_path) if configured_env_path else None
        self.pending_path = self.config_path.with_name("config.pending.json")
        self.backup_path = self.config_path.with_name("config.backup.json")
        self.state_path = self.config_path.with_name("config.state.json")
        self.device_secret = device_secret or ""
        self.agent_version = agent_version
        self._connect_listener_registered = False
        self._pending_startup_report: _ReportResult | None = None
        self._apply_lock = threading.RLock()
        self._restart_stop = threading.Event()
        self._restart_thread = None
        self._inventory_thread = None

    def start(self) -> bool:
        self._prune_env_backups()
        if not self.mqtt_client.is_enabled:
            return False
        if not self._connect_listener_registered:
            self.mqtt_client.add_on_connect_listener(self._handle_mqtt_connect)
            self._connect_listener_registered = True
        started = self.mqtt_client.subscribe(self.desired_topic, self._enqueue_message)
        if self.request_topic:
            started = self.mqtt_client.subscribe(self.request_topic, self._enqueue_message) and started
        if self.mqtt_client.is_connected:
            self._handle_mqtt_connect()
        if self._restart_thread is None:
            self._restart_stop.clear()
            self._restart_thread = threading.Thread(target=self._monitor_restart, daemon=True, name='config-restart')
            self._restart_thread.start()
        if self._inventory_thread is None:
            self._inventory_thread = threading.Thread(target=self._monitor_inventory, daemon=True, name='branding-inventory')
            self._inventory_thread.start()
        return started

    def _monitor_inventory(self):
        # Outside capture/MQTT callbacks; observations allow server-side variants
        # to follow resolution changes. DEV never invokes the remote catalog here.
        while not self._restart_stop.wait(30):
            if os.getenv('DEV', '').lower() not in {'1', 'true', 'yes'} and self.mqtt_client.is_connected:
                try:
                    self._sync_inventory()
                except Exception as error:
                    self._log_inventory_failure(error)
                if self._restart_stop.wait(270):
                    break

    def _sync_inventory(self):
        from src.services.watermark_catalog import sync_inventory
        from src.config.settings import load_capture_configs
        root = Path(__file__).resolve().parents[3]
        cameras = load_capture_configs(root, get_effective_config().capture.segment_seconds)
        sync_inventory(self._load_current_config(), root / 'files',
                       {c.camera_id: c.buffer_dir for c in cameras})

    @staticmethod
    def _log_inventory_failure(error):
        from src.services.watermark_catalog import CatalogHTTPError
        # Only the typed transport error has a safe, bounded diagnostic string.
        if isinstance(error, CatalogHTTPError):
            mqtt_logger.warning('Watermark inventory sync unavailable: %s', error)
        else:
            mqtt_logger.warning('Watermark inventory sync unavailable')

    def stop(self) -> None:
        self._restart_stop.set()

    def _restart_coordinator(self):
        coordinator = ConfigRestart(self.config_path.with_name('config.restart.json'),
                                    DockerActionRequestService.from_env(logger=mqtt_logger))
        current = self._load_current_config()
        coordinator.confirm_applied(current.get('version'), hash_config(current))
        return coordinator

    def _monitor_restart(self):
        last_report = None
        while not self._restart_stop.wait(5):
            try:
                with self._apply_lock:
                    coordinator = self._restart_coordinator()
                    record = coordinator.load()
                    if not record:
                        continue
                    # Startup promotion confirms application; do not admit an obsolete intent.
                    if not self.pending_path.exists():
                        continue
                    record = coordinator.reconcile(record)
                    report = _ReportResult(**record['report'])
                    report.restart = record['restart']
                    fingerprint = json.dumps(record, sort_keys=True)
                    if fingerprint != last_report and self.publish_report(report):
                        last_report = fingerprint
            except Exception:
                mqtt_logger.warning('Config restart reconciliation pending')

    def _prune_env_backups(self) -> None:
        if self.env_path is None:
            return
        try:
            if self.config_path.with_name("config.transaction.json").exists():
                return
            removed, bytes_removed = prune_env_backups(self.env_path)
            if removed:
                mqtt_logger.info(
                    "Env backup retention removed %s files (%s bytes)",
                    removed,
                    bytes_removed,
                )
        except OSError:
            mqtt_logger.warning("Env backup retention pending")

    def queue_startup_report(self, report: "_ReportResult" | None) -> bool:
        if report is None:
            return False
        self._pending_startup_report = report
        published = self._publish_pending_startup_report()
        if published:
            mqtt_logger.info(
                "Report de configuração promovida publicado imediatamente: version=%s",
                report.config_version,
            )
            return True
        mqtt_logger.info(
            "Report de configuração promovida ficou pendente até conexão MQTT: version=%s",
            report.config_version,
        )
        return False

    def _enqueue_message(self, topic, raw_payload):
        # Bound outstanding work; MQTT network callback must never wait for downloads.
        if not hasattr(self, '_message_queue'):
            import queue
            self._message_queue = queue.Queue(maxsize=16)
            def consume():
                while True:
                    topic, raw = self._message_queue.get()
                    try: self._handle_message(topic, raw)
                    finally: self._message_queue.task_done()
            threading.Thread(target=consume, daemon=True, name='remote-config').start()
        try: self._message_queue.put_nowait((topic, raw_payload))
        except Exception: mqtt_logger.warning('Config worker busy; sync required')

    def _handle_message(self, topic: str, raw_payload: bytes) -> None:
        payload: dict[str, Any]
        try:
            payload = json.loads(raw_payload.decode("utf-8"))
            if not isinstance(payload, dict):
                raise RemoteConfigError("payload deve ser um objeto JSON")
            _audit_log(
                "mqtt_message_received",
                deviceId=self.device_id,
                topic=topic,
                messageType=payload.get("type"),
                configVersion=payload.get("config_version"),
                correlationId=payload.get("correlation_id"),
                requestId=payload.get("request_id"),
            )
            if topic == self.desired_topic:
                result = self.process_desired_config(payload)
                if result.restart_after_apply:
                    try:
                        with self._apply_lock:
                            record = self._restart_coordinator().request(payload, {
                                key: value for key, value in vars(result).items() if key != 'restart'
                            })
                            result.restart = record['restart']
                    except Exception:
                        # Configuration remains valid even when restart admission cannot be proven.
                        result.restart = dict(request_id=str(uuid5(NAMESPACE_URL, f'{self.device_id}:{result.correlation_id}:{result.config_version}')),
                                              status='unknown', stage='admission', error_code='restart_admission_uncertain')
                        mqtt_logger.warning('Config restart admission requires reconciliation')
                self.publish_report(result)
                return
            if self.request_topic and topic == self.request_topic:
                self.process_config_request(payload)
                return
            raise RemoteConfigError("tópico de configuração não suportado")
        except Exception as exc:
            _audit_log(
                "mqtt_message_rejected",
                deviceId=self.device_id,
                topic=topic,
                reason=str(exc),
            )
            result = _ReportResult(
                status="rejected",
                config_version=_safe_int_from_payload(raw_payload),
                correlation_id=payload.get("correlation_id") if isinstance(locals().get("payload"), dict) else None,
                requires_restart=False,
                reported_hash=None,
                reported_config=None,
                rejection_reason=str(exc),
            )
            self.publish_report(result)

    def process_desired_config(self, payload: dict[str, Any]) -> "_ReportResult":
        with self._apply_lock, configuration_transaction:
            return self._process_desired_config(payload)

    def _process_desired_config(self, payload: dict[str, Any]) -> "_ReportResult":
        config_version = _required_int(payload, "config_version")
        correlation_id = _required_str(payload, "correlation_id")
        schema_version = _required_int(payload, "schema_version")
        desired_hash = _required_str(payload, "desired_hash")
        desired_config = payload.get("desired_config")

        if schema_version != REMOTE_CONFIG_SCHEMA_VERSION:
            raise RemoteConfigError(f"schema_version não suportado: {schema_version}")
        if _required_str(payload, "type") != "config.desired":
            raise RemoteConfigError("type inválido para config remota")
        if _required_str(payload, "device_id") != self.device_id:
            raise RemoteConfigError("device_id divergente")
        if (payload.get("client_id") or None) != self.client_id:
            raise RemoteConfigError("client_id divergente")
        if (payload.get("venue_id") or None) != self.venue_id:
            raise RemoteConfigError("venue_id divergente")
        if not isinstance(desired_config, dict):
            raise RemoteConfigError("desired_config deve ser um objeto")
        if _parse_iso_datetime(_required_str(payload, "expires_at")) <= _now_utc():
            raise RemoteConfigError("mensagem de config expirada")

        desired_config = _prepare_config_payload(
            desired_config,
            config_version=config_version,
            updated_at=_required_str(payload, "issued_at"),
        )
        _validate_signature(payload, desired_hash, self.device_secret)
        _validate_hash(desired_config, desired_hash)
        _validate_remote_config(desired_config)
        if self.venue_id is None and any("venueId" in camera for camera in desired_config["cameras"]):
            raise RemoteConfigError("camera_venue_requires_fixed_device")

        state = self._load_state()
        current_config = self._load_current_config()
        known = max(int(state.get("lastAppliedVersion") or 0), int(state.get("pendingVersion") or 0), int(current_config.get("version") or 0))
        if config_version < known:
            raise RemoteConfigError("stale_config_version")
        if config_version == known:
            pending = state.get("pendingVersion") == known and self.pending_path.exists()
            actual = json.loads(self.pending_path.read_text()) if pending else current_config
            if hash_config(actual) != desired_hash:
                raise RemoteConfigError("config_version_hash_conflict")
            return _ReportResult(status="pending_restart" if pending else "applied",
                config_version=known, correlation_id=correlation_id, requires_restart=pending,
                reported_hash=desired_hash, reported_config=None if pending else actual,
                rejection_reason=None, last_applied_version=state.get("lastAppliedVersion"),
                pending_version=known if pending else None,
                restart_after_apply=pending and bool(payload.get("restart_after_apply", False)))
        desired_processing = desired_config.get("processing", {})
        if desired_processing.get("deferredEnabled") and self.venue_id is None:
            raise RemoteConfigError("deferred_processing_requires_fixed_device")
        current_processing = current_config.get("processing", {})
        for field in ("deferredEnabled", "additionalWindows"):
            if current_processing.get(field) and field not in desired_processing:
                raise RemoteConfigError("deferred_fields_missing_from_desired")
        requires_restart = payload.get("requires_restart")
        if requires_restart is None:
            requires_restart = _requires_restart(current_config, desired_config)
        else:
            requires_restart = bool(requires_restart) or _requires_restart(
                current_config, desired_config
            )
        restart_after_apply = bool(payload.get("restart_after_apply", False))
        if restart_after_apply and not requires_restart:
            raise RemoteConfigError("restart_after_apply sem configuração pendente de restart")

        branding = desired_processing.get('watermark', {}).get('branding')
        if current_processing.get('watermark', {}).get('branding') and not branding:
            raise RemoteConfigError('sponsor_branding_missing_from_desired')
        if branding:
            from src.config.sponsor_banner import prepare_branding
            client_id = self.client_id
            if branding['clientId'] != client_id:
                raise RemoteConfigError('sponsor_client_mismatch')
            prepare_branding(branding, Path(__file__).resolve().parents[3] / 'files')
        layout = desired_processing.get('watermark', {}).get('layout')
        if current_processing.get('watermark', {}).get('layout') and not layout:
            raise RemoteConfigError('watermark_layout_missing_from_desired')
        if layout:
            from src.services.watermark_catalog import prepare_assets
            prepare_assets(layout, Path(__file__).resolve().parents[3] / 'files')

        previous_config = self.config_path.read_bytes() if self.config_path.exists() else None
        previous_state = self.state_path.read_bytes() if self.state_path.exists() else None
        journal = self.config_path.with_name("config.transaction.json")
        _atomic_write_json(journal, {"desired": desired_config, "config_version": config_version,
            "desired_hash": desired_hash, "correlation_id": correlation_id})
        previous_env: str | None = None
        previous_pending = self.pending_path.read_bytes() if self.pending_path.exists() else None
        try:
            if self.env_path is not None:
                previous_env = persist_operational_config(self.env_path, desired_config)
                _audit_log(
                    "config_persisted_to_env",
                    deviceId=self.device_id,
                    configVersion=config_version,
                    envPath=str(self.env_path),
                )

            self._write_pending(desired_config)
            _audit_log(
                "config_pending_written",
                deviceId=self.device_id,
                configVersion=config_version,
                desiredHash=desired_hash,
                pendingPath=str(self.pending_path),
                requiresRestart=bool(requires_restart),
            )
            if requires_restart:
                self._write_state(
                    {
                        **state,
                        "pendingVersion": config_version,
                        "pendingHash": desired_hash,
                        "pendingCorrelationId": correlation_id,
                        "lastStatus": "pending_restart",
                        "lastUpdatedAt": _now_iso(),
                    }
                )
                journal.unlink(missing_ok=True)
                self._prune_env_backups()
                return _ReportResult(
                    status="pending_restart",
                    config_version=config_version,
                    correlation_id=correlation_id,
                    requires_restart=True,
                    reported_hash=desired_hash,
                    reported_config=None,
                    rejection_reason=None,
                    pending_version=config_version,
                    restart_after_apply=restart_after_apply,
                )

            self._promote_pending(desired_config)
            self._write_state(
                {
                    **state,
                    "lastAppliedVersion": config_version,
                    "lastAppliedHash": desired_hash,
                    "lastAppliedAt": _now_iso(),
                    "pendingVersion": None,
                    "pendingHash": None,
                    "pendingCorrelationId": None,
                    "lastStatus": "applied",
                    "lastUpdatedAt": _now_iso(),
                }
            )
        except Exception:
            for path, previous in ((self.config_path, previous_config), (self.state_path, previous_state)):
                if previous is None:
                    path.unlink(missing_ok=True)
                else:
                    _atomic_write_json(path, json.loads(previous))
            reset_config_cache()
            if self.env_path is not None and previous_env is not None:
                restore_env_content(self.env_path, previous_env)
            if previous_pending is None:
                self.pending_path.unlink(missing_ok=True)
            else:
                _atomic_write_json(self.pending_path, json.loads(previous_pending))
            journal.unlink(missing_ok=True)
            raise
        journal.unlink(missing_ok=True)
        self._prune_env_backups()
        _audit_log(
            "config_applied_immediately",
            deviceId=self.device_id,
            configVersion=config_version,
            configPath=str(self.config_path),
            statePath=str(self.state_path),
            reportedHash=desired_hash,
        )
        return _ReportResult(
            status="applied",
            config_version=config_version,
            correlation_id=correlation_id,
            requires_restart=False,
            reported_hash=desired_hash,
            reported_config=desired_config,
            rejection_reason=None,
            last_applied_version=config_version,
        )

    def publish_report(self, result: "_ReportResult") -> bool:
        payload: dict[str, Any] = {
            "type": "config.reported",
            "device_id": self.device_id,
            "client_id": self.client_id,
            "venue_id": self.venue_id,
            "schema_version": REMOTE_CONFIG_SCHEMA_VERSION,
            "config_version": result.config_version,
            "correlation_id": result.correlation_id,
            "status": result.status,
            "requires_restart": result.requires_restart,
            "reported_hash": result.reported_hash,
            "reported_at": _now_iso(),
            "rejection_reason": _sanitize_reason(result.rejection_reason),
            "agent_version": self.agent_version,
        }
        if result.restart is not None:
            payload["restart"] = result.restart
        if result.reported_config is not None:
            payload["reported_config"] = result.reported_config
        if result.last_applied_version is not None:
            payload["last_applied_version"] = result.last_applied_version
        if result.pending_version is not None:
            payload["pending_version"] = result.pending_version
        if self.device_secret:
            payload["signature_version"] = _SIGNATURE_VERSION
            payload["signature"] = sign_reported_config_payload(
                payload=payload,
                device_secret=self.device_secret,
            )
        published = self.mqtt_client.publish_json(
            self.reported_topic,
            payload,
            retain=False,
        )
        _audit_log(
            "config_report_published",
            deviceId=self.device_id,
            topic=self.reported_topic,
            status=result.status,
            configVersion=result.config_version,
            correlationId=result.correlation_id,
            published=published,
            requiresRestart=result.requires_restart,
        )
        return published

    def process_config_request(self, payload: dict[str, Any]) -> bool:
        request_id = _required_str(payload, "request_id")
        if _required_int(payload, "schema_version") != REMOTE_CONFIG_SCHEMA_VERSION:
            raise RemoteConfigError("schema_version não suportado para snapshot")
        if _required_str(payload, "type") != "config.request":
            raise RemoteConfigError("type inválido para solicitação de snapshot")
        if _required_str(payload, "device_id") != self.device_id:
            raise RemoteConfigError("device_id divergente")
        if (payload.get("client_id") or None) != self.client_id:
            raise RemoteConfigError("client_id divergente")
        if (payload.get("venue_id") or None) != self.venue_id:
            raise RemoteConfigError("venue_id divergente")
        _required_str(payload, "requested_at")
        _validate_request_signature(payload, self.device_secret)
        _audit_log(
            "config_request_validated",
            deviceId=self.device_id,
            topic=self.request_topic,
            requestId=request_id,
        )
        published = self.publish_state_snapshot(request_id=request_id)
        try:
            if os.getenv('DEV', '').lower() not in {'1', 'true', 'yes'}:
                self._sync_inventory()
        except Exception as error:
            self._log_inventory_failure(error)
        return published

    def publish_state_snapshot(self, *, request_id: str | None = None) -> bool:
        config_snapshot = _build_state_snapshot_config(self.config_path)
        _validate_remote_config(config_snapshot)
        reported_at = _now_iso()
        config_version = _coerce_config_version(config_snapshot.get("version"))
        reported_hash = hash_config(config_snapshot)
        state = self._load_state()
        last_applied_version = _coerce_config_version(state.get("lastAppliedVersion"))
        pending_version = _pending_version_or_none(state.get("pendingVersion"))
        has_pending_restart = self.pending_path.exists() and pending_version is not None
        if self.pending_path.exists() and pending_version is None:
            mqtt_logger.warning(
                "Snapshot de configuração encontrou config.pending.json sem pendingVersion válido"
            )
        payload: dict[str, Any] = {
            "type": "config.state",
            "device_id": self.device_id,
            "client_id": self.client_id,
            "venue_id": self.venue_id,
            "schema_version": REMOTE_CONFIG_SCHEMA_VERSION,
            "config_version": config_version,
            "request_id": request_id,
            "reported_config": config_snapshot,
            "reported_hash": reported_hash,
            "reported_at": reported_at,
            "has_pending_restart": has_pending_restart,
            "last_applied_version": last_applied_version,
            "pending_version": pending_version,
            "agent_version": self.agent_version,
        }
        if self.device_secret:
            payload["signature_version"] = _SIGNATURE_VERSION
            payload["signature"] = sign_state_snapshot_payload(
                payload=payload,
                device_secret=self.device_secret,
            )
        published = self.mqtt_client.publish_json(
            self.state_topic,
            payload,
            retain=False,
        )
        _audit_log(
            "config_state_published",
            deviceId=self.device_id,
            topic=self.state_topic,
            requestId=request_id,
            configVersion=config_version,
            reportedHash=reported_hash,
            published=published,
            hasPendingRestart=has_pending_restart,
            pendingVersion=pending_version,
        )
        return published

    def _publish_boot_snapshot(self) -> None:
        try:
            self.publish_state_snapshot()
        except Exception as exc:
            mqtt_logger.warning("Falha ao publicar snapshot de configuração no boot: %s", exc)

    def _handle_mqtt_connect(self) -> None:
        self._publish_boot_snapshot()
        self._publish_pending_startup_report()

    def _publish_pending_startup_report(self) -> bool:
        report = self._pending_startup_report
        if report is None:
            return False
        if not self.publish_report(report):
            mqtt_logger.warning(
                "Falha ao publicar config.reported de startup; nova tentativa ocorrerá no próximo connect"
            )
            _audit_log(
                "startup_report_publish_failed",
                deviceId=self.device_id,
                topic=self.reported_topic,
                configVersion=report.config_version,
                status=report.status,
            )
            return False
        mqtt_logger.info(
            "Report de configuração promovida publicado após conexão MQTT: version=%s",
            report.config_version,
        )
        _audit_log(
            "startup_report_published",
            deviceId=self.device_id,
            topic=self.reported_topic,
            configVersion=report.config_version,
            status=report.status,
        )
        self._pending_startup_report = None
        return True

    def _load_current_config(self) -> dict[str, Any]:
        if not self.config_path.exists():
            return {}
        try:
            data = json.loads(self.config_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _load_state(self) -> dict[str, Any]:
        if not self.state_path.exists():
            return {}
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _current_report_snapshot(self) -> tuple[dict[str, Any] | None, str | None]:
        try:
            config_snapshot = _build_state_snapshot_config(self.config_path)
            _validate_remote_config(config_snapshot)
            return config_snapshot, hash_config(config_snapshot)
        except Exception as exc:
            mqtt_logger.warning(
                "Falha ao montar snapshot atual para report de rejeição: %s",
                exc,
            )
            return None, None

    def _write_pending(self, config_data: dict[str, Any]) -> None:
        _atomic_write_json(self.pending_path, config_data)

    def _write_state(self, state: dict[str, Any]) -> None:
        _atomic_write_json(self.state_path, state)

    def _promote_pending(self, config_data: dict[str, Any]) -> None:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        if self.config_path.exists():
            shutil.copy2(self.config_path, self.backup_path)
        _atomic_write_json(self.config_path, config_data)
        try:
            self.pending_path.unlink()
        except FileNotFoundError:
            pass
        reset_config_cache()


class _ReportResult:
    def __init__(
        self,
        *,
        status: str,
        config_version: int | None,
        correlation_id: str | None,
        requires_restart: bool,
        reported_hash: str | None,
        reported_config: dict[str, Any] | None,
        rejection_reason: str | None,
        last_applied_version: int | None = None,
        pending_version: int | None = None,
        restart_after_apply: bool = False,
    ):
        self.status = status
        self.config_version = config_version
        self.correlation_id = correlation_id
        self.requires_restart = requires_restart
        self.reported_hash = reported_hash
        self.reported_config = reported_config
        self.rejection_reason = rejection_reason
        self.last_applied_version = last_applied_version
        self.pending_version = pending_version
        self.restart_after_apply = restart_after_apply
        self.restart = None


def apply_pending_config_on_startup(config_path: Path | None = None) -> _ReportResult | None:
    effective_config_path = config_path or get_config_path()
    pending_path = effective_config_path.with_name("config.pending.json")
    state_path = effective_config_path.with_name("config.state.json")
    backup_path = effective_config_path.with_name("config.backup.json")

    try:
        _recover_config_transaction(effective_config_path)
        if not pending_path.exists():
            return None
        pending_data = json.loads(pending_path.read_text(encoding="utf-8"))
        if not isinstance(pending_data, dict):
            raise RemoteConfigError("config.pending.json deve conter um objeto JSON")

        _validate_remote_config(pending_data)
        _verify_staged_watermarks(pending_data)

        state: dict[str, Any] = {}
        if state_path.exists():
            loaded_state = json.loads(state_path.read_text(encoding="utf-8"))
            if isinstance(loaded_state, dict):
                state = loaded_state

        applied_version = state.get("pendingVersion")
        if not isinstance(applied_version, int):
            applied_version = pending_data.get("version")
        if not isinstance(applied_version, int) or applied_version <= 0:
            raise RemoteConfigError("pendingVersion ausente para promover config pendente")

        if applied_version < max(int(state.get("lastAppliedVersion") or 0), 0):
            raise RemoteConfigError("stale_pending_config_version")
        computed_hash = hash_config(pending_data)
        pending_hash = state.get("pendingHash")
        if pending_hash is not None and pending_hash != computed_hash:
            raise RemoteConfigError("pendingHash divergente do conteúdo pendente")

        applied_hash = pending_hash if isinstance(pending_hash, str) else computed_hash
        correlation_id = state.get("pendingCorrelationId")
        applied_at = _now_iso()

        effective_config_path.parent.mkdir(parents=True, exist_ok=True)
        if effective_config_path.exists():
            shutil.copy2(effective_config_path, backup_path)
        _atomic_write_json(effective_config_path, pending_data)
        pending_path.unlink(missing_ok=True)
        _atomic_write_json(
            state_path,
            {
                **state,
                "lastAppliedVersion": applied_version,
                "lastAppliedHash": applied_hash,
                "lastAppliedAt": applied_at,
                "pendingVersion": None,
                "pendingHash": None,
                "pendingCorrelationId": None,
                "lastStatus": "applied",
                "lastUpdatedAt": applied_at,
            },
        )
        reset_config_cache()
        mqtt_logger.info(
            "Configuração pendente promovida na inicialização: version=%s",
            applied_version,
        )
        _audit_log(
            "pending_config_promoted_on_startup",
            configPath=str(effective_config_path),
            pendingPath=str(pending_path),
            statePath=str(state_path),
            configVersion=applied_version,
            reportedHash=applied_hash,
        )
        return _ReportResult(
            status="applied",
            config_version=applied_version,
            correlation_id=correlation_id if isinstance(correlation_id, str) else None,
            requires_restart=False,
            reported_hash=applied_hash,
            reported_config=pending_data,
            rejection_reason=None,
            last_applied_version=applied_version,
        )
    except Exception as exc:
        mqtt_logger.warning("Falha ao promover config.pending.json no boot: %s", exc)
        _audit_log(
            "pending_config_promotion_failed",
            configPath=str(effective_config_path),
            pendingPath=str(pending_path),
            statePath=str(state_path),
            reason=str(exc),
        )
        return None


def _prepare_config_payload(
    config_data: dict[str, Any],
    *,
    config_version: int,
    updated_at: str,
) -> dict[str, Any]:
    prepared = copy.deepcopy(config_data)
    if "version" in prepared and prepared["version"] != config_version:
        raise RemoteConfigError("desired_config.version diverge de config_version")
    prepared["version"] = config_version
    prepared["updatedAt"] = updated_at
    return prepared


def _validate_signature(
    payload: dict[str, Any],
    desired_hash: str,
    device_secret: str,
) -> None:
    if not device_secret:
        raise RemoteConfigError("DEVICE_SECRET ausente para validar config remota")
    signature = _required_str(payload, "signature")
    signature_version = str(payload.get("signature_version") or _SIGNATURE_VERSION)
    if signature_version != _SIGNATURE_VERSION:
        raise RemoteConfigError("signature_version não suportada")
    canonical = _canonical_signature_payload(payload, desired_hash)
    expected = hmac_sha256_base64(device_secret, canonical)
    if not hmac.compare_digest(signature, expected):
        raise RemoteConfigError("assinatura de config inválida")


def _canonical_signature_payload(payload: dict[str, Any], desired_hash: str) -> str:
    parts = [
            "v1",
            "CONFIG_DESIRED",
            _required_str(payload, "device_id"),
            str(_required_int(payload, "config_version")),
            _required_str(payload, "correlation_id"),
            _required_str(payload, "issued_at"),
            _required_str(payload, "expires_at"),
            desired_hash,
        ]
    if "restart_after_apply" in payload:
        parts.append("restart" if payload.get("restart_after_apply") else "no_restart")
    return ":".join(parts)


def _canonical_report_signature_payload(payload: dict[str, Any]) -> str:
    config_version = payload.get("config_version")
    canonical = ":".join(
        [
            "v1",
            "CONFIG_REPORTED",
            _required_str(payload, "device_id"),
            str(config_version if isinstance(config_version, int) else ""),
            str(payload.get("correlation_id") or ""),
            _required_str(payload, "reported_at"),
            _required_str(payload, "status"),
            str(payload.get("reported_hash") or ""),
        ]
    )

    if "restart" in payload:
        restart = payload["restart"]
        canonical += ":restart:" + ":".join(str(restart.get(key) or "") for key in ("request_id", "status", "stage", "error_code"))
    return canonical


def _canonical_request_signature_payload(payload: dict[str, Any]) -> str:
    return ":".join(
        [
            "v1",
            "CONFIG_REQUEST",
            _required_str(payload, "device_id"),
            _required_str(payload, "request_id"),
            _required_str(payload, "requested_at"),
        ]
    )


def _canonical_state_signature_payload(payload: dict[str, Any]) -> str:
    config_version = payload.get("config_version")
    return ":".join(
        [
            "v1",
            "CONFIG_STATE",
            _required_str(payload, "device_id"),
            str(config_version if isinstance(config_version, int) else ""),
            str(payload.get("request_id") or ""),
            _required_str(payload, "reported_at"),
            _required_str(payload, "reported_hash"),
        ]
    )


def _validate_request_signature(payload: dict[str, Any], device_secret: str) -> None:
    if not device_secret:
        raise RemoteConfigError("DEVICE_SECRET ausente para validar solicitação de snapshot")
    signature = _required_str(payload, "signature")
    signature_version = str(payload.get("signature_version") or _SIGNATURE_VERSION)
    if signature_version != _SIGNATURE_VERSION:
        raise RemoteConfigError("signature_version não suportada")
    expected = hmac_sha256_base64(
        device_secret,
        _canonical_request_signature_payload(payload),
    )
    if not hmac.compare_digest(signature, expected):
        raise RemoteConfigError("assinatura de solicitação inválida")


def _validate_hash(config_data: dict[str, Any], desired_hash: str) -> None:
    expected = hash_config(config_data)
    if desired_hash != expected:
        raise RemoteConfigError("desired_hash divergente")


def _validate_remote_config(config_data: dict[str, Any]) -> None:
    missing = sorted(key for key in _REQUIRED_REMOTE_CONFIG_KEYS if key not in config_data)
    required_errors = [
        f"desired_config deve incluir domínio {key}" for key in missing
    ]
    allowlist_errors = _validate_allowlist(config_data)
    schema_errors = validate_config_dict(config_data)
    errors = required_errors + allowlist_errors + schema_errors
    if errors:
        raise RemoteConfigError("; ".join(errors))


def _validate_allowlist(value: Any, path: tuple[str, ...] = ()) -> list[str]:
    errors: list[str] = []
    if isinstance(value, dict):
        allowed = _ALLOWED_KEYS_BY_PATH.get(path)
        for key, child in value.items():
            normalized_key = str(key)
            marker_key = normalized_key.lower().replace("-", "").replace(".", "")
            child_path = path + (normalized_key,)
            if child_path not in _ALLOWED_TOKEN_PATHS and any(
                marker in marker_key for marker in _FORBIDDEN_KEY_MARKERS
            ):
                errors.append(f"{_format_path(path + (normalized_key,))} não é permitido")
            if allowed is not None and normalized_key not in allowed:
                errors.append(f"{_format_path(path + (normalized_key,))} não é permitido")
            errors.extend(_validate_allowlist(child, child_path))
    elif isinstance(value, list):
        list_path = path + ("*",)
        for item in value:
            errors.extend(_validate_allowlist(item, list_path))
    elif path[-1:] == ("rtspUrl",) and isinstance(value, str):
        stripped = value.strip()
        if stripped.startswith("rtsp://") and "@" in stripped.split("://", 1)[1].split("/", 1)[0]:
            errors.append(f"{_format_path(path)} não pode conter credenciais em texto plano")
    return errors


def _sanitize_rtsp_url_for_mqtt(url: str | None) -> str | None:
    """Strip inline credentials from RTSP URLs before MQTT publication."""
    if not url or not isinstance(url, str):
        return url
    stripped = url.strip()
    if stripped.startswith("rtsp://") and "@" in stripped.split("://", 1)[1].split("/", 1)[0]:
        return "[CREDENTIALS_IN_ENV]"
    return url


def _requires_restart(current: dict[str, Any], desired: dict[str, Any]) -> bool:
    for restart_path in _RESTART_PATHS:
        if _has_path(desired, restart_path) and _get_by_path(
            current, restart_path
        ) != _get_by_path(desired, restart_path):
            return True
    return False


def _has_path(data: dict[str, Any], path: tuple[str, ...]) -> bool:
    value: Any = data
    for part in path:
        if not isinstance(value, dict) or part not in value:
            return False
        value = value[part]
    return True


def _get_by_path(data: dict[str, Any], path: tuple[str, ...]) -> Any:
    value: Any = data
    for part in path:
        if not isinstance(value, dict) or part not in value:
            return None
        value = value[part]
    return value


def hash_config(config_data: dict[str, Any]) -> str:
    canonical = json.dumps(
        config_data,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return f"{_HASH_PREFIX}{hashlib.sha256(canonical.encode('utf-8')).hexdigest()}"


def sign_desired_config_payload(
    *,
    payload: dict[str, Any],
    device_secret: str,
) -> str:
    desired_hash = _required_str(payload, "desired_hash")
    canonical = _canonical_signature_payload(payload, desired_hash)
    return hmac_sha256_base64(device_secret, canonical)


def sign_reported_config_payload(
    *,
    payload: dict[str, Any],
    device_secret: str,
) -> str:
    canonical = _canonical_report_signature_payload(payload)
    return hmac_sha256_base64(device_secret, canonical)


def sign_request_config_payload(
    *,
    payload: dict[str, Any],
    device_secret: str,
) -> str:
    canonical = _canonical_request_signature_payload(payload)
    return hmac_sha256_base64(device_secret, canonical)


def sign_state_snapshot_payload(
    *,
    payload: dict[str, Any],
    device_secret: str,
) -> str:
    canonical = _canonical_state_signature_payload(payload)
    return hmac_sha256_base64(device_secret, canonical)


def _build_state_snapshot_config(config_path: Path | None = None) -> dict[str, Any]:
    config = get_effective_config(config_path)
    snapshot = {
        "version": int(config.config_version),
        "updatedAt": config.updated_at or _now_iso(),
        "capture": {
            "segmentSeconds": config.capture.segment_seconds,
            "preSegments": config.capture.pre_segments,
            "postSegments": config.capture.post_segments,
            "rtsp": {
                "maxRetries": config.capture.rtsp.max_retries,
                "timeoutSeconds": config.capture.rtsp.timeout_seconds,
                "startupCheckSeconds": config.capture.rtsp.startup_check_seconds,
                "profile": config.capture.rtsp.profile,
                "reencode": config.capture.rtsp.reencode,
                "fps": config.capture.rtsp.fps,
                "gop": config.capture.rtsp.gop,
                "preset": config.capture.rtsp.preset,
                "crf": config.capture.rtsp.crf,
                "useWallclockTimestamps": config.capture.rtsp.use_wallclock_timestamps,
                "lowLatencyInput": config.capture.rtsp.low_latency_input,
                "lowDelayCodecFlags": config.capture.rtsp.low_delay_codec_flags,
            },
            "v4l2": {
                "device": config.capture.v4l2.device,
                "framerate": config.capture.v4l2.framerate,
                "videoSize": config.capture.v4l2.video_size,
            },
        },
        "cameras": [
            {
                "id": camera.id,
                **({"venueId": camera.venue_id} if camera.venue_id is not None else {}),
                "name": camera.name,
                "enabled": camera.enabled,
                "sourceType": camera.source_type,
                "rtspUrl": _sanitize_rtsp_url_for_mqtt(camera.rtsp_url),
                "picoTriggerToken": camera.pico_trigger_token,
                "preSegments": camera.pre_segments,
                "postSegments": camera.post_segments,
            }
            for camera in config.cameras
        ],
        "triggers": {
            "source": config.triggers.source,
            "maxWorkers": config.triggers.max_workers,
            "pico": {
                "globalToken": config.triggers.pico.global_token,
            },
            "gpio": {
                "pin": config.triggers.gpio.pin,
                "debounceMs": config.triggers.gpio.debounce_ms,
                "cooldownSeconds": config.triggers.gpio.cooldown_seconds,
            },
        },
        "processing": {
            "deferredEnabled": config.processing.deferred_enabled,
            "additionalWindows": config.processing.additional_windows,
            "lightMode": config.processing.light_mode,
            "maxAttempts": config.processing.max_attempts,
            "verticalFormat": config.processing.vertical_format,
            "hqCrf": config.processing.hq_crf,
            "hqPreset": config.processing.hq_preset,
            "lmCrf": config.processing.lm_crf,
            "lmPreset": config.processing.lm_preset,
            "watermark": {
                **(
                    {"compositionMode": config.processing.watermark.composition_mode}
                    if config.processing.watermark.composition_mode else {}
                ),
                **({"branding": config.processing.watermark.branding} if config.processing.watermark.branding is not None else {}),
                **({"layout": config.processing.watermark.layout} if config.processing.watermark.layout is not None else {}),
                "relativeWidth": config.processing.watermark.relative_width,
                "opacity": config.processing.watermark.opacity,
                "margin": config.processing.watermark.margin,
            },
        },
        "operationWindow": {
            "timeZone": config.operation_window.time_zone,
            "start": config.operation_window.start,
            "end": config.operation_window.end,
        },
        "mqtt": {
            "enabled": config.mqtt.enabled,
            "broker": {
                "host": config.mqtt.broker.host,
                "port": config.mqtt.broker.port,
                "tls": config.mqtt.broker.tls,
            },
            "keepaliveSeconds": config.mqtt.keepalive_seconds,
            "heartbeatIntervalSeconds": config.mqtt.heartbeat_interval_seconds,
            "topicPrefix": config.mqtt.topic_prefix,
            "qos": config.mqtt.qos,
            "retainPresence": config.mqtt.retain_presence,
        },
    }
    return _normalize_snapshot_value(snapshot)


def _coerce_config_version(value: Any) -> int:
    if isinstance(value, int) and value >= 0:
        return value
    return 0


def _pending_version_or_none(value: Any) -> int | None:
    if isinstance(value, int) and value >= 1:
        return value
    return None


def _normalize_snapshot_value(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _normalize_snapshot_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_normalize_snapshot_value(item) for item in value]
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    from src.infrastructure.filesystem.deferred_repository import atomic_json
    atomic_json(path, data)


def _verify_staged_watermarks(config):
    branding = config.get('processing', {}).get('watermark', {}).get('branding')
    if branding:
        from src.config.sponsor_banner import prepare_branding
        prepare_branding(branding, Path(__file__).resolve().parents[3] / 'files', download=False)
    layout = config.get('processing', {}).get('watermark', {}).get('layout')
    if layout:
        from src.services.watermark_catalog import verify_local_assets
        verify_local_assets(layout, Path(__file__).resolve().parents[3] / 'files')


def _recover_config_transaction(path: Path) -> None:
    journal = path.with_name("config.transaction.json")
    if not journal.exists():
        return
    data = json.loads(journal.read_text())
    desired = data["desired"]
    _validate_remote_config(desired)
    _validate_hash(desired, data["desired_hash"])
    state_path = path.with_name("config.state.json")
    state = json.loads(state_path.read_text()) if state_path.exists() else {}
    current = json.loads(path.read_text()) if path.exists() else {}
    known = max(int(state.get("lastAppliedVersion") or 0), int(state.get("pendingVersion") or 0), int(current.get("version") or 0))
    if data["config_version"] < known:
        journal.unlink()
        return
    if data["config_version"] == current.get("version") and hash_config(current) != data["desired_hash"]:
        raise RemoteConfigError("config_transaction_hash_conflict")
    _verify_staged_watermarks(desired)
    env_path = os.getenv("GN_HOST_ENV_PATH")
    if env_path:
        persist_operational_config(Path(env_path), desired)
    _atomic_write_json(path.with_name("config.pending.json"), desired)
    _atomic_write_json(state_path, {**state, "pendingVersion": data["config_version"],
        "pendingHash": data["desired_hash"], "pendingCorrelationId": data["correlation_id"]})
    journal.unlink()


def _required_str(payload: dict[str, Any], key: str) -> str:
    value = payload.get(key)
    if value is None or str(value).strip() == "":
        raise RemoteConfigError(f"{key} é obrigatório")
    return str(value).strip()


def _required_int(payload: dict[str, Any], key: str) -> int:
    value = payload.get(key)
    if not isinstance(value, int):
        raise RemoteConfigError(f"{key} deve ser inteiro")
    return value


def _safe_int_from_payload(raw_payload: bytes) -> int | None:
    try:
        payload = json.loads(raw_payload.decode("utf-8"))
        if isinstance(payload, dict) and isinstance(payload.get("config_version"), int):
            return payload["config_version"]
    except Exception:
        return None
    return None


def _parse_iso_datetime(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise RemoteConfigError(f"timestamp inválido: {value!r}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _now_iso() -> str:
    return _now_utc().isoformat()


def _format_path(path: tuple[str, ...]) -> str:
    return ".".join(path).replace(".*.", "[].")


def _sanitize_reason(reason: str | None) -> str | None:
    if not reason:
        return None
    sanitized = str(reason).replace("\n", " ").replace("\r", " ")
    return sanitized[:240]
