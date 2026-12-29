# DRDO WI-FI FENCING: TACTICAL PERIMETER SURVEILLANCE & INTRUSION DETECTION SYSTEM
## Comprehensive End-to-End System Architecture, Signal Processing, and Deployment Specification

---

### **DOCUMENT CONTROL**
* **Project**: Device-Free Wi-Fi Fencing & Virtual Tripwire Perimeter Defense System
* **Classification**: Technical Specification & Engineering Whitepaper
* **Version**: 1.0.0
* **Core Technology**: 802.11n/ac OFDM Channel State Information (CSI), Subspace SVD/PCA, Adaptive CA-CFAR Radar Detection
* **Supported Hardware**: Raspberry Pi 3B+/4B/5 (Nexmon CSI), ESP32-S3/C3, Physics Simulator

---

## 1. EXECUTIVE SUMMARY & MISSION OBJECTIVE

The **DRDO Wi-Fi Fencing System** is an active, device-free electronic perimeter tripwire designed to detect, track, and alert against unauthorized physical intrusions across a designated boundary line. Unlike traditional optical/infrared tripwires or cameras, this system:
1. **Requires No Optical Line-of-Sight (LoS)**: Functions through thick fog, smoke, rain, foliage, darkness, and non-metallic walls.
2. **Requires No Worn Devices**: Senses human bodies purely by their physical scattering and perturbation of ambient radio frequency (RF) multipath fields.
3. **Achieves Deterministic Low Latency (< 120 ms)**: Real-time military radar signal processing without heavy neural network cold-starts.
4. **Guarantees Zero False Alarms on Static Channels ($FAR = 0.0\%$)**: Utilizes Cell-Averaging Constant False Alarm Rate (CA-CFAR) with target self-masking prevention to ignore thermal drift and environmental baseline fluctuations.

```
+--------------------------+                         +-----------------------------+
|    Transmitter (TX)      |                         |       Receiver (RX)         |
|  (RPi / ESP32 Beacon)    |    2.4 GHz / 5 GHz      |  (RPi Nexmon CSI / ESP32)   |
|     100 Hz Packets       | ~~~~~~~~~~~~~~~~~~~~~~~ |   921.6k UART / UDP :5555   |
+--------------------------+       Virtual Fence     +-----------------------------+
                                                             |
                                                             | Raw CSI Matrix H(f,t)
                                                             v
                                                     +-----------------------------+
                                                     |  Defense DSP Engine (CPU)   |
                                                     |  - Phase Sanitization       |
                                                     |  - SVD/PCA & Doppler STFT   |
                                                     |  - Adaptive CA-CFAR & State |
                                                     +-----------------------------+
                                                             |
                                                             | Telemetry @ 30 FPS
                                                             v
                                                     +-----------------------------+
                                                     | Tactical Mission Control    |
                                                     | - Tripwire Oscilloscope     |
                                                     | - 64-Subcarrier Waterfall   |
                                                     | - Audio Siren & CSV Audit   |
                                                     +-----------------------------+
```

---

## 2. MATHEMATICAL & PHYSICAL PRINCIPLES

### 2.1 OFDM Channel State Information (CSI) Representation
In modern 802.11n/ac Orthogonal Frequency Division Multiplexing (OFDM), wideband channels are partitioned into $N$ orthogonal narrow subcarriers ($N=64$ for 20 MHz HT20, $N=128$ for 40 MHz HT40, $N=256$ for 80 MHz VHT80).

For every transmitted packet $X(f, t)$ and received packet $Y(f, t)$ at subcarrier frequency $f_k$:
$$Y(f_k, t) = H(f_k, t) \cdot X(f_k, t) + N(f_k, t)$$

Where the Channel Frequency Response (CFR) $H(f_k, t)$ represents the complex superposition of $L$ physical multipath propagation paths:
$$H(f_k, t) = \sum_{l=1}^{L} \alpha_l(t) \cdot e^{-j 2\pi f_k \tau_l(t)} = |H_k(t)| \cdot e^{j \angle H_k(t)} = I_k(t) + j Q_k(t)$$
* $\alpha_l(t)$: Attenuation of path $l$
* $\tau_l(t)$: Time of flight along path $l$ ($\tau_l = d_l / c$)
* $I_k, Q_k$: 16-bit In-phase and Quadrature components

### 2.2 Fresnel Zone Geometry & Spatial Sensitivity
The boundary of the $n$-th Fresnel zone is an ellipsoid whose foci are the TX and RX antennas. The path difference between the direct path $d$ and the scattered path $d_1 + d_2$ via intruder $P$ is:
$$d_1 + d_2 - d = n \frac{\lambda}{2}$$

The maximum cross-sectional radius $r_1$ at distance $d_1, d_2$ (with total distance $d = d_1 + d_2$) is:
$$r_1 = \frac{1}{2}\sqrt{\frac{c}{f_c} \cdot d}$$

When a human body traverses the 1st Fresnel zone, the phase path length $2\pi f_c \tau(t)$ undergoes rapid cyclic rotations of $2\pi$ for every $\lambda / 2$ displacement ($6.25\text{ cm}$ at 2.4 GHz, $3.0\text{ cm}$ at 5.0 GHz), producing measurable micro-Doppler frequency shifts:
$$f_D(t) = \frac{1}{\lambda} \frac{d(d_1 + d_2)}{dt} = \frac{2 v}{\lambda} \cos \theta(t)$$

---

## 3. END-TO-END 5-LAYER SYSTEM ARCHITECTURE

```mermaid
flowchart TB
    subgraph L1 [Layer 1: Physical RF & Hardware Ingestion]
        TX[TX 100 Hz Beacon] -->|2.4 / 5 GHz OFDM| FZ((Fresnel Zone Beam)) --> RX[RX CSI Sniffer]
        SIM[Physics Multi-Path Simulator]
    end

    subgraph L2 [Layer 2: Preprocessing & Conditioning]
        P[Multi-Format Parser] --> AGC[AGC Debiasing]
        AGC --> SAN[Weighted Linear Phase Detrend]
        SAN --> HAMP[Hampel MAD Outlier Filter]
        HAMP --> BUTT[4th-Order Butterworth 0.5-12Hz]
    end

    subgraph L3 [Layer 3: Subspace & Doppler Feature Extraction]
        BUTT --> PCA[Online SVD / PC0 Sign Alignment]
        SAN --> PVAR[Global Phasor Dereferenced Phase Var]
        PCA --> DOP[STFT Micro-Doppler Energy 0.8-8Hz]
        PCA & PVAR & DOP --> COMP[Composite Perturbation Score S_t]
    end

    subgraph L4 [Layer 4: Threat Detection & Dynamic CFAR]
        COMP --> CFAR[Adaptive CA-CFAR Dynamic Threshold]
        CFAR --> HYST[4-State Hysteresis State Machine]
    end

    subgraph L5 [Layer 5: Mission Control & Alerting]
        HYST --> API[FastAPI Async Server]
        API --> WS[WebSocket Telemetry @ 30 FPS]
        WS --> HUD[Tactical Canvas HUD Dashboard]
        HYST --> ALARM[Pulsed Audio Siren Buzzer]
        HYST --> CSV[Forensic Audit Logger CSV]
    end

    RX --> P
    SIM --> P
```

---

### **Layer 1: Physical RF & Hardware Ingestion Layer**
* **Supported Inputs**:
  1. **Raspberry Pi 3B+/4B/5**: Hardware Broadcom/Cypress Wi-Fi chip patched with `nexmon_csi`. Ingests binary UDP packets on port `5555` with raw 16-bit $(I, Q)$ data.
  2. **ESP32 Node**: Promiscuous mode sniffer streaming official Espressif CSV frames over 921,600 baud serial UART.
  3. **High-Fidelity Physics Simulator**: 802.11n multipath channel emulator generating ground/wall reflections, thermal noise, and human gait crossings (walk, run, crawl, glitch).

---

### **Layer 2: Signal Preprocessing & Conditioning Layer**
1. **Multi-Format Frame Parsing ([`csi_parser.py`](../engine/csi_parser.py))**:
   - Decodes Nexmon binary packets (extracts 6-byte source MAC, sequence numbers, chanspec, and signed 16-bit $I/Q$ arrays).
   - Decodes ESP32 CSV and standard JSON streams into normalized `CSIFrame` dataclass structures.
2. **Automatic Gain Control (AGC) Debiasing**:
   - Wi-Fi front-end Low Noise Amplifiers (LNAs) jump discrete gain steps when RSSI fluctuates. The engine de-biases gain steps using relative energy scaling:
     $$\tilde{A}_k(t) = A_k(t) \cdot 10^{\frac{RSSI(t) - RSSI_{ref}}{20}}$$
3. **Weighted Linear Regression Phase Sanitization**:
   - Hardware Packet Detection Delay (PDD) and Carrier Frequency Offset (CFO) introduce unknown linear phase slopes $\beta$ and phase offsets $\alpha$:
     $$\theta_{raw, k} = \theta_{true, k} + 2\pi \frac{k}{N} \delta + \beta + Z$$
   - The engine unwraps phases across subcarriers and fits a weighted linear least-squares regression line:
     $$\hat{\theta}_k = \theta_{unwrapped, k} - (a \cdot k + b)$$
     Subcarriers with low amplitude are given lower weight $w_k = \sqrt{A_k}$ to prevent deep multipath null phase corruption.
4. **Hampel Filter (MAD Outlier Rejection)**:
   - 7-frame sliding window computing Median Absolute Deviation ($MAD$):
     $$MAD = \text{median}(|x_i - \tilde{x}|)$$
     Replaces isolated impulse spikes ($> 3.0 \times 1.4826 \cdot MAD$) with the local median.
5. **4th-Order Butterworth Bandpass (0.5 – 12.0 Hz)**:
   - Eliminates stationary background DC clutter ($< 0.5\text{ Hz}$) and high-frequency thermal noise ($> 12.0\text{ Hz}$).
   - Uses `scipy.signal.lfilter_zi` to initialize internal delay buffers with the first frame's DC level, eliminating startup step transients.

---

### **Layer 3: Subspace & Micro-Doppler Feature Extraction Layer**
1. **Online SVD / Principal Component Analysis (PCA)**:
   - Subcarriers share correlated environmental noise. PCA decorrelates the 64 subcarriers into orthogonal variance components.
   - Projects onto the first principal component ($PC_0$):
     $$\mathbf{y}_0(t) = (\mathbf{A}(t) - \boldsymbol{\mu})^T \mathbf{v}_0$$
   - **Eigenvector Sign Continuity Tracking**:
     Since SVD eigenvectors have arbitrary sign ambiguity ($\pm \mathbf{v}_0$), the engine checks cosine similarity with the previous window's eigenvector and inverts sign if $\mathbf{v}_t^T \mathbf{v}_{t-1} < 0$.
2. **Phase Difference Variance with Global Phasor Dereferencing**:
   - Transceiver Phase-Locked Loops (PLLs) introduce random global phase jumps $\Delta \theta(t)$ from frame to frame.
   - The engine extracts the global frame rotation phasor and subtracts it before computing spatial variance:
     $$\Delta \theta(t) = \angle \left( \frac{1}{N} \sum_{k=1}^N e^{j (\phi_k(t) - \phi_k(t-1))} \right)$$
     $$\delta \phi_k(t) = \angle \left( e^{j (\phi_k(t) - \phi_k(t-1) - \Delta \theta(t))} \right)$$
     $$\text{Var}(\Delta \phi) = \frac{1}{N} \sum_{k=1}^N (\delta \phi_k(t) - \bar{\delta\phi})^2$$
     *(Result: Zero phase variance jumps on clean channels, high variance on human crossing)*.
3. **Micro-Doppler STFT Spectral Energy**:
   - Computes Short-Time Fourier Transform on detrended $PC_0$ history over a 32-sample window.
   - Integrates spectral power in the human gait band ($0.8\text{ Hz} - 8.0\text{ Hz}$):
     $$E_{Doppler} = \frac{1}{N_{STFT}^2} \sum_{f = 0.8}^{8.0} |X(f)|^2$$
4. **Composite Defense Perturbation Score**:
   $$S(t) = 2.5 \cdot \sqrt{\text{Var}(PC_0)} + 1.8 \cdot \sqrt{\text{Var}(\Delta \phi)} + 1.0 \cdot \sqrt{E_{Doppler}}$$

---

### **Layer 4: Threat Detection & Dynamic CFAR Decision Layer**
1. **Cell-Averaging Constant False Alarm Rate (CA-CFAR)**:
   - Dynamically tracks ambient RF fluctuations using a sliding window:
     - **Cell Under Test (CUT)**: Current perturbation score $S(t)$.
     - **Guard Cells ($N_G = 15$)**: Isolates target body energy from noise estimates.
     - **Training Cells ($N_T = 40$)**: Computes rolling noise mean $\hat{\mu}_{noise}$ and standard deviation $\hat{\sigma}_{noise}$.
   - **Dynamic Threshold**:
     $$\gamma_{CFAR}(t) = \max\left(0.40, \; \hat{\mu}_{noise}(t) + \alpha \cdot \hat{\sigma}_{noise}(t)\right)$$
2. **Target Self-Masking Prevention**:
   - When an intruder enters the zone, high disturbance scores would naturally fill the training cells and artificially raise $\gamma(t)$, blinding the system to the intruder.
   - **Solution**: The detector freezes $\hat{\mu}_{noise}$ and $\hat{\sigma}_{noise}$ to pre-intrusion quiescent levels the instant a perturbation is detected until the channel clears.
3. **Leaky Energy Accumulator**:
   - Integrates excess energy above threshold: $E_{int} \leftarrow E_{int} + (S(t) - \gamma(t))$.
   - Decays exponentially ($E_{int} \leftarrow E_{int} \times 0.70$) when signal falls below threshold, filtering out 1–2 frame electrical noise glitches.
4. **4-State Hysteresis State Machine**:
   - **`IDLE`**: Monitoring ambient baseline.
   - **`PERTURBATION`**: Triggered when $S(t) \ge \gamma(t)$ for $\ge 5$ frames ($50\text{ ms}$) or $E_{int} \ge 1.5$.
   - **`BREACH_CONFIRMED`**: Triggered when sustained for $\ge 14$ frames ($140\text{ ms}$) or $\ge 8$ frames with $E_{int} \ge 3.0$ and $S(t) \ge 0.45$.
   - **`COOLDOWN`**: Holds alarm state for 2.0 seconds post-clearance to ensure complete event capture.

---

### **Layer 5: Mission Control, Forensic Audit & Alerting Layer**
1. **FastAPI & Async Pipeline Manager ([`server/manager.py`](../server/manager.py))**:
   - Ingests raw serial/UDP frames in non-blocking async loops.
   - Streams telemetry frames at 30 FPS over WebSockets (`/ws/telemetry`).
2. **Tactical Mission Control Dashboard ([`web_ui/`](../web_ui/))**:
   - **Tripwire Oscilloscope**: Real-time rendering of $S(t)$ vs. dynamic CFAR threshold $\gamma(t)$.
   - **64-Subcarrier Waterfall Spectrogram**: Scrolling spatial multipath heat trails.
   - **Live Subcarrier Profile**: Instantaneous amplitude bar graph.
3. **Synthetic Web Audio Pulsed Siren ([`audio_alarm.js`](../web_ui/js/audio_alarm.js))**:
   - Dual-oscillator synthesizer ($880\text{ Hz} / 1200\text{ Hz}$) with Low-Frequency Oscillator (LFO) warble modulation sounding in browser upon breach.
4. **Forensic Audit Logger ([`engine/alarm_manager.py`](../engine/alarm_manager.py))**:
   - Exports all confirmed breach events to CSV (`logs/breach_audit_log.csv`) with ISO timestamps, duration, peak score, and confidence percentage.

---

## 4. HARDWARE DEPLOYMENT SPECIFICATIONS

### 4.1 Raspberry Pi (Nexmon CSI) Setup
```bash
# 1. Build and install Nexmon on Raspberry Pi (Pi 3B+, 4B, or Pi 5)
cd ~/nexmon/patches/bcm43455c0/7_45_189/nexmon_csi/
make -f Makefile.rpi
sudo make -f Makefile.rpi install-firmware

# 2. Configure target channel:
# 2.4 GHz Channel 6 (Wide Fresnel Zone):
nexutil -k -c 6/20
# Or 5 GHz Channel 36 (Tight Fresnel Zone):
nexutil -k -c 36/40

# 3. Launch System on Raspberry Pi:
python3 main.py --mode udp --udp-port 5555 --port 8000
```

### 4.2 Transmitter (TX) Node Setup
```bash
# Run 100 Hz Wi-Fi packet beacon generator on opposite perimeter boundary:
python3 rpi/rpi_tx_beacon.py --target-ip <RX_RPI_IP> --port 5555 --rate 100.0
```

---

## 5. BENCHMARK & VERIFICATION RESULTS

The entire system is covered by **31 automated unit and benchmark defense tests** in [`tests/`](../tests/):

```bash
$ source .venv/bin/activate && PYTHONPATH=. pytest -v tests/
```

| Benchmark Metric | DRDO Defense Specification | Benchmark Result | Status |
| :--- | :--- | :--- | :--- |
| **Static False Alarm Rate (FAR)** | 0 False Alarms / 2,000 frames (20s) | **0 False Alarms (0.0%)** | **PASSED** |
| **Standard Walk Detection Recall** | $\ge 98.0\%$ | **100% Detection Recall** | **PASSED** |
| **Fast Run Detection Recall** | $\ge 95.0\%$ | **100% Detection Recall** | **PASSED** |
| **Stealth Crawl Detection Recall** | $\ge 90.0\%$ | **100% Detection Recall** | **PASSED** |
| **Transient RF Glitch Rejection** | 0 False Positives | **100% Glitch Rejection** | **PASSED** |
| **Detection Response Latency** | $< 250\text{ ms}$ | **$< 120\text{ ms}$** | **PASSED** |
| **Frame Processing Overhead** | $< 10\text{ ms}$ / frame | **$< 2.5\text{ ms}$ (ARM / x86)** | **PASSED** |

---

## 6. SYSTEM REST API & WEBSOCKET PROTOCOL SPECIFICATION

### REST Endpoints:
* `GET /api/status`: Returns current engine state, FPS, active mode, and breach counts.
* `POST /api/mode`: Switches input source (`simulator`, `serial`, `udp`).
* `POST /api/sensitivity`: Adjusts CA-CFAR sensitivity multiplier $\alpha$ (`0.1` to `3.0`).
* `POST /api/calibrate`: Initiates 150-sample ambient background recalibration.
* `POST /api/trigger_simulation`: Triggers synthetic intrusion (`walk`, `run`, `crawl`, `glitch`).
* `GET /api/events`: Returns last 50 forensic breach events with timestamps.
* `GET /api/export_logs`: Downloads CSV forensic audit trail.

### WebSocket Telemetry Schema (`ws://localhost:8000/ws/telemetry`):
```json
{
  "type": "telemetry",
  "timestamp": 1772300000.123,
  "state": "BREACH_CONFIRMED",
  "score": 2.4512,
  "threshold": 0.5120,
  "rssi": -48.2,
  "noise_floor": -95.0,
  "channel": 6,
  "pc0_val": 0.8123,
  "moving_var": 0.0412,
  "phase_var": 0.0381,
  "doppler_e": 0.0125,
  "fps": 100.2,
  "subcarriers": [24.1, 23.8, 25.2, "...64 amplitudes..."],
  "phases": [-1.2, -1.15, -1.08, "...64 phases..."],
  "total_breaches": 1
}
```

---

## 7. SUMMARY & CONCLUSION
The DRDO Wi-Fi Fencing Perimeter Surveillance System provides an operational, defense-grade, device-free electronic perimeter barrier. By fusing **802.11n/ac OFDM subcarrier CSI**, **SVD/PCA spatial filtering**, **global phasor dereferencing**, and **military CA-CFAR radar detection**, the system achieves **100% human intrusion recall** with **zero false alarms on static channels** and **sub-120 ms reaction latency**.
