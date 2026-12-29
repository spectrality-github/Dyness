# Dyness HV Battery Monitor

Local monitoring for a Solis HV hybrid inverter, a Dyness HV combiner and three Dyness Tower T21 batteries. Each tower has six modules of 30 cells, giving **180 cells per battery and 540 cells in total**.

| GVRET bus | Tasmota bus | Connection |
|---|---|---|
| CAN0 | Bus 1 | Solis inverter ↔ Dyness combiner |
| CAN1 | Bus 2 | Dyness combiner ↔ three T21 towers |

The [dashboard](dashboard.html) compares the combined BMS reports on CAN0 with individual battery measurements on CAN1. The [Python bridge](app.py) requests GVRET binary mode over TCP and does not transmit CAN frames.

## Run on Windows

Use Python 3.10 or later. The bridge uses only the standard library. From the project directory, run

```powershell
python app.py
```

Open [the dashboard](http://127.0.0.1:8080). If you use the Windows Python launcher, `py app.py` also works. Run `python -m unittest` to test the decoder without connecting to the batteries.

| Environment variable | Default | Purpose |
|---|---|---|
| `GVRET_HOST` | `192.168.3.54` | Sniffer address |
| `GVRET_PORT` | `23` | GVRET TCP port |
| `HTTP_HOST` | `127.0.0.1` | Dashboard bind address |
| `HTTP_PORT` | `8080` | Dashboard port |

Keep the web server on localhost unless remote access is protected. The bridge serves files from the project directory, including captures. The dashboard reads status from `/api/status` and live events from `/api/events`.

Signal definitions are built into `app.py`. The bridge uses `decode_can0_status()` for CAN0 readings, `dashboard_signals()` for dashboard field names and `decode_combiner()` for combined telemetry. Restart the bridge after Python changes. Refresh the browser after HTML changes.

## Reading the dashboard

- **Battery energy** displays remaining and total energy in kWh. The experimental counters below it show estimated Wh and have unknown rollover behaviour.
- **Combined battery output** uses voltage and current from one frame. Positive power means charging and negative power means discharging. Both buses report the same system, so the dashboard uses the latest valid report from either bus for each measurement.
- **Cell voltage** runs from blue at the lowest voltage to green at the highest. The scale uses the CAN0 limits when available and falls back to the observed CAN1 range. Coverage counts indicate which cells have been seen. A missed update can leave an older reading visible.
- **Amber borders** indicate possible balancing candidates. When the CAN0 balancing request is on, the dashboard highlights cells within 2.5 mV of their own battery's highest reading. No individual balancing switch has been verified from CAN.

## CAN decoding reference

The [full baseline](baseline_20261229_214800.md) contains **47 distinct CAN IDs**. Nine have no identified payload fields. The host query is listed separately. All mappings below refer to this installation. Byte and bit numbering starts at zero. `B2` means byte 2 and `W2` means the unsigned little-endian 16-bit word starting at byte 2.

### CAN0 summary and identification

| ID | Fields and interpretation |
|---|---|
| `0x4200` | Host query. No payload fields decoded. |
| `0x4210` | Pack voltage W0 / 10 V, current W2 / 10 − 3000 A, temperature W4 / 10 − 100 °C, SOC B6 and SOH B7 in %. |
| `0x4220` | Charge and discharge cutoff voltages and current limits. |
| `0x4230` | Highest and lowest cell voltages W0 and W2 in mV. W4 and W6 identify the corresponding **batteries** on this combiner. |
| `0x4240` | Highest and lowest temperatures and corresponding battery numbers. |
| `0x4250` | B0 bits 0–2 give state, bit 3 forced charge and bit 4 balancing request. B1 gives cycle count. W2, W4 and W6 carry faults, alarms and protections. |
| `0x4260` | Highest and lowest cell voltages and corresponding **module numbers** in W4 and W6. |
| `0x4270` | Temperature extrema and module numbers. |
| `0x4280`, `0x4290` | Charge/discharge inhibition and extended fault flags. |
| `0x42E0`, `0x42F0` | Serial number and manufacturer text. |
| `0x4300` | B0 = 3. Protocol v1.20 maps 3 to Tower T7, but the installed towers are T21. A parallel battery count of three is plausible and unconfirmed. |
| `0x7310` | Hardware and software versions. |
| `0x7320` | W0 = 180 cells per battery, B2 = 6 modules, B3 = 30 cells per module, W4 = 576 V, W6 = 111 Ah. |

### Combiner telemetry · CAN0 `0x18FF9AD2` and CAN1 `0x18FF9AF9`

Both IDs carried all 15 sequences in the captures. The dashboard accepts eight-byte reports with B0 as the sequence and B7 equal to `0xFF − B0`. This check covers the sequence only. Three sequences have implemented fields, including one experimental mapping. The other 12 retain their raw payloads.

| B0 | Dashboard status | Interpretation or open question |
|---|---|---|
| `0x00` | Partial | Current = (32000 − W1) / 10 A. Voltage = W3 / 10 V. Power = voltage × current / 1000 kW. W5 unknown. |
| `0x01` | Candidate | W1 and W4 × 2.5 mV came close to cell extrema. B3 and B6 may identify modules. The voltage comparison showed a 2 mV difference. |
| `0x02` | Raw | No verified fields. |
| `0x03` | Partial | Remaining energy = W3 × 0.01 kWh. Total energy = W5 × 0.01 kWh. W1 unknown. |
| `0x04` | Raw | No verified fields. |
| `0x05` | Candidate | W5 / 10 matched 32% SOC. Check again at a different SOC. |
| `0x06` | Candidate | B1 = 6 and B4 = 30 match the module and cell counts. |
| `0x07`–`0x0A` | Raw | No verified fields. |
| `0x0B` | Raw | CAN1 B5 cycled through 1–3. CAN0 carried a different payload. |
| `0x0C` | Experimental | Charge estimate = W2 × 10 Wh. Discharge estimate = W5 × 10 Wh. Only the low bytes changed. Full field widths, rollover and lifetime totals are unknown. |
| `0x0D` | Raw | No verified fields. |
| `0x0E` | Raw | B2 differed between buses. |

During charging, W2 rose by four counts while W5 stayed fixed. During discharge, W5 rose by four while W2 stayed fixed. Both were stable at idle. The short recordings support the **10 Wh increment** but cannot establish absolute cumulative energy.

### Per-battery streams and remaining unknown bytes

The suffixes `01`–`03` identify batteries 1–3. For CAN1 F2 through F5, B7 repeats the address. The decoder flags mismatches and groups by CAN ID.

| Bus | ID or sequence | Decoded fields | Remaining questions |
|---|---|---|---|
| Both | `0x18FF9701–03` | B0 starts a group of three cells. B1, B3 and B5 carry voltage codes. | B2, B4 and B6 follow a module pattern. Individual balancing remains unverified. |
| Both | `0x18FF9801–03` | B0 starts at probe 1 or 7. B1–6 give raw − 40 °C. Two probes per module. | Dashboard probe values come from CAN1. |
| Both | `0x18FF9A01–03`, B0 = `0x40` | W3 / 10 V and (32000 − W5) / 10 A | B1, B2, B7 |
| Both | `0x18FF9A01–03`, B0 = `0x41` | W3 and W5 give max/min cell voltage in mV. B7 gives module count. | B1, B2 |
| CAN1 | `0x18FFF201–03` | W0 / 10 V, W2 and W4 max/min cell voltage in mV | B6 |
| CAN1 | `0x18FFF301–03` | B0 and B1 minus 40 give max/min °C. Current = (32000 − W2) / 10 A. | B4–6 |
| CAN1 | `0x18FFF401–03` | B2 and B3 identify modules with highest and lowest cell voltages. | B0 and B1 may identify temperature extrema. B4–6 unknown. |
| CAN1 | `0x18FFF501–03` | B7 address only | B0–6 |

#### Cell voltage and balancing

For the voltage and temperature streams, B7 must equal `0xFF − B0`. The observed voltage sequence runs 1, 4, 7, …, 178. A full update takes 60 frames per tower. The dashboard builds the cell grid from CAN1.

Cell voltage in volts is `3.2 + code × 0.0025`. Both Python and Berry use unsigned codes when the combined minimum from CAN0 `0x4230` W2 exceeds 3200 mV. At exactly 3200 mV, below it, before the first report or at `0xFFFF`, they use signed codes. Cached samples are reinterpreted when the mode changes.

In the idle baseline, all 5,049 adjacent bytes matched `8 × module_number + 5` for one-based modules 1–6. The observed values were `0D 15 1D 25 2D 35`. The low three bits stayed at `101`. Compare the same cells during an active balancing request before assigning meanings to these bits.

### Nine IDs with unidentified payloads

| Bus | ID | Observation |
|---|---|---|
| CAN0 | `0x18FF9A00` | B0 = `0x42` in the baseline. |
| Both | `0x18FF9BD0` | Repeated payload. Purpose unknown. |
| CAN0 | `0x18FFA000`, `0x18FFA001` | Two internal frames with no verified fields. |
| CAN1 | `0x18FFF500` | All bytes zero in the baseline. |
| CAN1 | `0x18FFF601`, `0x18FFF602`, `0x18FFF603` | W0 and W2 varied and were usually equal. B4–7 stayed fixed per battery. |
| CAN1 | `0x00FF9DF9` | B5 cycled through 1–3. Its purpose is unknown. |

## Saved captures · 29 December 2026

Each recording covers about one minute. The first three retain selected IDs. The baseline retains all frames delivered by the dashboard stream. Host arrival times and missing frames limit precise timing comparisons.

| State | Analysis | Raw data | Key result |
|---|---|---|---|
| Idle | [Report](dyness_20261229_211213.md) | [CSV](dyness_20261229_211213.csv) | 20.70 / 63.93 kWh agrees with 32% SOC. |
| Discharge | [Report](dyness_20261229_212536.md) | [CSV](dyness_20261229_212536.csv) | Remaining energy fell 40 Wh. Integrated output was about 39.8 Wh. |
| Charge | [Report](dyness_20261229_213457.md) | [CSV](dyness_20261229_213457.csv) | All matched currents agreed at +4.3 A. Remaining energy rose 40 Wh against about 42 Wh input. |
| Idle, balancing request off | [Baseline](baseline_20261229_214800.md) | [CSV](baseline_20261229_214800.csv) · [Per-cell CSV](baseline_20261229_214800_cells.csv) | 31,269 frames. CAN1 covered 540/540 cells. CAN0 missed battery 3 cells 88–90. |

For the next comparison, prioritise high and low SOC and a naturally occurring balancing request. Record both buses and compare the `0x18FF97xx` adjacent bytes, F5/F6 payloads and `0x4250` bit 4 against the baseline. A single flag change alone cannot identify an active balancing cell.

## Tasmota on ESP32-C6

The standalone [Berry driver](dyness_bms_optimized.be) uses 500 kbit/s listen-only mode and requests a 64-frame receive queue. It reads cell and probe streams on Tasmota Bus 1 and per-battery F2/F3 summaries on Bus 2. Its web view includes colored cells, module sums and battery sums. Missing cell readings prevent incomplete totals from being displayed.

Load only one driver from `preinit.be` and reboot to apply its TWAI configuration.

```berry
load('dyness_bms_optimized')
```

Set `self.show_cells = false` for a compact web view. The D2/F9 power, energy and experimental counter mappings described above are dashboard-only.

## References

- [Dyness CANBus Protocol v1.20](Dyness_CAN-Bus-Protocol.pdf) and [local DBC](Dyness_High_Voltage_CAN_v1.20.dbc)
- [Dyness-CAN-Monitoring](https://github.com/Chavell3/Dyness-CAN-Monitoring) for community protocol work
- [Battery-Emulator decoder](https://github.com/dalathegreat/Battery-Emulator/blob/main/Software/src/battery/PYLON-BATTERY.cpp) for the voltage mode rule and energy layout used as a starting point

The internal combiner mappings are based on this T21 installation. Check them against the firmware and measurements of any other system before relying on them.
