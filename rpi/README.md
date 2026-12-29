# Raspberry Pi Nexmon CSI Deployment Guide

This guide provides step-by-step instructions to set up **Nexmon CSI** on a **Raspberry Pi (Pi 3B+, Pi 4B, or Pi 5)** to capture high-rate Channel State Information (CSI) for the **Wi-Fi Fencing Perimeter Defense System**.

---

## 1. System Architecture on Raspberry Pi

```
+--------------------------+                         +-----------------------------+
|    Raspberry Pi (TX)     |                         |      Raspberry Pi (RX)      |
|    or Wi-Fi Access Point |    2.4 GHz / 5 GHz      |      with Nexmon CSI        |
|  (100 Hz Packet Beacon)  | ~~~~~~~~~~~~~~~~~~~~~~~ |   (Sniffer & Threat Engine) |
+--------------------------+       Virtual Fence     +-----------------------------+
                                                             |
                                                             | UDP Stream (Port 5555)
                                                             v
                                                     +-----------------------------+
                                                     | Tactical Defense Dashboard  |
                                                     |    (FastAPI + WebSockets)   |
                                                     +-----------------------------+
```

---

## 2. Installing Nexmon CSI on Raspberry Pi (RX Node)

### **Supported Hardware:**
* **Raspberry Pi 3B+ / 4B** (Broadcom BCM43455 Wi-Fi chip)
* **Raspberry Pi 3B** (Broadcom BCM43438 Wi-Fi chip)
* **Raspberry Pi 5** (Modern kernel CSI patch via `Makefile.rpi` / Nexmon discussion [#395](https://github.com/seemoo-lab/nexmon_csi/discussions/395))

---

### **Step A: Build Prerequisites on Raspberry Pi OS (32-bit/64-bit)**
```bash
sudo apt update
sudo apt install -y git build-essential raspberrypi-kernel-headers libgmp3-dev gawk qpdf bison flex
```

### **Step B: Clone and Compile Nexmon CSI**
```bash
cd ~
git clone https://github.com/seemoo-lab/nexmon.git
cd nexmon
source setup_env.sh
make

cd patches/bcm43455c0/7_45_189/nexmon_csi/
make
make install-firmware
```

*(For Raspberry Pi 5 or modern 6.x kernels, use `Makefile.rpi` as documented in discussion #395)*:
```bash
make -f Makefile.rpi
sudo make -f Makefile.rpi install-firmware
```

---

### **Step C: Configure Nexmon Chanspec and Channel Parameters**
Nexmon uses `nexutil` to configure the target channel, bandwidth, and subcarriers:

```bash
# 1. Generate chanspec for 2.4 GHz Channel 6 (20 MHz BW):
# Or 5 GHz Channel 36 / 44 / 157 (40 MHz / 80 MHz BW for 128 / 256 subcarriers)
nexutil -k -c 6/20

# 2. Configure CSI Extraction parameters (IP payload mode or raw frame extraction):
nexutil -k -m 1
```

---

## 3. Running the Virtual Fence Pipeline

### **Option 1: Running the Complete System Directly on the Raspberry Pi**
You can run the entire FastAPI backend, DSP engine, and Tactical Dashboard directly on the Raspberry Pi:

```bash
cd ~/WiFi\ Fencing
source .venv/bin/activate
python3 main.py --mode udp --port 8000
```
Open **`http://<RPI_IP_ADDRESS>:8000`** on your laptop browser to view the live mission control dashboard!

---

### **Option 2: Forwarding CSI from Raspberry Pi to a Mission Control Laptop**
If you want the Raspberry Pi to act as a headless edge sensor and stream CSI over Wi-Fi/Ethernet to your main computer:

**On the Raspberry Pi (RX):**
```bash
python3 rpi/rpi_csi_forwarder.py --listen-port 5500 --target-host <LAPTOP_IP> --target-port 5555
```

**On your Laptop:**
```bash
python3 main.py --mode udp --port 8000
```

---

## 4. Running the Transmitter (TX Node)

The virtual fence requires periodic packet transmission from the opposite side of the perimeter.

### **Method 1: Using Another Raspberry Pi / Linux Device**
Run our automated 100 Hz beacon transmitter:
```bash
python3 rpi/rpi_tx_beacon.py --target-ip <RX_RPI_IP> --port 5555 --rate 100.0
```

### **Method 2: Using High-Rate Ping Stream (`ping -f`)**
```bash
# Flood ping at 100 Hz interval (10 ms)
sudo ping -i 0.01 <RX_RPI_IP>
```

---

## 5. Verification & Troubleshooting

1. **Verify Nexmon CSI Stream**:
   To inspect raw incoming UDP packets on the Pi:
   ```bash
   sudo tcpdump -i wlan0 -nn -s 0 -X udp port 5500
   ```
2. **Subcarrier Channels**:
   - `6/20`: 2.4 GHz Channel 6 (64 subcarriers).
   - `36/40`: 5 GHz Channel 36 (128 subcarriers - higher spatial resolution).
   - `157/80`: 5 GHz Channel 157 (256 subcarriers - military-grade micro-Doppler sensitivity).
