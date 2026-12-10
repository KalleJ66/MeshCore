import os
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import ValidationError

from app import ReadingInput, list_probes, require_api_token


class ReadingInputTests(unittest.TestCase):
    def test_accepts_temperature_reading_and_normalizes_device_id(self) -> None:
        reading = ReadingInput.model_validate(
            {
                "event_id": str(uuid4()),
                "device_id": "A" * 64,
                "sensor_name": "greenhouse-01",
                "temperature_c": 23.4,
                "battery_voltage": 3.91,
                "status": "ok",
                "message": "DS18B20: 23.4 C; Battery: 3.91 V",
            }
        )

        self.assertEqual(reading.device_id, "a" * 64)
        self.assertEqual(reading.temperature_c, 23.4)
        self.assertEqual(reading.battery_voltage, 3.91)
        self.assertEqual(reading.probe_name, "DS18B20")

    def test_accepts_a_named_probe(self) -> None:
        reading = ReadingInput.model_validate(
            {
                "event_id": str(uuid4()),
                "device_id": "a" * 64,
                "sensor_name": "greenhouse-01",
                "probe_name": "soil_1",
                "temperature_c": 18.2,
                "battery_voltage": 3.91,
                "status": "ok",
                "message": "DS18B20: soil_1=18.2 C; Battery: 3.91 V",
            }
        )

        self.assertEqual(reading.probe_name, "soil_1")

    def test_rejects_invalid_probe_name(self) -> None:
        with self.assertRaises(ValidationError):
            ReadingInput.model_validate(
                {
                    "event_id": str(uuid4()),
                    "device_id": "a" * 64,
                    "sensor_name": "greenhouse-01",
                    "probe_name": "soil probe",
                    "temperature_c": 18.2,
                    "status": "ok",
                    "message": "DS18B20: soil=18.2 C",
                }
            )

    def test_accepts_unavailable_sensor_without_temperature(self) -> None:
        reading = ReadingInput.model_validate(
            {
                "event_id": str(uuid4()),
                "device_id": "a" * 64,
                "sensor_name": "greenhouse-01",
                "temperature_c": None,
                "battery_voltage": 3.75,
                "status": "unavailable",
                "message": "DS18B20 sensor unavailable; Battery: 3.75 V",
            }
        )

        self.assertIsNone(reading.temperature_c)
        self.assertEqual(reading.battery_voltage, 3.75)

    def test_accepts_legacy_report_without_battery_voltage(self) -> None:
        reading = ReadingInput.model_validate(
            {
                "event_id": str(uuid4()),
                "device_id": "a" * 64,
                "sensor_name": "greenhouse-01",
                "temperature_c": 23.4,
                "status": "ok",
                "message": "DS18B20: 23.4 C",
            }
        )

        self.assertIsNone(reading.battery_voltage)

    def test_rejects_status_and_temperature_mismatch(self) -> None:
        with self.assertRaises(ValidationError):
            ReadingInput.model_validate(
                {
                    "event_id": str(uuid4()),
                    "device_id": "a" * 64,
                    "sensor_name": "greenhouse-01",
                    "temperature_c": None,
                    "battery_voltage": None,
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
                    "battery_voltage": None,
                    "status": "ok",
                    "message": "DS18B20: 23.4 C",
                    "password": "not-allowed",
                }
            )

    def test_rejects_out_of_range_battery_voltage(self) -> None:
        with self.assertRaises(ValidationError):
            ReadingInput.model_validate(
                {
                    "event_id": str(uuid4()),
                    "device_id": "a" * 64,
                    "sensor_name": "greenhouse-01",
                    "temperature_c": 23.4,
                    "battery_voltage": 12,
                    "status": "ok",
                    "message": "DS18B20: 23.4 C; Battery: 12.00 V",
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


class ProbeListTests(unittest.TestCase):
    def test_lists_probes_without_optional_filter_parameter(self) -> None:
        with patch("app.psycopg.connect") as connect:
            connection = connect.return_value.__enter__.return_value
            connection.execute.return_value.fetchall.return_value = []

            self.assertEqual(list_probes(), [])

        query = connection.execute.call_args.args[0]
        self.assertIn("SELECT DISTINCT device_id, sensor_name, probe_name", query)
        self.assertNotIn("%s", query)

    def test_filters_probes_by_normalized_device_id(self) -> None:
        with patch("app.psycopg.connect") as connect:
            connection = connect.return_value.__enter__.return_value
            connection.execute.return_value.fetchall.return_value = []

            self.assertEqual(list_probes("A" * 64), [])

        query, parameters = connection.execute.call_args.args
        self.assertIn("WHERE device_id = %s", query)
        self.assertEqual(parameters, ("a" * 64,))


if __name__ == "__main__":
    unittest.main()
