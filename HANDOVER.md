# Wi-Fi CSI Virtual Fencing — Engineering Handover Guide (Windows & Linux)

This document is the complete engineering handover for the **DRDO Wi-Fi Fencing (CSI Perimeter Defense & Intrusion Detection System)**. It covers the final working architecture, hardware inventory, design decisions, Windows & Linux setup, ESP32 firmware flashing and diagnostics, signal-processing pipeline, structured experiment playbook, API reference, troubleshooting, and recommended next steps.

---

## Table of Contents

1. [Project Overview & Current Status](#1-project-overview--current-status)
2. [End-to-End Architecture & Key Engineering Decisions](#2-end-to-end-architecture--key-engineering-decisions)
3. [Hardware Inventory & Configuration](#3-hardware-inventory--configuration)
4. [Software Setup Guide (Windows 10/11 & Linux)](#4-software-setup-guide-windows-1011--linux)
5. [Firmware Guide, Flashing & Serial Diagnostics](#5-firmware-guide-flashing--serial-diagnostics)
6. [Signal Processing & Hybrid Detection Pipeline](#6-signal-processing--hybrid-detection-pipeline)
7. [Experiments & Testing Playbook](#7-experiments--testing-playbook)
8. [Automated Test Suite, REST API & WebSocket Reference](#8-automated-test-suite-rest-api--websocket-reference)
9. [Troubleshooting & Common Pitfalls](#9-troubleshooting--common-pitfalls)
10. [Suggested Next Engineering Tasks](#10-suggested-next-engineering-tasks)

---

## 1. Project Overview & Current Status

The **Wi-Fi Fencing System** is a device-free, 802.11n OFDM **Channel State Information (CSI)** virtual tripwire. It uses a standard 2.4 GHz Wi-Fi router as the RF transmitter and two ESP32 receivers (`RX1` and `RX2`) to detect, localize, and log both moving intruders and stationary obstructions crossing the Fresnel zone between the router and the receivers—without cameras, worn tags, or optical line-of-sight.

### What Is Working Today

| Capability | Status | Details |
| :--- | :--- | :--- |
| **Dual-Receiver ESP-NOW Wireless Relay + USB Gateway** | Working | Both `RX1` (USB Gateway) and `RX2` (wireless remote on power bank) run the exact same auto-role firmware (`firmware/esp32_csi_relay/esp32_csi_relay.ino`). Both streams (`CSI_DATA,RX1,...` and `CSI_DATA,RX2,...`) arrive over `RX1`'s single USB cable at `921600` baud. |
| **Passwordless Bistatic Triggering** | Working | `RX1` injects 65 Hz 6 Mbps OFDM Null-Data + Probe Request frames to elicit continuous OFDM ACK/response packets from the TP-Link router—no router password or separate TX ESP32 is required. |
| **Hybrid Detection Engine** | Working | Combines a **Dynamic Motion Tripwire** (PCA/SVD variance, SNR-weighted phase variance, STFT micro-Doppler, spatial cosine decorrelation) with a **Frozen-Baseline Static Presence / Loitering** branch (detects stationary people blocking a beam and holds the alarm beyond 15 s until they leave). |
| **Adaptive CA-CFAR + 4-State Hysteresis FSM** | Working | Median/MAD-based adaptive CFAR threshold with target self-masking prevention, 10 s ambient calibration, bounded hysteresis counters, and `IDLE → PERTURBATION → BREACH_CONFIRMED → COOLDOWN` transitions. |
| **Dual-Topology 3D Spatial Localization** | Working | Supports `Opposite (-x | 0 | +x)` and `Collinear (0 → +x → x+n)` receiver layouts via the dashboard or `POST /api/topology`. |
| **Real-Time Tactical Web Dashboard** | Working | FastAPI + WebSocket (`30 FPS`) HUD at `http://localhost:8000` with Tripwire Oscilloscope, 64-Subcarrier Waterfall Spectrogram, Subcarrier Amplitude Profile, multi-node status cards, Web Audio siren, CSV audit log, and 3D Island Physics Studio. |
| **Cross-Platform Host Support** | Working | Auto-detects ESP32 USB-UART serial ports on **Windows** (`COMx`), **Linux** (`/dev/ttyUSB*`, `/dev/ttyACM*`), and **macOS** (`/dev/cu.*`). |
| **Physics Simulators & Automated Tests** | Working | Includes 2D Fresnel multipath simulator, 3D Island Physics Engine, and a 31-test automated `pytest` suite. |

### Verified Dual-Receiver Bench Snapshot (Last Live Hardware Run)

- **Firmware flashed on `RX1` (`78:1C:3C:2D:2C:D0`) and `RX2` (`2C:BC:BB:92:ED:B8`)**: `firmware/esp32_csi_relay/esp32_csi_relay.ino`
- **Target Router Locked**: `Udgatalab2.4` (`BSSID: E8:48:B8:5A:69:A3`, Channel `10`)
- **6.5 s Dual-Stream USB Diagnostic Check (`921600` baud)**: `219` `CSI_DATA,RX1` frames + `86` `CSI_DATA,RX2` wireless relay frames received over `RX1`'s single USB cable.
- **Live Backend Snapshot (`GET /api/status`, `source_mode: "serial"`)**:
  - Aggregate FPS: `114.8`, state: `IDLE`, topology: `opposite`, localized zone: `PERIMETER SECURE`
  - `RX1` (USB Gateway): `online: true`, `83.1 FPS`, RSSI `-47.0 dBm`, Channel `10`, `hybrid_baseline_locked: true`
  - `RX2` (Wireless ESP-NOW Remote): `online: true`, `31.8 FPS`, RSSI `-42.0 dBm`, Channel `10`, `hybrid_baseline_locked: true`

---

## 2. End-to-End Architecture & Key Engineering Decisions

```mermaid
flowchart LR
    R["TP-Link 2.4 GHz Router\n(Udgatalab2.4, Ch 10)"]
    RX1["RX1 ESP32\nUSB Gateway\n(78:1C:3C:2D:2C:D0)"]
    RX2["RX2 ESP32\nWireless Remote\n(2C:BC:BB:92:ED:B8)"]
    PY["Host Laptop (Windows / Linux)\nFastAPI + Multi-Sector DSP/CFAR\n(server/manager.py)"]
    UI["Tactical Web Dashboard\nhttp://localhost:8000\n(WebSocket @ 30 FPS)"]

    RX1 -- "65 Hz 6 Mbps OFDM\nNull-Data + Probe Trigger" --> R
    R -- "OFDM ACK / Mgmt / Data" --> RX1
    R -- "OFDM ACK / Mgmt / Data" --> RX2
    RX2 -- "ESP-NOW 138-byte\npacked CSI (<=60 Hz)" --> RX1
    RX1 -- "USB-UART 921600 baud\nCSI_DATA,RX1,... & RX2,..." --> PY
    PY -- "JSON Telemetry + Alerts" --> UI
```

### Key Engineering Decisions (Why Things Are Built This Way)

1. **Commercial Router + Passwordless Bistatic Triggering (No Dedicated TX ESP32 Needed)**
   - Early prototypes used a second ESP32 SoftAP (`firmware/esp32_csi_tx`) as the transmitter. To cover larger areas with higher transmit power and stable OFDM frames, we switched to using a commercial TP-Link router as the RF source.
   - `RX1` runs in promiscuous mode and injects lightweight **6 Mbps OFDM Null-Data** frames (24 bytes, `65 Hz`) plus **Probe Requests** (every 4th trigger). The router replies with hardware 6 Mbps OFDM ACKs and Probe Responses, yielding high-rate, stable 64-subcarrier CSI without needing the router's Wi-Fi password.

2. **Pivot from Wi-Fi UDP (`esp32_csi_udp_rx`) to ESP-NOW Wireless Relay + USB Gateway (`esp32_csi_relay`)**
   - We first built a wireless Wi-Fi UDP architecture (`firmware/esp32_csi_udp_rx/esp32_csi_udp_rx.ino`) with automatic `HELLO:<node_id>` / `ACK_HOST` discovery on UDP port `5555`.
   - Both ESP32 boards connected successfully to `Udgatalabguest`, **but the router's Guest Network AP client isolation blocked ESP32-to-laptop UDP packets**.
   - **Solution**: We pivoted to `firmware/esp32_csi_relay/esp32_csi_relay.ino`:
     - `RX2` captures `Router → RX2` CSI passively and relays packed `138-byte` structs (`magic = 0xA5`, seq, RSSI, noise floor, channel, up to 128 raw IQ bytes) over **ESP-NOW** directly to `RX1` (capped at `~60 Hz`).
     - `RX1` forwards both local `CSI_DATA,RX1,...` and remote `CSI_DATA,RX2,...` CSV lines over its single USB serial port at `921600` baud.
     - **Benefits**: Completely bypasses router client isolation, requires zero Wi-Fi passwords, lets the host laptop stay on its regular internet Wi-Fi, and uses one identical binary for both boards.

3. **Target SSID Pinning (`TARGET_SSID "Udgatalab2.4"`)**
   - When `TARGET_SSID` was left empty (`""`), the strongest-RSSI auto-scan accidentally locked onto a nearby mobile hotspot (`Galaxy M53 5G 1530`, Channel `6`, `-58 dBm`) instead of the TP-Link router (Channel `10`, `-60 dBm`).
   - Pinning `#define TARGET_SSID "Udgatalab2.4"` ensures both `RX1` and `RX2` lock onto the exact same router and channel (`10`), which is mandatory for ESP-NOW peer delivery (both radios share the same primary channel).

4. **Strict Single-Router Filtering & Peer MAC Exclusion**
   - Inside `wifi_csi_rx_callback()` in `esp32_csi_relay.ino`, `RX1` explicitly drops frames from `RX2_MAC`, and `RX2` explicitly drops frames from `RX1_MAC`.
   - It then filters to frames matching either the lower 5 bytes of the target router's BSSID or ACKs addressed to `RX1_MAC`. This prevents ESP-NOW relay frames and neighboring AP beacons from polluting the `Router → Node` CSI signal.

5. **ESP32 Hardware `first_word` Header Stripping & Guard/DC Interpolation**
   - ESP32 CSI buffers frequently start with the invalid hardware word `[14, -32]` followed by zero-padded guard/DC subcarriers. `CSIParser._decode_esp32_iq_ints()` zeros `[14, -32]` and linearly interpolates empty subcarriers across the active spectrum before amplitude/phase computation.

6. **Separate Per-Node Sector Pipelines**
   - `server/manager.py` instantiates an independent `SectorPipeline` (`preprocessor`, `feature_extractor`, `detector`) for each receiver (`RX1`, `RX2`, or any newly discovered `RXn`). Aggregate system state uses highest-severity-wins logic, while `compute_localized_zone()` maps which combination of receivers triggered under the active topology.

---

## 3. Hardware Inventory & Configuration

### Handed-Over Hardware

| Component | Identifier / Details | Role | Power Source |
| :--- | :--- | :--- | :--- |
| **TP-Link 2.4 GHz Router** | SSID: `Udgatalab2.4`<br>BSSID: `E8:48:B8:5A:69:A3`<br>Channel: `10` (20 MHz HT20) | RF Transmitter (TX) | Wall adapter (`9 V` or `12 V` DC barrel—check bottom label) or portable solution below |
| **ESP32 Board #1 (`RX1`)** | MAC: `78:1C:3C:2D:2C:D0` | USB Gateway + 65 Hz OFDM Trigger + Local CSI + ESP-NOW RX | Laptop USB data cable |
| **ESP32 Board #2 (`RX2`)** | MAC: `2C:BC:BB:92:ED:B8` | Wireless Remote CSI Sniffer + ESP-NOW TX → `RX1` | 5 V USB power bank or USB wall adapter |
| **USB Data Cable** | Micro-USB / USB-C (must carry data lines, not charge-only) | Connects `RX1` to host laptop | — |

### Powering the TP-Link Router Portably

A typical TP-Link router draws **~4–8 W**. Before connecting any battery pack, **check the voltage label on the bottom of the router** (usually `9 V ⎓ 0.6 A` or `12 V ⎓ 1 A`). **Never feed 12 V into a 9 V router.**

Three reliable portable options:
1. **USB-C PD Trigger Cable (9 V or 12 V to `5.5 × 2.1 mm` DC barrel)**: Best option with an 18 W+ USB-C PD power bank.
2. **USB-A `5 V → 9 V / 12 V` Step-Up Boost Cable**: Works with any standard `5 V / 2 A` power bank for routers drawing `≤ 1 A`.
3. **Mini Router UPS**: Dedicated 9 V/12 V battery pack with barrel-jack cables included and no low-load auto-shutoff.

Approximate runtimes: **10,000 mAh (37 Wh)** ≈ 5–6 hours; **20,000 mAh (74 Wh)** ≈ 10–12 hours.

### Changing the Router or Swapping ESP32 Boards

If you switch to a different router or replace either ESP32, update these 3 lines at the top of `firmware/esp32_csi_relay/esp32_csi_relay.ino` and re-flash **both** boards:

```cpp
#define TARGET_SSID      "Udgatalab2.4"  // Exact 2.4 GHz SSID of your router

static const uint8_t RX1_MAC[6] = {0x78, 0x1C, 0x3C, 0x2D, 0x2C, 0xD0}; // Board plugged into laptop USB
static const uint8_t RX2_MAC[6] = {0x2C, 0xBC, 0xBB, 0x92, 0xED, 0xB8}; // Wireless remote board
```

> **How to find an ESP32's MAC address**: Plug it into USB and run `esptool` (or flash `esp32_csi_relay` and open Serial Monitor at `921600` baud—the boot banner prints the exact MAC).

---

## 4. Software Setup Guide (Windows 10/11 & Linux)

### Prerequisites (Both OSes)
- **Python 3.10+** (3.11 or 3.12 recommended)
- **Git**
- **USB data cable** for `RX1`

Clone the repository:
```bash
git clone https://github.com/Sahil130202/wifi-fencing-csi.git
cd wifi-fencing-csi
```

---

### Option A: Windows 10 / 11 Setup

#### 1. Install USB-to-UART Driver (If `COM` Port Does Not Appear)
Most ESP32 dev boards use one of two USB-UART chips:
- **Silicon Labs CP210x**: Install *CP210x Universal Windows Driver* from Silicon Labs.
- **WCH CH340 / CH341**: Install the *CH341SER* driver from WCH.

Plug `RX1` into USB, open **Device Manager → Ports (COM & LPT)**, and note its port number (e.g., `COM3` or `COM4`).

#### 2. Create Virtual Environment & Install Dependencies

**PowerShell:**
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```
*(If PowerShell blocks script activation, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once, or use Command Prompt below.)*

**Command Prompt (CMD):**
```cmd
python -m venv .venv
.venv\Scripts\activate.bat
python -m pip install --upgrade pip
pip install -r requirements.txt
```

#### 3. Run the Server
- **Live dual-receiver ESP32 hardware (auto-detect COM port):**
  ```powershell
  python main.py --mode serial
  ```
- **Live ESP32 hardware (explicit COM port):**
  ```powershell
  python main.py --mode serial --serial-port COM3
  ```
- **Bench test without hardware (physics simulator):**
  ```powershell
  python main.py --mode simulator
  ```

Open **`http://localhost:8000`** in Chrome/Edge/Firefox.

> **Windows Firewall note (only if testing UDP mode on port `5555`)**: Allow inbound **UDP port `5555`** for Python in Windows Defender Firewall. In the primary `serial` (ESP-NOW relay) mode, no firewall changes are required.

---

### Option B: Linux Setup (Ubuntu / Debian / Arch / Fedora)

#### 1. Grant Serial Port Permissions
```bash
# Ubuntu / Debian:
sudo usermod -aG dialout $USER

# Arch Linux / Fedora:
sudo usermod -aG uucp $USER
```
**Log out and log back in** (or run `newgrp dialout`) for the group change to take effect.

Verify the ESP32 appears when plugged in:
```bash
ls -l /dev/ttyUSB* /dev/ttyACM* 2>/dev/null
```

> **Ubuntu note (`brltty` conflict)**: On some Ubuntu installs, the Braille display daemon `brltty` grabs CH340/CP210x adapters immediately and removes `/dev/ttyUSB0`. If `dmesg | grep brltty` shows it claiming your ESP32, run:
> ```bash
> sudo systemctl disable --now brltty-udev.service
> # or: sudo apt remove brltty
> ```

#### 2. Create Virtual Environment & Install Dependencies
```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install --upgrade pip
pip install -r requirements.txt
```

#### 3. Run the Server
- **Live dual-receiver ESP32 hardware (auto-detect port):**
  ```bash
  python3 main.py --mode serial
  ```
- **Live ESP32 hardware (explicit port):**
  ```bash
  python3 main.py --mode serial --serial-port /dev/ttyUSB0
  ```
- **Bench test without hardware (physics simulator):**
  ```bash
  python3 main.py --mode simulator
  ```

Open **`http://localhost:8000`** in your browser.

---

### Configuration Notes (`config.yaml` & CLI Flags)

`config.yaml` defaults to:
- `system.source_mode: "serial"`
- `system.serial.port: "auto"` (auto-detects `COMx` on Windows, `/dev/ttyUSB*` or `/dev/ttyACM*` on Linux, `/dev/cu.*` on macOS)
- `system.serial.baudrate: 921600`

CLI flags (`--mode`, `--serial-port`, `--udp-port`) are passed directly into the server via environment variables (`WIFI_FENCING_MODE`, `WIFI_FENCING_SERIAL_PORT`, `WIFI_FENCING_UDP_PORT`), so they always override `config.yaml` cleanly without editing the file.

---

## 5. Firmware Guide, Flashing & Serial Diagnostics

### Repository Firmware & Edge Scripts Overview

| Path | Role | Status |
| :--- | :--- | :--- |
| `firmware/esp32_csi_relay/esp32_csi_relay.ino` | **Universal ESP-NOW Wireless Relay + USB Gateway (`RX1` + `RX2`)** | **PRIMARY — flash to both ESP32s** |
| `firmware/esp32_csi_rx/esp32_csi_rx.ino` | Single-receiver Router → ESP32 USB serial sniffer (100 Hz trigger) | Legacy / single-node fallback |
| `firmware/esp32_csi_udp_rx/esp32_csi_udp_rx.ino` | Multi-node Wi-Fi UDP receiver with `HELLO`/`ACK_HOST` discovery | Experimental (blocked by AP client isolation on guest SSIDs) |
| `firmware/esp32_csi_tx/esp32_csi_tx.ino` | Standalone ESP32 SoftAP beacon transmitter (`WIFI_FENCE_TX_BEACON`) | Legacy TX (replaced by TP-Link router) |
| `rpi/rpi_csi_forwarder.py`, `rpi/rpi_tx_beacon.py`, `rpi/README.md` | Optional Raspberry Pi (Nexmon CSI) UDP ingestion tools | Alternative hardware platform |

### Flashing `esp32_csi_relay` (Arduino IDE 2.x — Windows & Linux)

1. Install **Arduino IDE 2.x**.
2. Go to **File → Preferences → Additional Boards Manager URLs** and add:
   ```text
   https://espressif.github.io/arduino-esp32/package_esp32_index.json
   ```
3. Open **Boards Manager**, search for **`esp32`** by Espressif Systems, and install **v3.x** (tested on **3.3.11**).
   > **Note on ESP-IDF v5 / Arduino-ESP32 v3 API**: `onEspNowRecv` uses the v3 signature `const esp_now_recv_info_t *esp_now_info`. If compiling on older Arduino-ESP32 v2.x, update that first parameter to `const uint8_t *mac_addr`.
4. Open `firmware/esp32_csi_relay/esp32_csi_relay.ino`.
5. Select **Board**: `ESP32 Dev Module` (or your specific ESP32/S3/C3 variant).
6. Select the **Port** (`COMx` on Windows, `/dev/ttyUSB0` on Linux).
7. Click **Upload** for `RX2`, then swap USB cables and click **Upload** for `RX1`.

### Flashing with `arduino-cli` (Windows PowerShell & Linux)

```bash
# One-time setup:
arduino-cli config add board_manager.additional_urls https://espressif.github.io/arduino-esp32/package_esp32_index.json
arduino-cli core update-index
arduino-cli core install esp32:esp32

# Compile & upload (replace <PORT> with COM3 on Windows or /dev/ttyUSB0 on Linux):
arduino-cli compile --fqbn esp32:esp32:esp32 firmware/esp32_csi_relay
arduino-cli upload -p <PORT> --fqbn esp32:esp32:esp32 firmware/esp32_csi_relay
```

### Dual-Stream Serial Verification Script (Windows & Linux)

With the TP-Link router powered, `RX2` powered via USB power bank, and `RX1` plugged into your laptop (backend **stopped** so the serial port is free), run this quick check to confirm both `RX1` and wireless `RX2` frames arrive over `RX1`'s single USB port:

```bash
# Linux:   python3 verify_serial.py (or inline below)
# Windows: python -c "..." (replace PORT with COM3)
python -c "
import serial, time
PORT = '/dev/ttyUSB0'  # Windows: e.g. 'COM3'
ser = serial.Serial(PORT, 921600, timeout=0.5)
try:
    ser.dtr = False; ser.rts = True; time.sleep(0.1); ser.rts = False
    t0 = time.time(); rx1 = rx2 = 0
    while time.time() - t0 < 6.5:
        line = ser.readline().decode('utf-8', errors='replace').strip()
        if line.startswith('CSI_DATA,RX1,'): rx1 += 1
        elif line.startswith('CSI_DATA,RX2,'): rx2 += 1
        elif line and not line.startswith('CSI_DATA'): print('INFO:', line)
    print(f'RESULT -> RX1 frames: {rx1} | RX2 wireless frames: {rx2}')
finally:
    ser.close()
"
```

**Expected output**:
- Boot lines showing `[LOCKED] Target Router: 'Udgatalab2.4' | BSSID: E8:48:B8:5A:69:A3 | Channel: 10`
- `[ESPNOW] Ready as RX1 USB Gateway (listening for RX2).`
- Both `RX1` (>50 frames, typically ~200 in 6.5 s) and `RX2` (>0 frames, typically ~80–150 in 6.5 s) streaming cleanly.

---

## 6. Signal Processing & Hybrid Detection Pipeline

Each receiver node (`RX1`, `RX2`, …) runs through its own isolated `SectorPipeline`:

1. **`engine/csi_parser.py` — Multi-Format CSI Parser**
   - Parses ESP32 CSV (`CSI_DATA,<node_id>,...`), JSON (`{"node_id": ..., "esp32_iq": 1, "csi": [...]}`), generic bracketed CSV, and Raspberry Pi Nexmon binary packets.
   - Extracts `node_id` (`RX1`, `RX2`, …) from `parts[1]` (CSV) or JSON field.
   - `_decode_esp32_iq_ints()` normalizes raw `[imag, real]` pairs to 64 subcarriers, strips hardware `first_word` `[14, -32]`, and linearly interpolates guard/DC null subcarriers.

2. **`engine/preprocessor.py` — Conditioning & Noise Removal**
   - **AGC De-biasing**: L2-energy normalization with jump rejection (`>12%` step) plus median-filtered RSSI compensation to strip discrete receiver gain jumps.
   - **Phase Sanitization**: Unwraps phase across subcarriers and subtracts an SNR-weighted linear least-squares fit (removes CFO/SFO slope and intercept without letting deep multipath nulls skew the fit).
   - **Hampel Filter**: 7-frame sliding window using Median Absolute Deviation (`3.0 × 1.4826 × MAD`) to eliminate isolated impulse spikes.
   - **4th-Order Butterworth Bandpass (`0.5–12.0 Hz`)**: Retains human motion/gait dynamics while rejecting static DC drift and high-frequency RF noise. Initialized with `scipy.signal.lfilter_zi` to prevent startup transients.

3. **`engine/feature_extractor.py` — Dual-Branch Feature Extraction (Hybrid Mode)**
   - **Dynamic Motion Branch (`dynamic_score`)**:
     - Online SVD/PCA (`window_size=60`, updated every 3 frames) with eigenvector sign-continuity alignment → `moving_var` of `PC0`.
     - SNR-weighted phase difference variance with **global phasor dereferencing** (removes frame-to-frame PLL jumps; rejects unphysical `>0.15 rad²` jumps; gated by `moving_var`).
     - STFT micro-Doppler energy in `[0.8 Hz, 8.0 Hz]` over the `PC0` trajectory.
     - Dynamic spatial cosine decorrelation (`1 - cosine_similarity`) against a slowly adapting reference amplitude profile.
   - **Frozen-Baseline Static Presence / Loitering Branch (`static_presence_score`)**:
     - During empty-beam calibration (`start_baseline_capture()` → `finish_baseline_capture()`), collects and freezes the settled median unit amplitude profile (`_frozen_amp_profile`), 90th-percentile correlation floor (`_frozen_corr_floor`), median RSSI (`_frozen_rssi`), and RSSI MAD spread (`_frozen_rssi_spread`).
     - At runtime, compares the 25-frame smoothed unit profile and median RSSI against the frozen reference: detects a completely motionless person shadowing/distorting the beam even when dynamic variance returns to zero.
   - **Score Fusion & Mode Label**:
     - `comp_score = max(dynamic_score, static_presence_score) + 0.25 * min(dynamic_score, static_presence_score)`
     - Emits `detection_mode`: `"NONE"`, `"MOTION"`, `"STATIC_PRESENCE"`, or `"HYBRID"`.

4. **`engine/detector.py` — Adaptive CA-CFAR & 4-State Hysteresis FSM**
   - **Calibration**: Default `10 s` empty-beam calibration (`Recalibrate` button; `5 s` auto-calibration on switching to `serial`/`udp` mode). Sets median/MAD noise baseline and locks the frozen static reference.
   - **CA-CFAR Thresholding**: `guard_cells=15`, `training_cells=40`, `threshold_factor=2.8` (tunable via UI sensitivity slider `0.2x–2.5x`). Freezes quiescent noise statistics during active perturbation to prevent **target self-masking**.
   - **Bounded Hysteresis Counters**: `_consecutive_over_threshold` capped at `max(breach_window + 5, 25)` and `_perturbation_energy` capped at `10.0` so recovery stays fast after sustained breaches.
   - **Static Hold Logic**: Normal dynamic motion has a 15 s max-hold timeout to prevent stuck alarms; if `static_presence_score >= cfar_thresh * 0.85`, `static_held = True` bypasses that timeout so a loitering person stays flagged until they exit.
   - **States**: `IDLE` → `PERTURBATION` → `BREACH_CONFIRMED` → `COOLDOWN` → `IDLE`.

5. **`server/manager.py` & `engine/alarm_manager.py`**
   - Runs non-blocking async ingestion for `simulator`, `serial`, and `udp`.
   - Includes a **6 s serial stall watchdog** (closes & re-opens stalled USB ports) and router-loss watchdogs inside firmware (`6 s` on `RX1`, `15 s` on `RX2`).
   - Broadcasts throttled `30 FPS` WebSocket telemetry to all connected browser clients.
   - Logs every resolved `BreachEvent` (event ID, ISO timestamp, duration, peak score, confidence, node + localized zone) to `logs/breach_audit_log.csv`.

---

## 7. Experiments & Testing Playbook

Follow these structured experiments to validate the system, reproduce prior results, and collect clean data.

### Experiment 1: Physics Simulator & 3D Studio Bench Test (No Hardware)
1. Start the server in simulator mode:
   ```bash
   python main.py --mode simulator   # Windows
   python3 main.py --mode simulator  # Linux
   ```
2. Open `http://localhost:8000`.
3. Click each trigger button and verify expected behavior:
   - **`🚶 Walk (1.2 m/s)`**: Transitions `IDLE → PERTURBATION → BREACH_CONFIRMED`, triggers siren, logs CSV event.
   - **`🏃 Run (3.2 m/s)`**: Sharp spike on Tripwire Oscilloscope, transitions to `BREACH_CONFIRMED`, recovers via `COOLDOWN → IDLE`.
   - **`🥷 Stealth Crawl (0.5 m/s)`**: Lower peak, sustained duration, confirmed as breach.
   - **`⚡ RF Glitch`**: Brief spike rejected without triggering `BREACH_CONFIRMED`.
4. Test the **3D Tactical Island Perimeter Studio** (`Standard`, `Night Vision`, `FLIR Thermal`) and carrier frequency selector (`2.4 GHz` vs `5.0 GHz` Fresnel radius update).

### Experiment 2: Live Link Setup & Dynamic Crossing Test
1. Power the **TP-Link router** (`Udgatalab2.4`).
2. Power **`RX2`** via a 5 V USB power bank (confirm power bank does not auto-sleep—check if LEDs stay lit).
3. Plug **`RX1`** into your laptop via USB and place antennas **~1.0–1.5 m above the floor** with clear line-of-sight to the router (recommended 2–10 m link span).
4. Start the backend: `python main.py --mode serial` (Windows) or `python3 main.py --mode serial` (Linux).
5. Open `http://localhost:8000` (hard-refresh `Ctrl + Shift + R` after updates).
6. Confirm both `RX1` and `RX2` cards show **ONLINE**, Channel `10`, and steady FPS (`RX1` ~60–90 FPS, `RX2` ~25–60 FPS).
7. **Step completely clear of both beams** and click **`🎯 Recalibrate`**. Wait for the full `10 s` countdown to finish.
8. Verify steady `IDLE` state for 30 s with zero false alarms.
9. Walk briskly across the `Router ↔ RX1` beam, pause 5 s, then cross the `Router ↔ RX2` beam. Export the audit trail via **`📥 Export CSV`**.

### Experiment 3: Hybrid Static Presence / Loitering Test
1. With the area clear, run a fresh `10 s` **`🎯 Recalibrate`**.
2. Walk into one beam and **stop completely still** for **25 seconds**.
   - **Expected**: Initial motion triggers `MOTION` / `HYBRID`, then settles into `STATIC_PRESENCE` as dynamic motion drops. Because `static_held` bypasses the 15 s max-hold timeout, `BREACH_CONFIRMED` **remains active** past 15 s.
3. Step completely out of the beam and wait 3–5 s.
   - **Expected**: Clean recovery through `COOLDOWN` back to `IDLE`.

### Experiment 4: Dual-Receiver 3D Spatial Localization

Test both supported topologies by toggling the buttons on the dashboard (or via `POST /api/topology`). Always click **`🎯 Recalibrate`** after moving any node or router.

#### Topology A: `Opposite (-x | 0 | +x)`
```text
[ RX1 (-x) ] <-------- Left Wing -------- [ Router (0) ] -------- Right Wing --------> [ RX2 (+x) ]
```

| `RX1` State | `RX2` State | Expected `LOCALIZED ZONE` |
| :--- | :--- | :--- |
| `IDLE` | `IDLE` | `PERIMETER SECURE` |
| `BREACH` / `PERTURB` | `IDLE` | `LEFT WING (-x to 0)` |
| `IDLE` | `BREACH` / `PERTURB` | `RIGHT WING (0 to +x)` |
| `BREACH` / `PERTURB` | `BREACH` / `PERTURB` | `CENTER / BOTH WINGS (-x & +x)` |

#### Topology B: `Collinear (0 → +x → x+n)`
```text
[ Router (0) ] -------- Near Zone --------> [ RX1 (+x) ] -------- Far Zone --------> [ RX2 (+x+n) ]
```

| `RX1` State | `RX2` State | Expected `LOCALIZED ZONE` |
| :--- | :--- | :--- |
| `IDLE` | `IDLE` | `PERIMETER SECURE` |
| `BREACH` / `PERTURB` | `BREACH` / `PERTURB` | `NEAR ZONE (0 to +x)` |
| `IDLE` | `BREACH` / `PERTURB` | `FAR ZONE (+x to +(x+n))` |
| `BREACH` / `PERTURB` | `IDLE` | `NEAR NODE (+x)` |

### Experiment Best Practices
- **Recalibrate after any geometry change**: Even shifting an ESP32 by 10 cm or opening/closing a heavy door changes the multipath baseline and invalidates the frozen static profile.
- **Record sensitivity & threshold**: When documenting trials, always export `logs/breach_audit_log.csv` and note link distance, antenna height, topology mode, and sensitivity slider multiplier (`0.2x–2.5x`).
- **Keep `RX1` and `RX2` orientation consistent** across repeated runs (ESP32 PCB trace antennas are slightly directional).

---

## 8. Automated Test Suite, REST API & WebSocket Reference

### Running Automated Tests

**Windows (PowerShell):**
```powershell
.\.venv\Scripts\Activate.ps1
$env:PYTHONPATH="."; pytest -v tests/
```

**Linux / macOS:**
```bash
source .venv/bin/activate
PYTHONPATH=. pytest -v tests/
```

The test suite (`31` tests across 5 files) verifies:
- `tests/test_signal_processing.py`: JSON/ESP32-CSV/Nexmon-binary parsing, phase sanitization, PCA/feature extraction, detector breach trigger, simulator walkthrough.
- `tests/test_detector.py`: Zero false alarms over 2,000 static frames, walk/run/crawl recall, RF glitch rejection, hybrid static presence detection & recovery.
- `tests/test_multi_node.py`: `node_id` & `esp32_iq` `first_word` stripping, Opposite & Collinear localization truth tables, `/api/topology`, UDP `HELLO`/`ACK_HOST` discovery, cross-platform Windows COM port resolution, and CLI env overrides.
- `tests/test_island_physics.py`: 3D Island Physics Engine & REST endpoints.
- `tests/test_api.py`: Core FastAPI REST endpoints.

### REST API Endpoints (`http://localhost:8000`)

| Method | Endpoint | Body / Params | Purpose |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/status` | — | Aggregate state, FPS, source mode, topology, localized zone, and per-node `nodes` dict. |
| `POST` | `/api/mode` | `{"mode": "simulator" \| "serial" \| "udp"}` | Switch data source (auto-starts 5 s calibration on `serial`/`udp`). |
| `POST` | `/api/topology` | `{"topology": "opposite" \| "collinear"}` | Switch 3D multi-receiver localization topology. |
| `POST` | `/api/calibrate` | — | Start 10 s empty-beam ambient + frozen static baseline calibration across all nodes. |
| `POST` | `/api/sensitivity` | `{"sensitivity": 0.2..2.5}` | Update CFAR sensitivity multiplier across all sectors (clamped `0.1–5.0` in detector). |
| `POST` | `/api/trigger_simulation` | `{"mode": "walk" \| "run" \| "crawl" \| "glitch"}` | Trigger simulated fence penetration. |
| `GET` | `/api/events` | `?limit=50` | Fetch recent forensic breach events. |
| `POST` | `/api/events/clear` | — | Clear in-memory event list. |
| `GET` | `/api/export_logs` | — | Download `wifi_fencing_breach_audit_log.csv`. |
| `GET/POST` | `/api/island/config` | `island_radius`, `terrain_elevation`, `fog_density`, `rain_intensity` | Read/update 3D Island Studio parameters. |
| `POST` | `/api/island/node` | `node_id`, `x`, `y`, `z`, `freq_ghz` | Update 3D node position and frequency. |
| `POST` | `/api/island/intruder` | `mode`, `speed`, `start_x/y/z`, `target_x/y/z` | Launch custom 3D intruder trajectory. |

### WebSocket Telemetry (`ws://localhost:8000/ws/telemetry`)
Streams JSON at ~`30 FPS`:
```json
{
  "type": "telemetry",
  "timestamp": 1772300000.123,
  "node_id": "RX1",
  "state": "IDLE",
  "score": 0.284,
  "threshold": 0.7465,
  "rssi": -47.0,
  "noise_floor": -95.0,
  "channel": 10,
  "pc0_val": 0.012,
  "moving_var": 0.0021,
  "phase_var": 0.0014,
  "doppler_e": 0.0005,
  "fps": 114.8,
  "subcarriers": [ "...64 amplitudes..." ],
  "phases": [ "...64 sanitized phases..." ],
  "static_score": 0.0,
  "detection_mode": "NONE",
  "topology": "opposite",
  "localized_zone": "PERIMETER SECURE",
  "nodes": { "RX1": { "online": true }, "RX2": { "online": true } },
  "total_breaches": 0,
  "is_calibrating": false,
  "calibration_remaining_s": 0.0
}
```

---

## 9. Troubleshooting & Common Pitfalls

| Symptom | Likely Cause | Fix |
| :--- | :--- | :--- |
| **No `COMx` (Windows) or `/dev/ttyUSB0` (Linux)** | Missing driver, charge-only USB cable, or missing permissions | Install CP210x/CH340 driver (Windows), add user to `dialout`/`uucp` and re-login (Linux), disable `brltty` (Ubuntu), and swap to a data-capable USB cable. |
| **`Failed to open serial port` / Access Denied** | Arduino Serial Monitor or another Python process holds the port | Close Serial Monitor / any running `main.py` instance before launching or running diagnostics. |
| **`RX1` online, `RX2` offline (`0` frames)** | `RX2` power bank auto-slept, `RX2` locked onto a different channel, or `RX1_MAC`/`RX2_MAC` mismatch | Check `RX2` LEDs; use a power bank with low-current/trickle mode or USB wall adapter; verify both boards have `TARGET_SSID "Udgatalab2.4"` pinned and correct MACs. |
| **Board locks onto a phone hotspot instead of router** | Empty `TARGET_SSID` or stronger nearby AP | Confirm `#define TARGET_SSID "Udgatalab2.4"` is set in `esp32_csi_relay.ino` and re-flash both boards. |
| **Stuck `STATIC_PRESENCE` / false alarms after moving gear** | Stale frozen baseline | Keep both beams clear and click **`🎯 Recalibrate`** (`10 s`). |
| **False triggers from background RF noise / people nearby** | Sensitivity set too high | Lower the dashboard sensitivity slider (e.g., `0.7x–0.9x`) or tune `detection.cfar.threshold_factor` / `detection.state_machine.min_breach_energy` in `config.yaml`. |
| **UDP mode (`esp32_csi_udp_rx`) receives 0 packets** | Router Guest Network AP client isolation | Use the primary **ESP-NOW relay (`esp32_csi_relay` + `--mode serial`)** instead, or connect to a non-isolated LAN SSID. |
| **Dashboard shows stale UI after `git pull`** | Browser cache | Hard-refresh: **`Ctrl + Shift + R`** (Windows/Linux) or **`Cmd + Shift + R`** (macOS). |

---

## 10. Suggested Next Engineering Tasks

1. **Multi-Node Scalability (`RX3`, `RX4`, …)**: Extend the `espnow_csi_pkt_t` relay (`node_num`) and `compute_localized_zone()` for 3+ receiver perimeter rings or L-shaped zones.
2. **Dataset Capture & Offline Replay**: Add a lightweight CSI recorder (`logs/raw_csi_*.jsonl`) and playback mode so thresholds, filters, and ML classifiers can be benchmarked deterministically across saved captures.
3. **Human vs. Non-Human Classification**: Train a lightweight classifier (e.g., SVM / Random Forest / 1D-CNN) on Doppler spectrogram slices and subcarrier correlation profiles to reduce nuisance triggers.
4. **Power-Bank Keep-Alive for `RX2`**: If running `RX2` long-term on consumer power banks, add an optional periodic load pulse or power it via a low-current-compatible supply.
5. **External Alert Integration**: Hook `AlarmManager.subscribe()` to send webhooks, Telegram/Slack notifications, or GPIO buzzer triggers on `BREACH_CONFIRMED`.
6. **Hardware Enclosure & Directional Antennas**: Test external IPEX/U.FL 2.4 GHz dipole or Yagi antennas on ESP32-S3/DevKit boards to increase link range and improve SNR stability.
