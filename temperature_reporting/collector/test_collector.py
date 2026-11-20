import tempfile
import unittest
from pathlib import Path

from collector import LocalSpool, MessageParser, parse_device_map


DEVICE_ID = "a" * 64


class DeviceMapTests(unittest.TestCase):
    def test_parses_multiple_keys_and_normalizes_public_key(self) -> None:
        mapping = parse_device_map(f"greenhouse-01={DEVICE_ID.upper()},shed={DEVICE_ID}")

        self.assertEqual(mapping, {"greenhouse-01": DEVICE_ID, "shed": DEVICE_ID})

    def test_rejects_malformed_public_key(self) -> None:
        with self.assertRaises(ValueError):
            parse_device_map("greenhouse-01=not-a-public-key")


class MessageParserTests(unittest.TestCase):
    def setUp(self) -> None:
        self.parser = MessageParser({"greenhouse-01": DEVICE_ID})

    def test_parses_temperature_after_message_header(self) -> None:
        self.assertIsNone(self.parser.feed("(DIRECT) MSG -> from greenhouse-01"))

        report = self.parser.feed("   DS18B20: 23.4 C; Battery: 3.91 V")

        self.assertIsNotNone(report)
        assert report is not None
        self.assertEqual(report["device_id"], DEVICE_ID)
        self.assertEqual(report["sensor_name"], "greenhouse-01")
        self.assertEqual(report["temperature_c"], 23.4)
        self.assertEqual(report["battery_voltage"], 3.91)
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["message"], "DS18B20: 23.4 C; Battery: 3.91 V")
        self.assertTrue(report["event_id"])

    def test_parses_unavailable_sensor_report(self) -> None:
        self.parser.feed("(FLOOD) MSG -> from greenhouse-01")

        report = self.parser.feed("DS18B20 sensor unavailable; Battery: 3.75 V")

        self.assertIsNotNone(report)
        assert report is not None
        self.assertIsNone(report["temperature_c"])
        self.assertEqual(report["battery_voltage"], 3.75)
        self.assertEqual(report["status"], "unavailable")

    def test_accepts_legacy_temperature_report_without_battery(self) -> None:
        self.parser.feed("(DIRECT) MSG -> from greenhouse-01")

        report = self.parser.feed("DS18B20: 23.4 C")

        self.assertIsNotNone(report)
        assert report is not None
        self.assertIsNone(report["battery_voltage"])

    def test_ignores_report_with_invalid_battery_voltage(self) -> None:
        self.parser.feed("(DIRECT) MSG -> from greenhouse-01")

        report = self.parser.feed("DS18B20: 23.4 C; Battery: 0.00 V")

        self.assertIsNone(report)

    def test_does_not_treat_unrelated_serial_text_as_a_report(self) -> None:
        self.assertIsNone(self.parser.feed("DS18B20: 23.4 C"))


class LocalSpoolTests(unittest.TestCase):
    def test_pending_report_survives_reopening_spool(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "spool.sqlite3"
            payload = {"device_id": DEVICE_ID, "temperature_c": 23.4}
            LocalSpool(path).add(payload)

            item = LocalSpool(path).oldest()

            self.assertIsNotNone(item)
            assert item is not None
            self.assertEqual(item[1], payload)
            LocalSpool(path).remove(item[0])
            self.assertIsNone(LocalSpool(path).oldest())


if __name__ == "__main__":
    unittest.main()
