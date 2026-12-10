from __future__ import annotations

import os
import secrets
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Annotated, AsyncGenerator, Literal, Mapping
from uuid import UUID

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from psycopg.rows import dict_row

DB_CONFIG = {
    "host": os.environ.get("DB_HOST", "localhost"),
    "port": int(os.environ.get("DB_PORT", "5432")),
    "dbname": os.environ.get("DB_NAME", "temperatures"),
    "user": os.environ.get("DB_USER", "temperatures"),
    "password": os.environ.get("DB_PASSWORD", ""),
}
SCHEMA = (
    """
CREATE TABLE IF NOT EXISTS temperature_readings (
    id BIGSERIAL PRIMARY KEY,
    event_id UUID NOT NULL UNIQUE,
    device_id CHAR(64) NOT NULL,
    sensor_name VARCHAR(64) NOT NULL,
    probe_name VARCHAR(16) NOT NULL DEFAULT 'DS18B20',
    temperature_c DOUBLE PRECISION,
    battery_voltage DOUBLE PRECISION,
    status VARCHAR(16) NOT NULL CHECK (status IN ('ok', 'unavailable')),
    message VARCHAR(160) NOT NULL,
    received_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (
        (status = 'ok' AND temperature_c IS NOT NULL)
        OR (status = 'unavailable' AND temperature_c IS NULL)
    )
)
""",
    """
CREATE INDEX IF NOT EXISTS temperature_readings_device_time
    ON temperature_readings (device_id, received_at DESC)
""",
"""
ALTER TABLE temperature_readings
ADD COLUMN IF NOT EXISTS battery_voltage DOUBLE PRECISION
""",
    """
ALTER TABLE temperature_readings
ADD COLUMN IF NOT EXISTS probe_name VARCHAR(16) NOT NULL DEFAULT 'DS18B20'
""",
)

bearer_scheme = HTTPBearer(auto_error=False)


class ReadingInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: UUID
    device_id: str = Field(pattern=r"^[0-9a-fA-F]{64}$")
    sensor_name: str = Field(min_length=1, max_length=64)
    probe_name: str = Field(
        default="DS18B20",
        min_length=1,
        max_length=16,
        pattern=r"^[A-Za-z0-9_-]+$",
    )
    temperature_c: float | None = Field(default=None, ge=-55, le=125)
    battery_voltage: float | None = Field(default=None, gt=0, le=10)
    status: Literal["ok", "unavailable"]
    message: str = Field(min_length=1, max_length=160)

    @field_validator("device_id")
    @classmethod
    def normalize_device_id(cls, value: str) -> str:
        return value.lower()

    @model_validator(mode="after")
    def check_status_temperature(self) -> ReadingInput:
        if (self.status == "ok") != (self.temperature_c is not None):
            raise ValueError("temperature_c must be present only when status is 'ok'")
        return self


class ReadingOutput(ReadingInput):
    id: int
    received_at: str


class DeviceOutput(BaseModel):
    device_id: str
    sensor_name: str
    last_received_at: str


class ProbeOutput(BaseModel):
    device_id: str
    sensor_name: str
    probe_name: str


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncGenerator[None, None]:
    api_token = os.environ.get("API_TOKEN", "")
    database_password = DB_CONFIG["password"]
    if len(api_token) < 32 or api_token.startswith("REPLACE_"):
        raise RuntimeError("Set API_TOKEN to a random value of at least 32 characters")
    if not database_password or database_password.startswith("REPLACE_"):
        raise RuntimeError("Set POSTGRES_PASSWORD to a strong random value")
    with psycopg.connect(**DB_CONFIG) as connection:
        for statement in SCHEMA:
            connection.execute(statement)
    yield


app = FastAPI(title="MeshCore temperature service", lifespan=lifespan)


def require_api_token(
    credentials: Annotated[
        HTTPAuthorizationCredentials | None,
        Depends(bearer_scheme),
    ],
) -> None:
    expected_token = os.environ.get("API_TOKEN", "")
    if len(expected_token) < 32:
        raise HTTPException(status_code=503, detail="Ingestion token is not configured")
    if credentials is None or not secrets.compare_digest(
        credentials.credentials, expected_token
    ):
        raise HTTPException(status_code=401, detail="Invalid or missing bearer token")


def timestamp_iso(value: object) -> str:
    if not isinstance(value, datetime):
        raise TypeError("Database timestamp is not a datetime")
    return value.isoformat()


def reading_output(row: Mapping[str, object]) -> ReadingOutput:
    values = dict(row)
    values["received_at"] = timestamp_iso(values["received_at"])
    return ReadingOutput.model_validate(values)


@app.get("/", response_class=HTMLResponse)
def dashboard() -> HTMLResponse:
    page = Path(__file__).with_name("dashboard.html").read_text(encoding="utf-8")
    return HTMLResponse(page)


@app.get("/api/health")
def health() -> dict[str, str]:
    with psycopg.connect(**DB_CONFIG) as connection:
        connection.execute("SELECT 1")
    return {"status": "ok"}


@app.post(
    "/api/readings",
    response_model=ReadingOutput,
    status_code=201,
    dependencies=[Depends(require_api_token)],
)
def create_reading(reading: ReadingInput) -> ReadingOutput:
    with psycopg.connect(**DB_CONFIG, row_factory=dict_row) as connection:
        row = connection.execute(
            """
            INSERT INTO temperature_readings
                (event_id, device_id, sensor_name, probe_name, temperature_c,
                 battery_voltage, status, message)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (event_id) DO UPDATE
                SET event_id = EXCLUDED.event_id
            RETURNING id, device_id, sensor_name, probe_name, temperature_c,
                      battery_voltage, status, event_id, message, received_at
            """,
            (
                reading.event_id,
                reading.device_id,
                reading.sensor_name,
                reading.probe_name,
                reading.temperature_c,
                reading.battery_voltage,
                reading.status,
                reading.message,
            ),
        ).fetchone()
    if row is None:
        raise RuntimeError("Database insert did not return the stored reading")
    return reading_output(row)


@app.get("/api/readings", response_model=list[ReadingOutput])
def list_readings(
    limit: Annotated[int, Query(ge=1, le=1000)] = 500,
    device_id: Annotated[str | None, Query(pattern=r"^[0-9a-fA-F]{64}$")] = None,
) -> list[ReadingOutput]:
    with psycopg.connect(**DB_CONFIG, row_factory=dict_row) as connection:
        if device_id is None:
            rows = connection.execute(
                """
                SELECT id, device_id, sensor_name, probe_name, temperature_c,
                       battery_voltage, status, event_id, message, received_at
                FROM temperature_readings
                ORDER BY received_at DESC
                LIMIT %s
                """,
                (limit,),
            ).fetchall()
        else:
            rows = connection.execute(
                """
                SELECT id, device_id, sensor_name, probe_name, temperature_c,
                       battery_voltage, status, event_id, message, received_at
                FROM temperature_readings
                WHERE device_id = %s
                ORDER BY received_at DESC
                LIMIT %s
                """,
                (device_id.lower(), limit),
            ).fetchall()
    return [reading_output(row) for row in rows]


@app.get("/api/probes", response_model=list[ProbeOutput])
def list_probes(
    device_id: Annotated[str | None, Query(pattern=r"^[0-9a-fA-F]{64}$")] = None,
) -> list[ProbeOutput]:
    normalized_device_id = device_id.lower() if device_id is not None else None
    with psycopg.connect(**DB_CONFIG, row_factory=dict_row) as connection:
        if normalized_device_id is None:
            rows = connection.execute(
                """
                SELECT DISTINCT device_id, sensor_name, probe_name
                FROM temperature_readings
                ORDER BY sensor_name, probe_name
                """
            ).fetchall()
        else:
            rows = connection.execute(
                """
                SELECT DISTINCT device_id, sensor_name, probe_name
                FROM temperature_readings
                WHERE device_id = %s
                ORDER BY sensor_name, probe_name
                """,
                (normalized_device_id,),
            ).fetchall()
    return [ProbeOutput.model_validate(row) for row in rows]


@app.get("/api/devices", response_model=list[DeviceOutput])
def list_devices() -> list[DeviceOutput]:
    with psycopg.connect(**DB_CONFIG, row_factory=dict_row) as connection:
        rows = connection.execute(
            """
            SELECT device_id, sensor_name, max(received_at) AS last_received_at
            FROM temperature_readings
            GROUP BY device_id, sensor_name
            ORDER BY sensor_name
            """
        ).fetchall()
    return [
        DeviceOutput.model_validate(
            {
                **row,
                "last_received_at": timestamp_iso(row["last_received_at"]),
            }
        )
        for row in rows
    ]
