import json
import unittest
from unittest.mock import Mock, patch

from app import (
    DashboardHandler,
    GVRETParser,
    GVRET_INIT_BYTES,
    decode_protocol_details,
    decode_battery_updates,
    decode_combiner,
    decode_can0_status,
    describe_frame,
    process_frame,
)


def gvret_frame(bus, can_id, data, extended=False, timestamp=1234):
    raw_id = can_id | (0x80000000 if extended else 0)
    length_and_bus = len(data) | (bus << 4)
    return (
        b"\xF1\x00"
        + timestamp.to_bytes(4, "little")
        + raw_id.to_bytes(4, "little")
        + bytes([length_and_bus])
        + bytes(data)
    )


class DashboardDisconnectTests(unittest.TestCase):
    def test_disconnect_before_request_line(self):
        handler = DashboardHandler.__new__(DashboardHandler)
        handler.rfile = Mock()
        for error in (ConnectionAbortedError(10053, "aborted"), ConnectionResetError(), BrokenPipeError()):
            with self.subTest(error=error):
                handler.close_connection = False
                handler.rfile.readline.side_effect = error
                handler.handle_one_request()
                self.assertTrue(handler.close_connection)
        handler.rfile.readline.side_effect = OSError("unexpected")
        with self.assertRaisesRegex(OSError, "unexpected"):
            handler.handle_one_request()

    def test_event_stream_disconnect_removes_subscriber(self):
        handler = DashboardHandler.__new__(DashboardHandler)
        handler.rfile = Mock()
        handler.rfile.readline.side_effect = [b"GET /api/events HTTP/1.1\r\n", b"\r\n"]
        handler.wfile = Mock()
        handler.wfile.write.side_effect = [None, ConnectionAbortedError()]
        with patch("app.clients", set()) as clients, patch.object(handler, "log_message"):
            handler.handle_one_request()
            self.assertEqual(handler.wfile.write.call_count, 2)
            self.assertFalse(clients)
            self.assertTrue(handler.close_connection)


class GVRETParserTests(unittest.TestCase):
    def test_initialization_requests_binary_mode_and_gvret_setup(self):
        self.assertEqual(
            GVRET_INIT_BYTES,
            bytes.fromhex("e7 e7 f1 0c f1 06 f1 07 f1 01 f1 09"),
        )

    def test_parses_frames_across_chunks_and_keeps_bus_and_extended_flag(self):
        parser = GVRETParser()
        packet = gvret_frame(1, 0x18FF50E5, [1, 2, 3], extended=True)
        self.assertEqual(parser.feed(packet[:7]), [])
        frames = parser.feed(packet[7:])
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0]["bus"], 1)
        self.assertEqual(frames[0]["id"], 0x18FF50E5)
        self.assertTrue(frames[0]["extended"])
        self.assertEqual(frames[0]["data"], b"\x01\x02\x03")

    def test_skips_time_sync_and_recovers_from_leading_noise(self):
        parser = GVRETParser()
        packet = b"\x00\xFF\xF1\x01\x01\x02\x03\x04" + gvret_frame(0, 0x123, [0xAA])
        frames = parser.feed(packet)
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0]["id"], 0x123)
        self.assertEqual(frames[0]["data"], b"\xAA")


class SignalDecoderTests(unittest.TestCase):
    def test_cell_mode_from_combined_minimum(self):
        from app import cell_mode
        cells = dict(bus=1, extended=True, id=0x18FF9701,
                     data=bytes.fromhex("01 80 00 ff 00 00 00 fe"))
        mode = False
        for minimum, expected in [(3199, False), (3201, True), (3200, False),
                                  (3300, True), (65535, False)]:
            summary = dict(bus=0, extended=True, id=0x4230,
                           data=b"\x10\x0e" + minimum.to_bytes(2, "little") + bytes(4))
            mode = cell_mode(summary, mode)
            self.assertEqual(mode, expected)
            self.assertEqual(cell_mode(cells, mode), mode)
            self.assertEqual(cell_mode(dict(summary, bus=1), False), False)
            _, updates = decode_protocol_details(cells, mode)
            self.assertAlmostEqual(updates[0]["value"], 3.52 if mode else 2.88)
            self.assertAlmostEqual(updates[1]["value"], 3.8375 if mode else 3.1975)
            self.assertAlmostEqual(updates[2]["value"], 3.2)

    def test_combiner_output_and_counter(self):
        for bus, can_id in enumerate((0x18FF9AD2, 0x18FF9AF9)):
            frame = dict(bus=bus, id=can_id, extended=True,
                         data=bytes.fromhex("00 33 7d 04 17 50 00 ff"))
            self.assertEqual(decode_combiner(frame),
                             dict(current_a=-5.1, voltage_v=589.2, power_w=-3004.92))
            self.assertIsNone(decode_combiner(dict(frame, bus=1-bus)))
            self.assertIsNone(decode_combiner(dict(frame, data=bytes(8))))
            frame["data"] = bytes.fromhex("00 00 7d 08 17 50 00 ff")
            self.assertEqual(decode_combiner(frame)["power_w"], 0)
            frame["data"] = bytes.fromhex("0c 03 51 a6 0f c5 69 f3")
            self.assertEqual(decode_combiner(frame), dict(charge_count=42577, discharge_count=27077))

    def test_charging_capture(self):
        for bus, can_id in enumerate((0x18FF9AD2, 0x18FF9AF9)):
            frame = dict(bus=bus, id=can_id, extended=True,
                         data=bytes.fromhex("00 d5 7c 09 17 50 00 ff"))
            self.assertEqual(decode_combiner(frame),
                             dict(current_a=4.3, voltage_v=589.7, power_w=2535.71))
            for byte in (0x54, 0x58):
                frame["data"] = bytes([12, 3, byte, 0xa6, 15, 0xd0, 0x69, 0xf3])
                self.assertEqual(decode_combiner(frame),
                                 dict(charge_count=0xa600 + byte, discharge_count=27088))
            frame["data"] = frame["data"][:-1] + bytes(1)
            self.assertIsNone(decode_combiner(frame))

    def test_dyness_energy_sequence(self):
        for bus, can_id in enumerate((0x18FF9AD2, 0x18FF9AF9)):
            frame = dict(bus=bus, extended=True, id=can_id,
                         data=bytes.fromhex("03 00 00 16 08 f9 18 fc"))
            details, _ = decode_protocol_details(frame)
            self.assertIn("Remaining energy 20700 Wh", details)
            self.assertIn("Total energy 63930 Wh", details)

    def test_dashboard_energy_frames(self):
        data = bytes.fromhex("03 00 00 00 00 00 19 fc")
        for bus, can_id in enumerate((0x18FF9AD2, 0x18FF9AF9)):
            for payload, extended, source, valid in (
                (data, True, bus, True), (data[:-1], True, bus, False),
                (bytes(8), True, bus, False), (data, False, bus, False),
                (data, True, 1-bus, False), (data[:-1] + bytes(1), True, bus, False),
            ):
                frame = dict(bus=source, id=can_id, data=payload, extended=extended)
                with patch("app.publish") as publish:
                    process_frame(frame)
                report = publish.call_args_list[0].args[1]["energy"]
                self.assertEqual(report, {"remaining_wh": 0, "total_wh": 64000} if valid else None)

    def dashboard_values(self, frame):
        with patch("app.publish"):
            process_frame(frame)
        return frame["decoded"]

    def test_dashboard_balancing_and_incomplete_frames(self):
        frame = dict(bus=0, extended=True, id=0x4250, data=bytes([0x13]) + bytes(7))
        self.assertEqual(self.dashboard_values(frame), {"bal_charge": 1})
        self.assertTrue(frame["can0_status"]["balancing_charge"])
        for can_id in (0x4210, 0x4230, 0x4250, 0x4260):
            self.assertEqual(self.dashboard_values(dict(frame, id=can_id, data=bytes(7))), {})

    def test_dyness_live_protocol_mappings(self):
        pack = self.dashboard_values(
            {"id": 0x4210, "bus": 0, "extended": True, "data": bytes.fromhex("95 16 30 75 00 05 1d 64")},
        )
        self.assertEqual(pack["pack_voltage"], 578.1)
        self.assertEqual(pack["pack_current"], 0.0)
        self.assertEqual(pack["pack_temperature"], 28.0)
        self.assertEqual(pack["soc"], 29)
        self.assertEqual(pack["soh"], 100)

        extrema = self.dashboard_values(
            {"id": 0x4230, "bus": 0, "extended": True, "data": bytes.fromhex("a3 0c 78 0c 02 00 02 00")},
        )
        self.assertEqual(extrema["cell_max_voltage"], 3.235)
        self.assertEqual(extrema["cell_min_voltage"], 3.192)
        self.assertEqual(extrema["battery_max_address"], 2)
        self.assertEqual(extrema["battery_min_address"], 2)
        details, _ = decode_protocol_details(
            {"id": 0x4230, "extended": True, "data": bytes.fromhex("a3 0c 78 0c 02 00 02 00")}
        )
        self.assertIn("Max cell voltage 3.235 V (battery 2)", details)
        self.assertIn("Min cell voltage 3.192 V (battery 2)", details)

        battery_summary = {
            "id": 0x18FFF202,
            "bus": 1,
            "extended": True,
            "data": bytes.fromhex("97 16 a3 0c 78 0c 28 02"),
        }
        details, _ = decode_protocol_details(battery_summary)
        self.assertIn("Battery 2 pack voltage 578.3 V", details)
        self.assertIn("Battery 2 max cell voltage 3.235 V", details)
        self.assertIn("Battery 2 min cell voltage 3.192 V", details)

        module_extrema = self.dashboard_values(
            {"id": 0x4260, "bus": 0, "extended": True, "data": bytes.fromhex("a5 0c 78 0c 01 00 06 00")},
        )
        self.assertEqual(module_extrema["module_max_voltage"], 3.237)
        self.assertEqual(module_extrema["module_min_voltage"], 3.192)
        self.assertEqual(module_extrema["module_max_number"], 1)
        self.assertEqual(module_extrema["module_min_number"], 6)

        status = self.dashboard_values(
            {"id": 0x4250, "bus": 0, "extended": True, "data": bytes.fromhex("03 9f 00 00 00 00 00 00")},
        )
        self.assertEqual(status["bal_charge"], 0)
        self.assertEqual(
            self.dashboard_values(
                {"id": 0x4210, "bus": 1, "extended": True, "data": bytes.fromhex("95 16 30 75 00 05 1d 64")},
            ),
            {},
        )
        self.assertEqual(
            self.dashboard_values(
                {"id": 0x4210, "bus": 0, "extended": False, "data": bytes.fromhex("95 16 30 75 00 05 1d 64")},
            ),
            {},
        )

    def test_decodes_additional_documented_summary_frames(self):
        frame = {"id": 0x4220, "extended": True, "data": bytes.fromhex("50 19 fc 12 ca 77 1c 74")}
        details, _ = decode_protocol_details(frame)
        self.assertIn("Charge cutoff 648.0 V", details)
        self.assertIn("Discharge cutoff 486.0 V", details)
        self.assertIn("Max charge current 66.6 A", details)
        self.assertIn("Max discharge current 27.6 A", details)

        frame = {"id": 0x4250, "extended": True, "data": bytes.fromhex("03 9f 00 00 00 00 00 00")}
        details, _ = decode_protocol_details(frame)
        self.assertIn("State Idle", details)
        self.assertIn("Balancing charge off", details)
        self.assertIn("Faults none", details)

        frame = {"id": 0x00004300, "extended": True, "data": bytes.fromhex("03 00 00 00 00 00 00 00")}
        details, _ = decode_protocol_details(frame)
        self.assertIn("likely parallel battery count for this combiner", details[0])
        self.assertIn("protocol v1.20 system-type interpretation: Tower T7", details[0])
        self.assertEqual(decode_can0_status({
            "id": 0x4300,
            "bus": 0,
            "extended": True,
            "data": bytes.fromhex("03 00 00 00 00 00 00 00"),
        }), {
            "parallel_battery_count_candidate": 3,
            "protocol_system_type": "Tower T7",
        })

    def test_decodes_protocol_version_and_battery_parameters(self):
        frame = {
            "id": 0x7310,
            "extended": True,
            "data": bytes.fromhex("01 00 02 01 01 02 01 02"),
        }
        details, _ = decode_protocol_details(frame)
        self.assertIn("Hardware version A V2.1", details)
        self.assertIn("Software version V1.2", details)
        self.assertIn("Software development version V1.2", details)

        frame = {
            "id": 0x7320,
            "extended": True,
            "data": bytes.fromhex("b4 00 06 1e 40 02 6f 00"),
        }
        details, _ = decode_protocol_details(frame)
        self.assertIn("Cells per battery 180", details)
        config = decode_can0_status(dict(frame, bus=0))
        self.assertEqual(config["cells_per_battery"], 180)
        self.assertEqual(config["cells_per_battery"], config["series_modules"] * config["cells_per_module"])
        self.assertIn("Series modules 6", details)
        self.assertIn("Cells per module 30", details)
        self.assertIn("Voltage level 576 V", details)
        self.assertIn("AH number 111 Ah", details)

    def test_extracts_structured_can0_status_and_filters_other_bus(self):
        status = decode_can0_status({
            "id": 0x4250,
            "bus": 0,
            "extended": True,
            "data": bytes.fromhex("1a 9f 40 00 02 00 00 00"),
        })
        self.assertEqual(status["state"], "Discharging")
        self.assertTrue(status["forced_charge"])
        self.assertTrue(status["balancing_charge"])
        self.assertEqual(status["cycle_count"], 0x9F)
        self.assertEqual(status["faults"], "Battery cell error")
        self.assertEqual(status["alarms"], "Single-cell high voltage")
        self.assertEqual(status["protections"], "none")
        self.assertIsNone(decode_can0_status({
            "id": 0x4250,
            "bus": 1,
            "extended": True,
            "data": bytes.fromhex("1a 9f 40 00 02 00 00 00"),
        }))

    def test_decodes_can0_cell_temperature_extrema_battery_numbers(self):
        frame = {
            "id": 0x4240,
            "bus": 0,
            "extended": True,
            "data": bytes.fromhex("ec 04 50 04 03 00 01 00"),
        }
        status = decode_can0_status(frame)
        self.assertAlmostEqual(status["max_cell_temperature"], 26.0)
        self.assertAlmostEqual(status["min_cell_temperature"], 10.4)
        self.assertEqual(status["max_cell_temperature_battery"], 3)
        self.assertEqual(status["min_cell_temperature_battery"], 1)
        details, _ = decode_protocol_details(frame)
        self.assertIn("Max cell temperature 26.0 °C (battery 3)", details)
        self.assertIn("Min cell temperature 10.4 °C (battery 1)", details)

    def test_decodes_can0_per_battery_summary_stream(self):
        frame = {
            "id": 0x18FF9A02,
            "bus": 0,
            "extended": True,
            "data": bytes.fromhex("40 3f 00 97 16 00 7d 27"),
        }
        details, _ = decode_protocol_details(frame)
        self.assertIn("Battery 2 pack voltage 578.3 V", details)
        self.assertIn("Battery 2 current 0.0 A", details)

        frame["data"] = bytes.fromhex("41 00 00 a3 0c 78 0c 06")
        details, _ = decode_protocol_details(frame)
        self.assertIn("Battery 2 max cell voltage 3.235 V", details)
        self.assertIn("Battery 2 min cell voltage 3.192 V", details)
        self.assertIn("Battery 2 module count 6", details)

        frame["bus"] = 1
        details, _ = decode_protocol_details(frame)
        self.assertIn("Battery 2 max cell voltage 3.235 V", details)
        frame["data"] = bytes.fromhex("40 3f 00 17 17 00 7d 17")
        self.assertIn("Battery 2 pack voltage 591.1 V", decode_protocol_details(frame)[0])

    def test_can1_extrema_locations_and_address(self):
        frame = dict(bus=1, extended=True, id=0x18FFF403, data=bytes.fromhex("0106040100000003"))
        self.assertEqual(decode_battery_updates(frame), {
            "battery": 3, "voltage_modules": "4/1", "likely_temperature_modules": "1/6",
        })
        self.assertIn("Max/min voltage modules 4/1", decode_protocol_details(frame)[0])
        frame["data"] = bytes.fromhex("00ff070100000003")
        self.assertIsNone(decode_battery_updates(frame)["voltage_modules"])
        frame["id"] = 0x18FFF502
        self.assertIn("Battery address 3 (ID mismatch)", decode_protocol_details(frame)[0])
        frame["bus"] = 0
        self.assertEqual(decode_protocol_details(frame)[0], [])

    def test_decodes_checksummed_cell_temperature_and_telemetry_frames(self):
        cell_data = bytes.fromhex("01 08 0d 08 0d 07 0d fe")
        frame = {"id": 0x18FF9702, "extended": True, "data": cell_data}
        details, cells = decode_protocol_details(frame)
        self.assertIn("Tower 2, module 1, sequence 1", details[0])
        self.assertEqual([cell["cell"] for cell in cells], [1, 2, 3])
        self.assertEqual([cell["battery"] for cell in cells], [2, 2, 2])
        self.assertEqual([cell["module"] for cell in cells], [1, 1, 1])
        for cell, expected in zip(cells, [3.22, 3.22, 3.2175]):
            self.assertAlmostEqual(cell["value"], expected)

        last_module = {
            "id": 0x18FF9701,
            "extended": True,
            "data": bytes.fromhex("b2 08 35 09 35 0a 35 4d"),
        }
        details, cells = decode_protocol_details(last_module)
        self.assertIn("module 6, sequence 178", details[0])
        self.assertEqual([cell["cell"] for cell in cells], [178, 179, 180])
        for cell, expected in zip(cells, [3.22, 3.2225, 3.225]):
            self.assertAlmostEqual(cell["value"], expected)

        temperature = {"id": 0x18FF9803, "extended": True, "data": bytes.fromhex("00 43 42 ff 40 3f 3e ff")}
        details, _ = decode_protocol_details(temperature)
        self.assertIn("probe 1 27 °C", details[0])
        self.assertNotIn("probe 3", details[0])
        self.assertEqual(
            decode_battery_updates({
                "id": 0x18FF9803,
                "bus": 1,
                "extended": True,
                "data": bytes.fromhex("01 43 43 41 41 40 40 fe"),
            }),
            {
                "battery": 3,
                "temperatures": [
                    {"probe": 1, "value": 27},
                    {"probe": 2, "value": 27},
                    {"probe": 3, "value": 25},
                    {"probe": 4, "value": 25},
                    {"probe": 5, "value": 24},
                    {"probe": 6, "value": 24},
                ],
            },
        )
        self.assertEqual(
            decode_battery_updates({
                "id": 0x18FF9803,
                "bus": 1,
                "extended": True,
                "data": bytes.fromhex("07 3f 3f 3e 3e 3d 3d f8"),
            })["temperatures"][0],
            {"probe": 7, "value": 23},
        )

        current_frame = {
            "id": 0x18FFF302,
            "bus": 1,
            "extended": True,
            "data": bytes.fromhex("43 3d 00 7d 13 01 07 02"),
        }
        details, _ = decode_protocol_details(current_frame)
        self.assertIn("Battery 2 current 0.0 A", details)
        self.assertEqual(
            decode_battery_updates(current_frame),
            {"battery": 2, "current": 0.0, "max_temperature": 27, "min_temperature": 21},
        )
        current_frame["data"] = bytes.fromhex("00 00 f6 7c 00 00 00 00")
        self.assertAlmostEqual(decode_battery_updates(current_frame)["current"], 1.0)
        current_frame["data"] = bytes.fromhex("00 00 0a 7d 00 00 00 00")
        self.assertAlmostEqual(decode_battery_updates(current_frame)["current"], -1.0)

        telemetry = {"id": 0x18FF9AD2, "extended": True, "data": bytes.fromhex("07 0e 01 32 00 ae 01 f8")}
        details, _ = decode_protocol_details(telemetry)
        self.assertIn("Sequence 7", details[0])
        self.assertIn("checksum OK", details[0])

        invalid = {"id": 0x18FF9702, "extended": True, "data": bytes.fromhex("01 08 0d 08 0d 07 0d 00")}
        details, cells = decode_protocol_details(invalid)
        self.assertIn("checksum mismatch", details[0])
        self.assertEqual(cells, [])

    def test_every_observed_id_has_a_clear_known_or_raw_description(self):
        known = {"id": 0x00007310, "extended": True}
        unknown = {"id": 0x123, "extended": True}
        self.assertIn("Hardware/software version report", describe_frame(known))
        self.assertIn("raw payload only", describe_frame(unknown))

    def test_published_frame_is_json_serializable(self):
        frame = {
            "id": 0x123,
            "bus": 1,
            "data": b"\x01\x02",
            "extended": False,
            "timestamp": 0,
        }
        with patch("app.publish") as publish:
            process_frame(frame)
        event, payload = publish.call_args_list[0].args
        self.assertEqual(event, "frame")
        self.assertEqual(payload["data"], [1, 2])
        self.assertEqual(payload["data_hex"], "01 02")
        json.dumps(payload)


if __name__ == "__main__":
    unittest.main()
