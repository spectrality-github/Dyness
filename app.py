import json
import os
import queue
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse


ROOT = Path(__file__).resolve().parent
GVRET_HOST = os.environ.get("GVRET_HOST", "192.168.3.54")
GVRET_PORT = int(os.environ.get("GVRET_PORT", "23"))
HTTP_HOST = os.environ.get("HTTP_HOST", "127.0.0.1")
HTTP_PORT = int(os.environ.get("HTTP_PORT", "8080"))
GVRET_INIT_BYTES = bytes.fromhex("e7 e7 f1 0c f1 06 f1 07 f1 01 f1 09")

clients = set()
clients_lock = threading.Lock()
state = {
    "connected": False,
    "host": GVRET_HOST,
    "port": GVRET_PORT,
    "frames": 0,
    "last_frame": None,
    "error": None,
}
state_lock = threading.Lock()
MESSAGE_DESCRIPTIONS = {
    0x00004200: "Dyness HV host query",
    0x00004210: "Pack voltage, current, temperature, SOC and SOH",
    0x00004220: "Charge/discharge voltage and current limits",
    0x00004230: "Cell voltage extrema and battery numbers",
    0x00004240: "Cell temperature extrema",
    0x00004250: "Battery state, balancing flag, faults, alarms and protections",
    0x00004260: "Module voltage extrema and module numbers",
    0x00004270: "Module temperature extrema",
    0x00004280: "Charge/discharge forbidden flags",
    0x00004290: "Extended fault flags",
    0x000042E0: "Battery serial number",
    0x000042F0: "Battery manufacturer",
    0x00004300: "System type / parallel battery count (combiner interpretation unconfirmed)",
    0x00007310: "Hardware/software version report",
    0x00007320: "Battery module and system parameter report",
    0x18FF9701: "Tower address 1 cell-voltage stream",
    0x18FF9702: "Tower address 2 cell-voltage stream",
    0x18FF9703: "Tower address 3 cell-voltage stream",
    0x18FF9801: "Battery 1 module-temperature stream",
    0x18FF9802: "Battery 2 module-temperature stream",
    0x18FF9803: "Battery 3 module-temperature stream",
    0x18FF9A00: "Dyness BMS master summary; field mapping unavailable",
    0x18FF9A01: "Battery 1 summary stream; sequences 0x40 and 0x41",
    0x18FF9A02: "Battery 2 summary stream; sequences 0x40 and 0x41",
    0x18FF9A03: "Battery 3 summary stream; sequences 0x40 and 0x41",
    0x18FF9AD2: "CAN0 combiner telemetry (voltage, current and energy)",
    0x18FF9AF9: "CAN1 combiner telemetry (voltage, current and energy)",
    0x18FF9BD0: "Observed Dyness BMS control/keepalive frame; not decoded",
    0x18FFA000: "Observed Dyness internal frame; field mapping unknown",
    0x18FFA001: "Observed Dyness internal frame; field mapping unknown",
    0x18FFF201: "Battery 1 voltage and cell-voltage extrema",
    0x18FFF202: "Battery 2 voltage and cell-voltage extrema",
    0x18FFF203: "Battery 3 voltage and cell-voltage extrema",
    0x18FFF301: "Battery 1 current and temperature extrema",
    0x18FFF302: "Battery 2 current and temperature extrema",
    0x18FFF303: "Battery 3 current and temperature extrema",
    0x18FFF401: "Battery 1 extrema module locations",
    0x18FFF402: "Battery 2 extrema module locations",
    0x18FFF403: "Battery 3 extrema module locations",
    0x18FFF500: "Observed CAN1 internal frame; field mapping unknown",
    0x18FFF501: "Battery 1 address and unknown internal fields",
    0x18FFF502: "Battery 2 address and unknown internal fields",
    0x18FFF503: "Battery 3 address and unknown internal fields",
    0x18FFF601: "Observed CAN1 internal frame; field mapping unknown",
    0x18FFF602: "Observed CAN1 internal frame; field mapping unknown",
    0x18FFF603: "Observed CAN1 internal frame; field mapping unknown",
    0x00FF9DF9: "Observed CAN1 frame; protocol mapping unknown",
}
BATTERY_TYPES = {
    1: "Hpowercube 10.0 / GTI-10",
    2: "Hpowercube 16.0 / GTI-16",
    3: "Tower T7",
    4: "Tower T10",
    5: "Tower T14",
    6: "Tower T17",
    7: "Tower T21",
}
STATE_NAMES = {0: "Sleep", 1: "Charging", 2: "Discharging", 3: "Idle"}
FAULT_NAMES = {
    0: "Voltage sensor error", 1: "Temperature sensor error",
    2: "Internal communication error", 3: "Input over-voltage",
    4: "Input reverse polarity", 5: "Relay check error",
    6: "Battery cell error", 7: "Other fault",
}
ALARM_NAMES = {
    0: "Single-cell low voltage", 1: "Single-cell high voltage",
    2: "System discharge low voltage", 3: "System charge high voltage",
    4: "Charge cell low temperature", 5: "Charge cell high temperature",
    6: "Discharge cell low temperature", 7: "Discharge cell high temperature",
    8: "Charge over-current", 9: "Discharge over-current",
    10: "Module low voltage", 11: "Module high voltage",
}
PROTECTION_NAMES = {
    0: "Single-cell under-voltage", 1: "Single-cell over-voltage",
    2: "System discharge under-voltage", 3: "System charge over-voltage",
    4: "Charge under-temperature", 5: "Charge over-temperature",
    6: "Discharge under-temperature", 7: "Discharge over-temperature",
    8: "Charge over-current", 9: "Discharge over-current",
    10: "Module under-voltage", 11: "Module over-voltage",
    12: "Module second-level under-voltage",
}
EXTENDED_FAULT_NAMES = {
    0: "Shutdown circuit error", 1: "BMIC error",
    2: "Internal bus error", 3: "Self-test error",
}


def publish(event, payload):
    message = json.dumps({"event": event, "data": payload}, separators=(",", ":"))
    with clients_lock:
        subscribers = tuple(clients)
    for subscriber in subscribers:
        try:
            subscriber.put_nowait(message)
        except queue.Full:
            try:
                subscriber.get_nowait()
                subscriber.put_nowait(message)
            except (queue.Empty, queue.Full):
                pass


def dashboard_signals(can_id, status):
    """Keep the live event field names while reusing decoded CAN0 values."""
    if not status:
        return {}
    if can_id == 0x4210:
        return status.copy()
    if can_id == 0x4230:
        return {
            "cell_max_voltage": status["max_cell_voltage"],
            "cell_min_voltage": status["min_cell_voltage"],
            "battery_max_address": status["max_cell_battery"],
            "battery_min_address": status["min_cell_battery"],
        }
    if can_id == 0x4260:
        return {
            "module_max_voltage": status["max_module_voltage"],
            "module_min_voltage": status["min_module_voltage"],
            "module_max_number": status["max_module_voltage_number"],
            "module_min_number": status["min_module_voltage_number"],
        }
    if can_id == 0x4250:
        return {"bal_charge": int(status["balancing_charge"])}
    return {}


def _le16(data, offset):
    return data[offset] | (data[offset + 1] << 8)


def _active_flags(value, names):
    active = [name for bit, name in names.items() if value & (1 << bit)]
    return ", ".join(active) if active else "none"


def cell_mode(frame, previous=False):
    if (frame.get("bus") == 0 and frame["extended"] and frame["id"] == 0x4230
            and len(frame["data"]) == 8):
        return 3200 < _le16(frame["data"], 2) < 0xFFFF
    return previous


COMBINER_BUSES = {0x18FF9AD2: 0, 0x18FF9AF9: 1}


def decode_combiner(frame):
    data = frame["data"]
    if (not frame["extended"] or frame["id"] not in COMBINER_BUSES
            or frame.get("bus") != COMBINER_BUSES[frame["id"]]
            or len(data) != 8 or data[7] != 255 - data[0]):
        return None
    if data[0] == 0:
        dv = _le16(data, 3)
        da = 32000 - _le16(data, 1)
        return {"voltage_v": dv / 10, "current_a": da / 10, "power_w": dv * da / 100}
    if data[0] == 3:
        return {"remaining_wh": _le16(data, 3) * 10, "total_wh": _le16(data, 5) * 10}
    if data[0] == 0x0C:
        # W2 and W5 are candidate counters. Their full widths are unverified.
        return {"charge_count": _le16(data, 2), "discharge_count": _le16(data, 5)}
    return None


def decode_protocol_details(frame, unsigned_cells=False):
    """Decode fields documented for observed Dyness HV frames; preserve unknowns."""
    data = frame["data"]
    can_id = frame["id"]
    details = []
    cell_updates = []

    if not frame["extended"]:
        return details, cell_updates

    if can_id == 0x00004220 and len(data) >= 8:
        charge_limit = _le16(data, 0) * 0.1
        discharge_cutoff = _le16(data, 2) * 0.1
        charge_current = _le16(data, 4) * 0.1 - 3000
        discharge_current = abs(_le16(data, 6) * 0.1 - 3000)
        details.extend([
            f"Charge cutoff {charge_limit:.1f} V",
            f"Discharge cutoff {discharge_cutoff:.1f} V",
            f"Max charge current {charge_current:.1f} A",
            f"Max discharge current {discharge_current:.1f} A",
        ])
    elif frame.get("bus") == 1 and 0x18FFF201 <= can_id <= 0x18FFF203 and len(data) >= 8:
        battery = can_id & 0xFF
        details.extend([
            f"Battery {battery} pack voltage {_le16(data, 0) * 0.1:.1f} V",
            f"Battery {battery} max cell voltage {_le16(data, 2) * 0.001:.3f} V",
            f"Battery {battery} min cell voltage {_le16(data, 4) * 0.001:.3f} V",
        ])
    elif frame.get("bus") == 1 and 0x18FFF301 <= can_id <= 0x18FFF303 and len(data) >= 4:
        battery = can_id & 0xFF
        current = 3200 - _le16(data, 2) * 0.1
        details.append(f"Battery {battery} current {current:.1f} A")
        if len(data) == 8 and 0xFF not in data[:2]:
            details.append(f"Battery {battery} max/min temperature {data[0]-40}/{data[1]-40} °C")
    elif frame.get("bus") == 1 and 0x18FFF401 <= can_id <= 0x18FFF403 and len(data) == 8:
        modules = _extrema_modules(data)
        if modules["voltage_modules"]:
            details.append(f"Max/min voltage modules {modules['voltage_modules']}")
        if modules["likely_temperature_modules"]:
            details.append(f"Likely max/min temperature modules {modules['likely_temperature_modules']}")
    elif frame.get("bus") in (0, 1) and 0x18FF9A01 <= can_id <= 0x18FF9A03 and len(data) == 8:
        battery = can_id & 0xFF
        sequence = data[0]
        if sequence == 0x40:
            voltage = _le16(data, 3) * 0.1
            current = 3200 - _le16(data, 5) * 0.1
            details.extend([
                f"Battery {battery} pack voltage {voltage:.1f} V",
                f"Battery {battery} current {current:.1f} A",
            ])
        elif sequence == 0x41:
            details.extend([
                f"Battery {battery} max cell voltage {_le16(data, 3) * 0.001:.3f} V",
                f"Battery {battery} min cell voltage {_le16(data, 5) * 0.001:.3f} V",
                f"Battery {battery} module count {data[7]}",
            ])
    elif can_id == 0x00004230 and len(data) >= 8:
        details.extend([
            f"Max cell voltage {_le16(data, 0) * 0.001:.3f} V (battery {_le16(data, 4)})",
            f"Min cell voltage {_le16(data, 2) * 0.001:.3f} V (battery {_le16(data, 6)})",
        ])
    elif can_id == 0x00004240 and len(data) >= 8:
        details.extend([
            f"Max cell temperature {_le16(data, 0) * 0.1 - 100:.1f} °C (battery {_le16(data, 4)})",
            f"Min cell temperature {_le16(data, 2) * 0.1 - 100:.1f} °C (battery {_le16(data, 6)})",
        ])
    elif can_id == 0x00004250 and len(data) >= 8:
        status = data[0]
        faults = _le16(data, 2)
        alarms = _le16(data, 4)
        protections = _le16(data, 6)
        details.extend([
            f"State {STATE_NAMES.get(status & 0x07, f'unknown ({status & 0x07})')}",
            f"Forced charge {'on' if status & 0x08 else 'off'}",
            f"Balancing charge {'on' if status & 0x10 else 'off'}",
            f"Cycle count {data[1]}",
            f"Faults {_active_flags(faults, FAULT_NAMES)}",
            f"Alarms {_active_flags(alarms, ALARM_NAMES)}",
            f"Protections {_active_flags(protections, PROTECTION_NAMES)}",
        ])
    elif can_id == 0x00004260 and len(data) >= 8:
        details.extend([
            f"Max module voltage {_le16(data, 0) * 0.001:.3f} V (module {_le16(data, 4)})",
            f"Min module voltage {_le16(data, 2) * 0.001:.3f} V (module {_le16(data, 6)})",
        ])
    elif can_id == 0x00004270 and len(data) >= 8:
        details.extend([
            f"Max module temperature {_le16(data, 0) * 0.1 - 100:.1f} °C (module {_le16(data, 4)})",
            f"Min module temperature {_le16(data, 2) * 0.1 - 100:.1f} °C (module {_le16(data, 6)})",
        ])
    elif can_id == 0x00004280 and len(data) >= 2:
        details.extend([
            f"Charge forbidden {data[0] == 0xAA}",
            f"Discharge forbidden {data[1] == 0xAA}",
        ])
    elif can_id == 0x00004290 and data:
        details.append(f"Extended faults {_active_flags(data[0], EXTENDED_FAULT_NAMES)}")
    elif can_id in (0x000042E0, 0x000042F0):
        text = bytes(data).decode("ascii", errors="replace").rstrip("\x00\ufffd ")
        details.append(f"Text {text!r}" if text else "Text empty/non-printable")
    elif can_id == 0x00004300 and data:
        protocol_type = BATTERY_TYPES.get(data[0], f"unknown (0x{data[0]:02X})")
        details.append(
            f"Reported value {data[0]}: likely parallel battery count for this combiner "
            f"(protocol v1.20 system-type interpretation: {protocol_type})"
        )
    elif can_id == 0x00007310 and len(data) == 8:
        hardware_type = {0: "unspecified", 1: "A", 2: "B"}.get(
            data[0], f"reserved ({data[0]})"
        )
        details.extend([
            f"Hardware version {hardware_type} V{data[2]}.{data[3]}",
            f"Software version V{data[4]}.{data[5]}",
            f"Software development version V{data[6]}.{data[7]}",
        ])
    elif can_id == 0x00007320 and len(data) == 8:
        cell_count = _le16(data, 0)
        capacity_ah = _le16(data, 6)
        details.extend([
            f"Cells per battery {cell_count}",
            f"Series modules {data[2]}",
            f"Cells per module {data[3]}",
            f"Voltage level {_le16(data, 4)} V",
            f"AH number {capacity_ah} Ah",
        ])
    elif 0x18FF9700 <= can_id <= 0x18FF97FF and len(data) == 8:
        sequence = data[0]
        checksum_ok = data[7] == ((0xFF - sequence) & 0xFF)
        tower = can_id & 0xFF
        if not checksum_ok:
            details.append(f"Tower {tower}, sequence {sequence}: checksum mismatch")
        elif sequence >= 180:
            details.append(f"Tower {tower}, sequence {sequence}: outside known 6-module cell layout")
        else:
            module_index = sequence // 30
            cell_group = ((sequence % 30) // 3) * 3
            values = []
            for byte_index in (1, 3, 5):
                cell_value = data[byte_index]
                if not unsigned_cells and cell_value >= 0x80:
                    cell_value -= 0x100
                voltage = 3.2 + cell_value * 0.0025
                if 2.0 < voltage < 4.5:
                    cell_in_module = cell_group + (byte_index - 1) // 2 + 1
                    cell_number = module_index * 30 + cell_in_module
                    values.append(f"cell {cell_number} {voltage:.3f} V")
                    cell_updates.append({
                        "battery": tower,
                        "cell": cell_number,
                        "module": module_index + 1,
                        "value": voltage,
                    })
            summary = ", ".join(values) if values else "no valid cell values"
            details.append(
                f"Tower {tower}, module {module_index + 1}, sequence {sequence}: {summary} (checksum OK)"
            )
    elif 0x18FF9800 <= can_id <= 0x18FF98FF and len(data) == 8:
        sequence = data[0]
        checksum_ok = data[7] == ((0xFF - sequence) & 0xFF)
        tower = can_id & 0xFF
        if checksum_ok:
            first_probe = max(sequence, 1)
            temperatures = [
                f"probe {first_probe + index} {data[index + 1] - 40} °C"
                for index in range(6)
                if data[index + 1] != 0xFF and first_probe + index <= 12
            ]
            summary = ", ".join(temperatures) if temperatures else "no populated sensors"
            details.append(f"Battery {tower}, temperature sequence {sequence}: {summary} (checksum OK)")
        else:
            details.append(f"Battery {tower}, temperature sequence {sequence}: checksum mismatch")
    elif can_id in COMBINER_BUSES and (report := decode_combiner(frame)):
        details.append(f"Sequence 0x{data[0]:02X}, check byte OK")
        if data[0] == 0:
            details.extend([
                f"Combined voltage {report['voltage_v']:.1f} V",
                f"Combined current {report['current_a']:.1f} A",
                f"Calculated power {report['power_w']:.2f} W",
            ])
        elif data[0] == 3:
            details.extend([
                f"Remaining energy {report['remaining_wh']} Wh",
                f"Total energy {report['total_wh']} Wh",
            ])
        else:
            details.append(f"Experimental charge {report['charge_count'] * 10:,} Wh, "
                           f"discharge {report['discharge_count'] * 10:,} Wh")
    elif can_id in COMBINER_BUSES and len(data) == 8:
        sequence = data[0]
        checksum_ok = data[7] == ((0xFF - sequence) & 0xFF)
        details.append(
            f"Sequence {sequence}, payload {bytes(data[1:7]).hex(' ').upper()}, "
            f"checksum {'OK' if checksum_ok else 'mismatch'}; raw payload"
        )

    if (frame.get("bus") == 1 and len(data) == 8
            and 0x18FFF2 <= can_id >> 8 <= 0x18FFF5 and 1 <= (can_id & 0xFF) <= 3):
        mismatch = "" if data[7] == (can_id & 0xFF) else " (ID mismatch)"
        details.append(f"Battery address {data[7]}{mismatch}")
    return details, cell_updates


def _extrema_modules(data):
    def pair(offset):
        high, low = data[offset:offset + 2]
        return f"{high}/{low}" if 1 <= high <= 6 and 1 <= low <= 6 else None

    return {"voltage_modules": pair(2), "likely_temperature_modules": pair(0)}


def decode_battery_updates(frame):
    """Extract per-battery current, temperatures and extrema locations from observed frames."""
    data = frame["data"]
    can_id = frame["id"]
    if not frame["extended"] or len(data) != 8:
        return None

    if frame["bus"] == 1 and 0x18FFF301 <= can_id <= 0x18FFF303:
        return {
            "battery": can_id & 0xFF,
            "current": 3200 - _le16(data, 2) * 0.1,
            "max_temperature": data[0] - 40 if data[0] != 0xFF else None,
            "min_temperature": data[1] - 40 if data[1] != 0xFF else None,
        }

    if frame["bus"] == 1 and 0x18FFF401 <= can_id <= 0x18FFF403:
        return {"battery": can_id & 0xFF, **_extrema_modules(data)}

    if frame["bus"] == 1 and 0x18FF9801 <= can_id <= 0x18FF9803:
        sequence = data[0]
        if data[7] != ((0xFF - sequence) & 0xFF):
            return None
        first_probe = max(sequence, 1)
        temperatures = [
            {"probe": first_probe + index, "value": data[index + 1] - 40}
            for index in range(6)
            if data[index + 1] != 0xFF and first_probe + index <= 12
        ]
        if temperatures:
            return {"battery": can_id & 0xFF, "temperatures": temperatures}
    return None


def decode_can0_status(frame):
    """Return structured status details only for supported CAN0 frames."""
    data = frame["data"]
    can_id = frame["id"]
    if not frame["extended"] or frame.get("bus") != 0:
        return None

    if can_id == 0x4210 and len(data) >= 8:
        return {
            "pack_voltage": _le16(data, 0) * 0.1,
            "pack_current": _le16(data, 2) * 0.1 - 3000,
            "pack_temperature": _le16(data, 4) * 0.1 - 100,
            "soc": data[6],
            "soh": data[7],
        }
    if can_id == 0x4220 and len(data) >= 8:
        return {
            "charge_cutoff_voltage": _le16(data, 0) * 0.1,
            "discharge_cutoff_voltage": _le16(data, 2) * 0.1,
            "max_charge_current": _le16(data, 4) * 0.1 - 3000,
            "max_discharge_current": abs(_le16(data, 6) * 0.1 - 3000),
        }
    if can_id == 0x4230 and len(data) >= 8:
        return {
            "max_cell_voltage": _le16(data, 0) * 0.001,
            "min_cell_voltage": _le16(data, 2) * 0.001,
            "max_cell_battery": _le16(data, 4),
            "min_cell_battery": _le16(data, 6),
        }
    if can_id in (0x4240, 0x4260, 0x4270) and len(data) >= 8:
        if can_id == 0x4240:
            return {
                "max_cell_temperature": _le16(data, 0) * 0.1 - 100,
                "min_cell_temperature": _le16(data, 2) * 0.1 - 100,
                "max_cell_temperature_battery": _le16(data, 4),
                "min_cell_temperature_battery": _le16(data, 6),
            }
        if can_id == 0x4260:
            return {
                "max_module_voltage": _le16(data, 0) * 0.001,
                "min_module_voltage": _le16(data, 2) * 0.001,
                "max_module_voltage_number": _le16(data, 4),
                "min_module_voltage_number": _le16(data, 6),
            }
        return {
            "max_module_temperature": _le16(data, 0) * 0.1 - 100,
            "min_module_temperature": _le16(data, 2) * 0.1 - 100,
            "max_module_temperature_number": _le16(data, 4),
            "min_module_temperature_number": _le16(data, 6),
        }
    if can_id == 0x4250 and len(data) >= 8:
        status = data[0]
        return {
            "state": STATE_NAMES.get(status & 0x07, f"unknown ({status & 0x07})"),
            "forced_charge": bool(status & 0x08),
            "balancing_charge": bool(status & 0x10),
            "cycle_count": data[1],
            "faults": _active_flags(_le16(data, 2), FAULT_NAMES),
            "alarms": _active_flags(_le16(data, 4), ALARM_NAMES),
            "protections": _active_flags(_le16(data, 6), PROTECTION_NAMES),
        }
    if can_id == 0x4280 and len(data) >= 2:
        return {
            "charge_forbidden": data[0] == 0xAA,
            "discharge_forbidden": data[1] == 0xAA,
        }
    if can_id == 0x4290 and data:
        return {"extended_faults": _active_flags(data[0], EXTENDED_FAULT_NAMES)}
    if can_id in (0x42E0, 0x42F0):
        value = bytes(data).decode("ascii", errors="replace").rstrip("\x00\ufffd ")
        return {"text": value or "empty/non-printable"}
    if can_id == 0x4300 and data:
        return {
            "parallel_battery_count_candidate": data[0],
            "protocol_system_type": BATTERY_TYPES.get(data[0], f"unknown (0x{data[0]:02X})"),
        }
    if can_id == 0x7310 and len(data) == 8:
        hardware_type = {0: "unspecified", 1: "A", 2: "B"}.get(
            data[0], f"reserved ({data[0]})"
        )
        return {
            "hardware_version": f"{hardware_type} V{data[2]}.{data[3]}",
            "software_version": f"V{data[4]}.{data[5]}",
            "software_development_version": f"V{data[6]}.{data[7]}",
        }
    if can_id == 0x7320 and len(data) == 8:
        return {
            "cells_per_battery": _le16(data, 0),
            "battery_module_quantity": _le16(data, 0),  # Legacy API key
            "series_modules": data[2],
            "cells_per_module": data[3],
            "voltage_level": _le16(data, 4),
            "ah_number": _le16(data, 6),
        }
    return None


def describe_frame(frame):
    if not frame["extended"]:
        return "Undocumented standard CAN frame; raw payload only"
    return MESSAGE_DESCRIPTIONS.get(
        frame["id"],
        "Undocumented extended CAN frame; raw payload only",
    )


class GVRETParser:
    """Incrementally extracts classic GVRET CAN data frames from a TCP stream."""

    def __init__(self):
        self.buffer = bytearray()

    def feed(self, chunk):
        self.buffer.extend(chunk)
        frames = []
        while True:
            marker = self.buffer.find(b"\xF1")
            if marker < 0:
                self.buffer.clear()
                break
            if marker:
                del self.buffer[:marker]
            if len(self.buffer) < 2:
                break
            command = self.buffer[1]
            if command == 0:
                if len(self.buffer) < 11:
                    break
                length_and_bus = self.buffer[10]
                length = length_and_bus & 0x0F
                if length > 8:
                    del self.buffer[0]
                    continue
                packet_length = 11 + length
                if len(self.buffer) < packet_length:
                    break
                timestamp = int.from_bytes(self.buffer[2:6], "little")
                raw_id = int.from_bytes(self.buffer[6:10], "little")
                frames.append({
                    "timestamp": timestamp,
                    "id": raw_id & 0x7FFFFFFF,
                    "extended": bool(raw_id & 0x80000000),
                    "bus": (length_and_bus >> 4) & 0x0F,
                    "data": bytes(self.buffer[11:packet_length]),
                })
                del self.buffer[:packet_length]
            elif command == 1:
                if len(self.buffer) < 6:
                    break
                del self.buffer[:6]
            else:
                del self.buffer[:2]
        return frames


def gvret_worker():
    while True:
        try:
            with socket.create_connection((GVRET_HOST, GVRET_PORT), timeout=5) as connection:
                connection.settimeout(1)
                connection.sendall(GVRET_INIT_BYTES)
                with state_lock:
                    state.update(connected=True, error=None)
                publish("status", snapshot_state())
                parser = GVRETParser()
                unsigned_cells = False
                while True:
                    try:
                        chunk = connection.recv(4096)
                    except socket.timeout:
                        continue
                    if not chunk:
                        raise ConnectionError("GVRET closed the TCP connection")
                    for frame in parser.feed(chunk):
                        unsigned_cells = cell_mode(frame, unsigned_cells)
                        process_frame(frame, unsigned_cells)
        except (OSError, ConnectionError) as error:
            with state_lock:
                state.update(connected=False, error=f"{type(error).__name__}: {error}")
            publish("status", snapshot_state())
            time.sleep(3)


def snapshot_state():
    with state_lock:
        return dict(state)


def process_frame(frame, unsigned_cells=False):
    with state_lock:
        state["frames"] += 1
        state["last_frame"] = time.time()
    frame["message"] = describe_frame(frame)
    if frame["id"] in COMBINER_BUSES:
        report = decode_combiner(frame)
        frame["combiner"] = report
        frame["energy"] = report if report and "remaining_wh" in report else None
    frame["unsigned_cells"] = unsigned_cells
    frame["details"], frame["cell_updates"] = decode_protocol_details(frame, unsigned_cells)
    frame["battery_updates"] = decode_battery_updates(frame)
    frame["can0_status"] = decode_can0_status(frame)
    frame["decoded"] = dashboard_signals(frame["id"], frame["can0_status"])
    if not frame["details"] and not frame["decoded"]:
        frame["details"] = ["No field decoder; raw payload shown"]
    frame["id_hex"] = f"{frame['id']:08X}" if frame["extended"] else f"{frame['id']:03X}"
    frame["data_hex"] = " ".join(f"{byte:02X}" for byte in frame["data"])
    frame["data"] = list(frame["data"])
    frame["timestamp"] = time.time()
    publish("frame", frame)
    publish("status", snapshot_state())


class DashboardHandler(BaseHTTPRequestHandler):
    def handle_one_request(self):
        # A browser can abandon a socket before it even sends the request line.
        try:
            super().handle_one_request()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            self.close_connection = True

    def do_GET(self):
        route = urlparse(self.path).path
        if route == "/api/status":
            payload = json.dumps(snapshot_state()).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
        elif route == "/api/events":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            subscriber = queue.Queue(maxsize=200)
            with clients_lock:
                clients.add(subscriber)
            try:
                self.wfile.write(f"event: status\ndata: {json.dumps(snapshot_state())}\n\n".encode("utf-8"))
                self.wfile.flush()
                while True:
                    try:
                        message = subscriber.get(timeout=15)
                        event = json.loads(message)
                        output = f"event: {event['event']}\ndata: {json.dumps(event['data'])}\n\n"
                    except queue.Empty:
                        output = ": keepalive\n\n"
                    self.wfile.write(output.encode("utf-8"))
                    self.wfile.flush()
            finally:
                with clients_lock:
                    clients.discard(subscriber)
        else:
            path = ROOT / ("dashboard.html" if route == "/" else route.lstrip("/"))
            if path.parent != ROOT or not path.is_file():
                self.send_error(404)
                return
            content_type = "application/json; charset=utf-8" if path.suffix == ".json" else "text/html; charset=utf-8"
            payload = path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    def log_message(self, format_string, *args):
        print(f"[http] {self.address_string()} - {format_string % args}")


def main():
    threading.Thread(target=gvret_worker, daemon=True).start()
    server = ThreadingHTTPServer((HTTP_HOST, HTTP_PORT), DashboardHandler)
    print(f"Dashboard: http://{HTTP_HOST}:{HTTP_PORT}")
    print(f"GVRET: {GVRET_HOST}:{GVRET_PORT} (CAN0 and CAN1)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping dashboard")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
