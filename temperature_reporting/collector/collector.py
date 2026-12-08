#!/usr/bin/env python3
"""Read simple_secure_chat serial output and forward sensor reports."""

from __future__ import annotations

import json
import logging
import math
import os
import re
import sqlite3
import time
import uuid
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

import serial

LOG = logging.getLogger("temperature_collector")
MESSAGE_HEADER = re.compile(r"^\((?:DIRECT|FLOOD)\) MSG -> from (.+)$")
TEMPERATURE_LIST_MESSAGE = re.compile(
    r"^DS18B20:\s*(?P<readings>[^;]+?)"
    r"(?:;\s*Battery:\s*(?P<battery>(?:\d+(?:\.\d*)?|\.\d+))\s*V)?$"
)
NAMED_TEMPERATURE = re.compile(
    r"^(?P<name>[A-Za-z0-9_-]{1,12})="
    r"(?:(?P<temperature>-?(?:\d+(?:\.\d*)?|\.\d+))\s*C|unavailable)$"
)
LEGACY_TEMPERATURE = re.compile(
    r"^(?P<temperature>-?(?:\d+(?:\.\d*)?|\.\d+))\s*C$"
)
UNAVAILABLE_MESSAGE = re.compile(
    r"^DS18B20 sensor unavailable"
    r"(?:;\s*Battery:\s*((?:\d+(?:\.\d*)?|\.\d+))\s*V)?$"
)
DEVICE_ID_PATTERN = re.compile(r"^[0-9a-fA-F]{64}$")
RETRYABLE_HTTP_STATUSES = {408, 425, 429}


@dataclass(frozen=True)
class Config:
    serial_port: str
    serial_baud: int
    api_url: str
    api_token: str
    device_map: dict[str, str]
    spool_path: Path


class DeliveryError(Exception):
    """An API delivery failed; retryable marks errors worth retrying later."""

    def __init__(self, message: str, retryable: bool) -> None:
        super().__init__(message)
        self.retryable = retryable


def parse_device_map(value: str) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for entry in value.split(","):
        name, separator, device_id = entry.strip().partition("=")
        name = name.strip()
        device_id = device_id.strip()
        if not separator or not name or not DEVICE_ID_PATTERN.fullmatch(device_id):
            raise ValueError(
                "SENSOR_DEVICE_MAP entries must be contact-name=64-character-public-key"
            )
        if name in mapping:
            raise ValueError(f"Duplicate contact name in SENSOR_DEVICE_MAP: {name}")
        mapping[name] = device_id.lower()
    if not mapping:
        raise ValueError("SENSOR_DEVICE_MAP must contain at least one sensor")
    return mapping


def load_config() -> Config:
    serial_port = os.environ.get("SERIAL_PORT", "").strip()
    api_url = os.environ.get("API_URL", "").strip()
    api_token = os.environ.get("API_TOKEN", "").strip()
    if not serial_port:
        raise ValueError("SERIAL_PORT is required")
    if len(api_token) < 32:
        raise ValueError("API_TOKEN must be set to a value of at least 32 characters")

    parsed_url = urlparse(api_url)
    if not parsed_url.hostname or parsed_url.scheme not in {"https", "http"}:
        raise ValueError("API_URL must be an absolute HTTP(S) URL")
    if parsed_url.scheme != "https" and parsed_url.hostname not in {
        "localhost",
        "127.0.0.1",
        "::1",
    }:
        raise ValueError("API_URL must use HTTPS except for localhost testing")

    try:
        serial_baud = int(os.environ.get("SERIAL_BAUD", "115200"))
    except ValueError as exc:
        raise ValueError("SERIAL_BAUD must be an integer") from exc
    if serial_baud <= 0:
        raise ValueError("SERIAL_BAUD must be positive")

    return Config(
        serial_port=serial_port,
        serial_baud=serial_baud,
        api_url=api_url,
        api_token=api_token,
        device_map=parse_device_map(os.environ.get("SENSOR_DEVICE_MAP", "")),
        spool_path=Path(
            os.environ.get(
                "SPOOL_PATH",
                "/var/lib/meshcore-temperature/spool.sqlite3",
            )
        ),
    )


class MessageParser:
    """Associate each secure-chat text line with its preceding sender header."""

    def __init__(self, device_map: dict[str, str]) -> None:
        self._device_map = device_map
        self._pending_sender: str | None = None

    def feed(self, line: str) -> list[dict[str, Any]] | None:
        line = line.strip()
        header = MESSAGE_HEADER.fullmatch(line)
        if header:
            self._pending_sender = header.group(1).strip()
            return None

        sender = self._pending_sender
        self._pending_sender = None
        if sender is None:
            return None

        report_match = TEMPERATURE_LIST_MESSAGE.fullmatch(line)
        legacy_unavailable = UNAVAILABLE_MESSAGE.fullmatch(line)
        if report_match is None and legacy_unavailable is None:
            return None

        battery_text = (
            report_match.group("battery")
            if report_match is not None
            else legacy_unavailable.group(1)
        )
        battery_voltage = float(battery_text) if battery_text is not None else None
        if battery_voltage is not None and (
            not math.isfinite(battery_voltage) or not 0 < battery_voltage <= 10
        ):
            LOG.error("Ignoring report with out-of-range battery voltage: %s", line)
            return None

        if legacy_unavailable is not None:
            parsed_readings = [("DS18B20", None, "unavailable")]
        else:
            readings_text = report_match.group("readings")
            parsed_readings: list[tuple[str, float | None, str]] = []
            seen_names: set[str] = set()
            for item in readings_text.split(","):
                item = item.strip()
                named_match = NAMED_TEMPERATURE.fullmatch(item)
                legacy_match = LEGACY_TEMPERATURE.fullmatch(item)
                if named_match is not None:
                    name = named_match.group("name")
                    temperature_text = named_match.group("temperature")
                    status = "ok" if temperature_text is not None else "unavailable"
                    temperature_c = (
                        float(temperature_text) if temperature_text is not None else None
                    )
                elif legacy_match is not None and len(readings_text.split(",")) == 1:
                    name = "DS18B20"
                    temperature_c = float(legacy_match.group("temperature"))
                    status = "ok"
                else:
                    LOG.error("Ignoring malformed DS18B20 reading: %s", item)
                    return None

                if name in seen_names:
                    LOG.error("Ignoring duplicate DS18B20 probe name: %s", name)
                    return None
                seen_names.add(name)
                if temperature_c is not None and (
                    not math.isfinite(temperature_c) or not -55 <= temperature_c <= 125
                ):
                    LOG.error("Ignoring out-of-range DS18B20 temperature: %s", item)
                    return None
                parsed_readings.append((name, temperature_c, status))

            if not parsed_readings:
                return None

        device_id = self._device_map.get(sender)
        if device_id is None:
            LOG.error(
                "Received a temperature report from unmapped contact %r; "
                "add it to SENSOR_DEVICE_MAP",
                sender,
            )
            return None
        return [
            {
                "event_id": str(uuid.uuid4()),
                "device_id": device_id,
                "sensor_name": sender,
                "probe_name": probe_name,
                "temperature_c": temperature_c,
                "battery_voltage": battery_voltage,
                "status": status,
                "message": line,
            }
            for probe_name, temperature_c, status in parsed_readings
        ]


class LocalSpool:
    """Persist reports locally until the remote API accepts them."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self._path)) as connection, connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS pending_reports (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    payload TEXT NOT NULL
                )
                """
            )

    def add(self, payload: dict[str, Any]) -> None:
        with closing(sqlite3.connect(self._path)) as connection, connection:
            connection.execute(
                "INSERT INTO pending_reports (payload) VALUES (?)",
                (json.dumps(payload, separators=(",", ":")),),
            )

    def oldest(self) -> tuple[int, dict[str, Any]] | None:
        with closing(sqlite3.connect(self._path)) as connection, connection:
            row = connection.execute(
                "SELECT id, payload FROM pending_reports ORDER BY id LIMIT 1"
            ).fetchone()
        if row is None:
            return None
        return int(row[0]), json.loads(row[1])

    def remove(self, report_id: int) -> None:
        with closing(sqlite3.connect(self._path)) as connection, connection:
            connection.execute("DELETE FROM pending_reports WHERE id = ?", (report_id,))


def post_reading(
    api_url: str, api_token: str, payload: dict[str, Any], timeout: float = 10
) -> None:
    request = Request(
        api_url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_token}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            if not 200 <= response.status < 300:
                raise DeliveryError(
                    f"API returned unexpected HTTP status {response.status}",
                    retryable=response.status >= 500,
                )
    except HTTPError as exc:
        raise DeliveryError(
            f"API rejected report with HTTP {exc.code}",
            retryable=exc.code in RETRYABLE_HTTP_STATUSES or exc.code >= 500,
        ) from exc
    except (TimeoutError, URLError, OSError) as exc:
        raise DeliveryError(f"API request failed: {exc}", retryable=True) from exc


def flush_pending(spool: LocalSpool, config: Config) -> None:
    while True:
        item = spool.oldest()
        if item is None:
            return
        report_id, payload = item
        try:
            post_reading(config.api_url, config.api_token, payload)
        except DeliveryError as exc:
            level = logging.WARNING if exc.retryable else logging.ERROR
            LOG.log(level, "Report %s remains in local spool: %s", report_id, exc)
            return
        spool.remove(report_id)
        LOG.info("Forwarded report %s for %s", report_id, payload["sensor_name"])


def run(config: Config) -> None:
    spool = LocalSpool(config.spool_path)
    parser = MessageParser(config.device_map)
    last_flush = time.monotonic()
    LOG.info("Opening gateway serial port %s at %d baud", config.serial_port, config.serial_baud)

    with serial.Serial(config.serial_port, config.serial_baud, timeout=1) as port:
        while True:
            raw_line = port.readline()
            if raw_line:
                line = raw_line.decode("utf-8", errors="replace").strip()
                reports = parser.feed(line)
                if reports is not None:
                    for report in reports:
                        spool.add(report)
                    LOG.info(
                        "Queued %d temperature probe report(s) from %s",
                        len(reports),
                        reports[0]["sensor_name"],
                    )

            now = time.monotonic()
            if raw_line or now - last_flush >= 15:
                flush_pending(spool, config)
                last_flush = now


def main() -> None:
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    try:
        run(load_config())
    except KeyboardInterrupt:
        LOG.info("Collector stopped")


if __name__ == "__main__":
    main()
