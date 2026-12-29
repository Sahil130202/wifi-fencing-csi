# DRDO Wi-Fi Fencing: CSI Perimeter Defense & Intrusion Detection System

A defense-grade, device-free **Wi-Fi Fencing (Virtual Tripwire)** surveillance system. By utilizing 802.11n OFDM **Channel State Information (CSI)** across 64 orthogonal subcarriers, the system detects unauthorized personnel breaching a physical boundary or perimeter without requiring optical line-of-sight, cameras, or worn beacons.

> **New to this project? Start here → [`HANDOVER.md`](./HANDOVER.md)** for the full Windows & Linux handover guide (dual-receiver ESP-NOW relay architecture, hardware inventory, flashing instructions, experiments playbook, API reference, and troubleshooting).

```
+----------------+                                          +----------------+
|  TX Node (AP)  | ~ ~ ~ ~ ~ ~ ~ ~ ~ ~ ~ ~ ~ ~ ~ ~ ~ ~ ~ ~ >|  RX Node (STA) |
| (Broadcasting) |     \       Fresnel Zone      /          | (CSI Sniffing) |
+----------------+      \                       /           +-------+--------+
                         \    [ TRESPASSER ]   /                    |
                          \         🚶        /                     | Serial / UDP / WiFi
                           ~~~~~~~~~~~~~~~~~~~                      v
                                                          +--------------------+
                                                          | Processing Engine  |
                                                          | - Phase Sanitize   |
                                                          | - AGC De-biasing   |
                                                          | - PCA / Bandpass   |
                                                          | - CFAR / Doppler   |
                                                          +---------+----------+
                                                                    |
                                                  +-----------------+-----------------+
                                                  |                                   |
                                                  v                                   v
                                       +--------------------+              +--------------------+
                                       | Real-Time Dashboard|              | Alarm / Buzzing    |
                                       | - Heatmap & Status |              | - Audio & Hardware |
                                       | - Breach Logging   |              | - Alert Dispatch   |
                                       +--------------------+              +--------------------+
```

---

## Key Features

1. **Defense-Grade Signal Processing Pipeline**:
   - **RF AGC De-biasing**: Removes receiver automatic gain control step artifacts.
   - **Phase Sanitization**: Unwraps subcarrier phases and eliminates Carrier Frequency Offset (CFO) and Sampling Frequency Offset (SFO) using linear regression detrending.
   - **Gait Bandpass Filtering**: 4th-order Butterworth bandpass (0.5 Hz – 12.0 Hz) targeting human movement dynamics while rejecting DC drift and RF noise.
   - **PCA Dimensionality Reduction**: Projects correlated multi-carrier variations onto the first principal component (PC0) to isolate dominant disturbance energy.

2. **Adaptive CFAR (Constant False Alarm Rate) Threat Detection**:
   - Dynamic thresholding that continuously tracks slow ambient noise fluctuations (thermal drift, foliage vibration).
   - Multi-stage Hysteresis State Machine (`IDLE` $\to$ `PERTURBATION` $\to$ `BREACH_CONFIRMED` $\to$ `COOLDOWN`) with sub-100 ms response time.

3. **Multi-Source Ingestion**:
   - **High-Fidelity Physics Simulator**: Real-time 802.11 multi-path and Fresnel zone human crossing emulator.
   - **ESP32 USB-UART Stream**: 921600 baud serial connection parsing official Espressif `CSI_DATA` CSV frames.
   - **UDP Socket Ingestion**: Direct packet ingest for Raspberry Pi / Nexmon CSI anchors.

4. **Tactical Mission Control Dashboard**:
   - Real-time **Tripwire Oscilloscope** (Composite Perturbation Score vs. Dynamic CFAR Threshold).
   - High-resolution **64-Subcarrier Waterfall Spectrogram** (time vs. frequency).
   - Live **Subcarrier Multipath Profile** bar analyzer.
   - Tactical Web Audio API **Siren / Buzzer** with pitch warble modulation.
   - **Forensic Audit Log** with timestamped breach duration, confidence score, and CSV export.

---

## Quick Start Guide

### 1. Installation
Ensure **Python 3.10+** is installed:

**Windows (PowerShell):**
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

**Linux / macOS:**
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. Launching Mission Control Dashboard
Run the system with the built-in physics simulator:

```bash
python main.py --mode simulator   # Windows
python3 main.py --mode simulator  # Linux / macOS
```

Open your browser and navigate to:
👉 **`http://localhost:8000`**

- Click **"🚶 Walk"**, **"🏃 Run"**, or **"🥷 Stealth Crawl"** on the dashboard to test the real-time detection, trigger the siren buzzer, and record forensic audit logs!

---

## Hardware Deployment

### Option A: Raspberry Pi (Nexmon CSI) Setup
For complete build instructions, kernel patch setup (Pi 3B+, 4B, Pi 5), and chanspec tuning, see the [Raspberry Pi Deployment Guide](./rpi/README.md).

1. **On the RX Raspberry Pi (Running Nexmon CSI)**:
   Run the system directly on the Pi (or forward to your laptop):
   ```bash
   python3 main.py --mode udp --udp-port 5555 --port 8000
   ```
2. **On the TX Node (Transmitter)**:
   Transmit high-rate beacons (100 Hz):
   ```bash
   python3 rpi/rpi_tx_beacon.py --target-ip <RX_RPI_IP> --port 5555 --rate 100.0
   ```

---

### Option B: Dual-Receiver ESP32 Hardware Setup (Recommended — ESP-NOW Relay)

Uses one commercial 2.4 GHz router as the RF transmitter and two ESP32 receivers running [`firmware/esp32_csi_relay/esp32_csi_relay.ino`](./firmware/esp32_csi_relay/esp32_csi_relay.ino) (`RX1` USB Gateway + `RX2` wireless ESP-NOW remote). See [`firmware/README.md`](./firmware/README.md) and [`HANDOVER.md`](./HANDOVER.md) for flashing and MAC configuration details.

1. Flash [`firmware/esp32_csi_relay/esp32_csi_relay.ino`](./firmware/esp32_csi_relay/esp32_csi_relay.ino) to **both** ESP32 boards.
2. Power the router (`Udgatalab2.4`), power `RX2` via a 5 V USB power bank, and plug `RX1` into your laptop via USB.
3. Launch the backend (serial port is auto-detected across Windows/Linux/macOS, or pass `--serial-port`):
   ```bash
   python main.py --mode serial                             # auto-detect port
   python main.py --mode serial --serial-port COM3          # Windows explicit
   python3 main.py --mode serial --serial-port /dev/ttyUSB0 # Linux explicit
   ```
4. Open **`http://localhost:8000`**, pick **`Opposite`** or **`Collinear`** topology, clear both beams, and click **`🎯 Recalibrate`** (`10 s`).

*(Legacy single-node TX/RX sketches are also available in [`firmware/esp32_csi_tx/esp32_csi_tx.ino`](./firmware/esp32_csi_tx/esp32_csi_tx.ino) and [`firmware/esp32_csi_rx/esp32_csi_rx.ino`](./firmware/esp32_csi_rx/esp32_csi_rx.ino).)*

---

## Running Automated Tests

Run the full benchmark and defense reliability test suite:

```bash
# Windows (PowerShell)
.\.venv\Scripts\Activate.ps1
$env:PYTHONPATH="."; pytest -v tests/

# Linux / macOS
source .venv/bin/activate
PYTHONPATH=. pytest -v tests/
```
All 31 automated tests verify 0 false alarms over 2,000 static frames, 100% detection recall across human walking, running, and stealth crawling, hybrid static presence/loitering detection, transient RF glitch rejection, multi-node localization (`Opposite` / `Collinear`), UDP discovery, cross-platform serial resolution, Nexmon binary decoding, and REST API endpoints.

---

## System Configuration (`config.yaml`)

Edit [`config.yaml`](./config.yaml) to customize:
- `system.sample_rate_hz`: Packet capture rate (default: `100` Hz).
- `system.serial.port`: Serial device (`"auto"`, Windows `"COM3"`, Linux `"/dev/ttyUSB0"`).
- `detection.cfar.threshold_factor`: Detection sensitivity (default: `2.8`).
- `alarm.log_file_path`: Output path for CSV forensic logs (`logs/breach_audit_log.csv`).
