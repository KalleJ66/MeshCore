import os
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import ValidationError

from app import ReadingInput, require_api_token


class ReadingInputTests(unittest.TestCase):
    def test_accepts_temperature_reading_and_normalizes_device_id(self) -> None:
        reading = ReadingInput.model_validate(
            {
                "event_id": str(uuid4()),
                "device_id": "A" * 64,
                "sensor_name": "greenhouse-01",
                "temperature_c": 23.4,
                "status": "ok",
                "message": "DS18B20: 23.4 C",
            }
        )

        self.assertEqual(reading.device_id, "a" * 64)
        self.assertEqual(reading.temperature_c, 23.4)

    def test_accepts_unavailable_sensor_without_temperature(self) -> None:
        reading = ReadingInput.model_validate(
            {
                "event_id": str(uuid4()),
                "device_id": "a" * 64,
                "sensor_name": "greenhouse-01",
                "temperature_c": None,
                "status": "unavailable",
                "message": "DS18B20 sensor unavailable",
            }
        )

        self.assertIsNone(reading.temperature_c)

    def test_rejects_status_and_temperature_mismatch(self) -> None:
        with self.assertRaises(ValidationError):
            ReadingInput.model_validate(
                {
                    "event_id": str(uuid4()),
                    "device_id": "a" * 64,
                    "sensor_name": "greenhouse-01",
                    "temperature_c": None,
                    "status": "ok",
                    "message": "DS18B20: 23.4 C",
                }
            )

    def test_rejects_extra_fields(self) -> None:
        with self.assertRaises(ValidationError):
            ReadingInput.model_validate(
                {
                    "event_id": str(uuid4()),
                    "device_id": "a" * 64,
                    "sensor_name": "greenhouse-01",
                    "temperature_c": 23.4,
                    "status": "ok",
                    "message": "DS18B20: 23.4 C",
                    "password": "not-allowed",
                }
            )


class ApiTokenTests(unittest.TestCase):
    def test_requires_matching_bearer_token(self) -> None:
        token = "t" * 40
        credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)
        with patch.dict(os.environ, {"API_TOKEN": token}):
            require_api_token(credentials)

    def test_rejects_missing_or_incorrect_bearer_token(self) -> None:
        with patch.dict(os.environ, {"API_TOKEN": "t" * 40}):
            with self.assertRaises(HTTPException) as missing:
                require_api_token(None)
            self.assertEqual(missing.exception.status_code, 401)

            wrong = HTTPAuthorizationCredentials(scheme="Bearer", credentials="x" * 40)
            with self.assertRaises(HTTPException) as incorrect:
                require_api_token(wrong)
            self.assertEqual(incorrect.exception.status_code, 401)


if __name__ == "__main__":
    unittest.main()
