# Wi-Fi Fencing - ESP32 Firmware Guide

This directory contains the Arduino/ESP-IDF firmware sketches for the Wi-Fi Fencing nodes.

## Firmware Sketches

| Sketch | Role | Status |
| :--- | :--- | :--- |
| [`esp32_csi_relay/esp32_csi_relay.ino`](./esp32_csi_relay/esp32_csi_relay.ino) | **Universal Auto-Role ESP-NOW Wireless Relay + USB Gateway (`RX1` + `RX2`)** | **PRIMARY (Recommended)** |
| [`esp32_csi_rx/esp32_csi_rx.ino`](./esp32_csi_rx/esp32_csi_rx.ino) | Single-receiver Router → ESP32 USB serial sniffer (`100 Hz` trigger) | Single-node fallback |
| [`esp32_csi_udp_rx/esp32_csi_udp_rx.ino`](./esp32_csi_udp_rx/esp32_csi_udp_rx.ino) | Multi-node Wi-Fi UDP receiver (`HELLO`/`ACK_HOST` discovery) | Experimental (blocked by AP client isolation on guest SSIDs) |
| [`esp32_csi_tx/esp32_csi_tx.ino`](./esp32_csi_tx/esp32_csi_tx.ino) | Standalone ESP32 SoftAP beacon transmitter (`WIFI_FENCE_TX_BEACON`) | Legacy TX (replaced by TP-Link router) |

## Hardware Support
- **Standard ESP32** (ESP-WROOM-32, NodeMCU-32S, ESP32 DevKit V1)
- **ESP32-S3** (ESP32-S3-DevKitC-1, Seeed Studio XIAO ESP32S3)
- **ESP32-C3** (Seeed Studio XIAO ESP32C3, ESP32-C3-DevKitM-1)

---

## Flashing Instructions (Arduino IDE 2.x — Windows & Linux)

### 1. Requirements & Board Setup
1. Install **Arduino IDE** (v2.0+ recommended).
2. Add ESP32 board support in Arduino IDE:
   - Go to `File` → `Preferences` (or `Settings`) → `Additional Board Manager URLs` → add:
     `https://espressif.github.io/arduino-esp32/package_esp32_index.json`
   - Open `Board Manager`, search for `esp32` by Espressif Systems and install **v3.x** (tested on **3.3.11**).

### 2. Primary Setup: Flashing Dual-Receiver `esp32_csi_relay`
Flash the **exact same sketch** to both boards (`RX1` and `RX2` auto-select their roles from their MAC addresses):
1. Open [`esp32_csi_relay/esp32_csi_relay.ino`](./esp32_csi_relay/esp32_csi_relay.ino).
2. Verify `TARGET_SSID`, `RX1_MAC`, and `RX2_MAC` match your router and boards.
3. Select your board (`ESP32 Dev Module` or matching variant) and port (`COMx` on Windows, `/dev/ttyUSBx` on Linux, `/dev/cu.usbserial-xxx` on macOS).
4. Upload to `RX2`, then swap USB cables and upload to `RX1`.
5. Power `RX2` via a 5 V USB power bank and leave `RX1` plugged into your laptop USB. Both `CSI_DATA,RX1,...` and `CSI_DATA,RX2,...` stream over `RX1`'s single USB port at **921600 baud**.

*(For full verification scripts and troubleshooting on Windows/Linux, see [`../HANDOVER.md`](../HANDOVER.md).)*

### 3. Legacy Single-Node Setup (`esp32_csi_tx` + `esp32_csi_rx`)
- **Node 1 (TX)**: Open [`esp32_csi_tx/esp32_csi_tx.ino`](./esp32_csi_tx/esp32_csi_tx.ino), upload, and verify at **115200 baud**:
  ```text
  [TX] Wi-Fi Beacon Active. SSID: WIFI_FENCE_TX_BEACON
  [TX] Emitting continuous multi-path RF beam...
  ```
- **Node 2 (RX)**: Open [`esp32_csi_rx/esp32_csi_rx.ino`](./esp32_csi_rx/esp32_csi_rx.ino), upload, and verify incoming `CSI_DATA,...` frames at **921600 baud**.

---

## Physical Deployment Topology

Place the transmitter and receivers so each link spans the monitored corridor, doorway, or boundary:

```text
Opposite (-x | 0 | +x):
[ RX1 (-x) ] <-------- Left Wing -------- [ Router (0) ] -------- Right Wing --------> [ RX2 (+x) ]

Collinear (0 -> +x -> x+n):
[ Router (0) ] -------- Near Zone --------> [ RX1 (+x) ] -------- Far Zone --------> [ RX2 (+x+n) ]
```

- **Recommended Distance**: 2 to 10 meters per link.
- **Antenna Height**: ~1.0 to 1.5 meters from the floor (waist/chest height for strong human cross-section reflection).
