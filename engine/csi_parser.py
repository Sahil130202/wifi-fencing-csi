"""
CSI Frame Parser supporting ESP32 Serial formats (CSV & JSON) and Nexmon packets.
"""

from dataclasses import dataclass, field
import json
import re
import struct
import time
from typing import List, Optional, Tuple, Union
import numpy as np


@dataclass
class CSIFrame:
    timestamp: float                       # UNIX timestamp (seconds)
    rssi: float                            # Received Signal Strength Indicator (dBm)
    noise_floor: float                     # Noise floor (dBm)
    channel: int                           # Wi-Fi Channel
    subcarrier_count: int                  # Number of subcarriers
    raw_amplitudes: np.ndarray             # Array of magnitudes shape (subcarrier_count,)
    raw_phases: np.ndarray                 # Array of phases [-pi, pi] shape (subcarrier_count,)
    complex_csi: np.ndarray                # Complex numbers shape (subcarrier_count,)
    mac_address: str = "00:00:00:00:00:00" # Sender MAC
    sequence_number: int = 0               # Frame sequence number
    agc_gain: int = 0                      # Hardware AGC gain index if available
    node_id: str = "RX1"                   # Receiver node identifier (RX1, RX2, ...)


class CSIParser:
    """
    Parser for Wi-Fi Channel State Information data streams.
    Handles ESP32 official format, JSON format, and binary frames.
    """

    def __init__(self, default_subcarrier_count: int = 64):
        self.default_subcarrier_count = default_subcarrier_count
        self._seq_counter = 0

    def parse_packet(self, data: Union[str, bytes]) -> Optional[CSIFrame]:
        """
        Parse an incoming packet from serial, UDP socket, or file.
        Auto-detects JSON, CSV, and Nexmon binary formats.
        """
        if isinstance(data, bytes):
            # Check for Nexmon binary packet (starts with 0x11111111 or raw binary IQ)
            if data.startswith(b"\x11\x11\x11\x11") or (len(data) >= 128 and not data.startswith(b"{") and not data.startswith(b"CSI")):
                frame = self.parse_nexmon_binary(data)
                if frame:
                    return frame
            
            try:
                line = data.decode("utf-8", errors="ignore").strip()
            except Exception:
                return None
        else:
            line = data.strip()

        if not line:
            return None

        # 1. Check if line is JSON
        if line.startswith("{") and line.endswith("}"):
            return self._parse_json(line)

        # 2. Check if line is standard ESP32 CSV format
        if line.startswith("CSI_DATA"):
            return self._parse_esp32_csv(line)

        # 3. Generic CSV format with brackets e.g. "rssi,channel,[real0, imag0, real1, imag1...]"
        if "[" in line and "]" in line:
            return self._parse_generic_csv(line)

        return None

    def parse_line(self, line: Union[str, bytes]) -> Optional[CSIFrame]:
        """Alias for parse_packet for backward compatibility."""
        return self.parse_packet(line)

    def parse_nexmon_binary(self, raw_bytes: bytes) -> Optional[CSIFrame]:
        """
        Parses Raspberry Pi Nexmon CSI binary UDP packet format.
        Header structure:
          - [0:4]   Magic Header (0x11111111) or padding
          - [4:10]  Source MAC address (6 bytes)
          - [10:12] Sequence Number (uint16)
          - [12:14] Core / Spatial Stream Info (uint16)
          - [14:16] Channel spec / chanspec (uint16)
          - [16:18] Chip version (uint16)
          - [18:]   CSI payload (int16 Real, int16 Imaginary per subcarrier)
        """
        try:
            total_len = len(raw_bytes)
            if total_len < 18 + 64 * 4: # At least 18B header + 64 subcarriers (256B)
                # Check if it's raw IQ without 18B header (e.g., exactly 256 or 512 bytes)
                if total_len in (128, 256, 512, 1024):
                    payload = raw_bytes
                    mac = "B8:27:EB:00:00:01"
                    seq = self._seq_counter
                    channel = 6
                else:
                    return None
            else:
                # Standard Nexmon header
                offset = 4 if raw_bytes.startswith(b"\x11\x11\x11\x11") else 0
                mac_bytes = raw_bytes[offset:offset + 6]
                mac = ":".join(f"{b:02X}" for b in mac_bytes) if len(mac_bytes) == 6 else "B8:27:EB:00:00:01"
                
                seq, core, chanspec, chip = struct.unpack_from("<HHHH", raw_bytes, offset + 6)
                
                # Extract Wi-Fi Channel from chanspec (lower 8 bits or channel formula)
                channel = chanspec & 0xFF if (chanspec & 0xFF) > 0 else 6
                payload = raw_bytes[offset + 14:] # CSI payload starts after header

            # Parse int16 (I, Q) pairs
            num_ints = len(payload) // 2
            if num_ints < 8:
                return None

            raw_int16 = np.frombuffer(payload[:num_ints * 2], dtype=np.int16)
            num_subcarriers = len(raw_int16) // 2
            if num_subcarriers < 4:
                return None

            reals = raw_int16[0::2].astype(np.float64)
            imags = raw_int16[1::2].astype(np.float64)
            complex_vals = reals + 1j * imags

            amplitudes = np.abs(complex_vals)
            phases = np.angle(complex_vals)

            # Estimate approximate RSSI from CSI L2 energy
            total_energy = float(np.mean(amplitudes))
            est_rssi = -80.0 + min(40.0, 10.0 * np.log10(max(1.0, total_energy)))

            self._seq_counter += 1
            return CSIFrame(
                timestamp=time.time(),
                rssi=float(est_rssi),
                noise_floor=-95.0,
                channel=channel,
                subcarrier_count=num_subcarriers,
                raw_amplitudes=amplitudes,
                raw_phases=phases,
                complex_csi=complex_vals,
                mac_address=mac,
                sequence_number=seq,
            )
        except Exception:
            return None

    def _decode_esp32_iq_ints(self, raw_ints: List[int]) -> np.ndarray:
        """
        Normalizes raw ESP32 [imag0, real0, ...] integers to default_subcarrier_count,
        strips ESP32 hardware first_word metadata ([14, -32]), and interpolates guard/DC nulls.
        """
        target_iq_len = self.default_subcarrier_count * 2
        if len(raw_ints) > target_iq_len:
            raw_ints = raw_ints[:target_iq_len]
        elif len(raw_ints) < target_iq_len and len(raw_ints) >= 32:
            raw_ints = raw_ints + [0] * (target_iq_len - len(raw_ints))

        num_subcarriers = len(raw_ints) // 2
        complex_vals = np.zeros(num_subcarriers, dtype=np.complex128)
        for i in range(num_subcarriers):
            v1 = raw_ints[i * 2]
            v2 = raw_ints[i * 2 + 1]
            complex_vals[i] = complex(v2, v1)

        if num_subcarriers >= 32:
            if raw_ints[0] == 14 and raw_ints[1] == -32:
                complex_vals[0] = 0j
                complex_vals[1] = 0j
            active_mask = np.abs(complex_vals) > 0.5
            if np.any(active_mask) and not np.all(active_mask):
                idx = np.arange(num_subcarriers)
                active_idx = idx[active_mask]
                real_interp = np.interp(idx, active_idx, complex_vals[active_mask].real)
                imag_interp = np.interp(idx, active_idx, complex_vals[active_mask].imag)
                complex_vals = real_interp + 1j * imag_interp

        return complex_vals

    def _parse_esp32_csv(self, line: str) -> Optional[CSIFrame]:
        """
        Parses official Espressif ESP-CSI format:
        CSI_DATA,type,seq,mac,rssi,rate,sig_mode,mcs,bandwidth,smoothing,not_sounding,aggregation,stbc,fec_coding,sgi,noise_floor,ampdu_cnt,channel,secondary_channel,local_timestamp,ant,sig_len,rx_state,len,first_word,data...
        """
        try:
            if "[" in line and "]" not in line:
                return None

            # Extract bracketed data or comma separated values
            bracket_match = re.search(r"\[(.*?)\]", line)
            if bracket_match:
                raw_numbers_str = bracket_match.group(1).strip()
                prefix = line[:bracket_match.start()].rstrip(",")
                parts = prefix.split(",")
            else:
                parts = line.split(",")
                raw_numbers_str = None

            if len(parts) < 10:
                return None

            # Standard ESP32 field mapping (parts[1] may also carry node tag e.g. RX1 / RX2)
            node_raw = parts[1].strip() if len(parts) > 1 else ""
            node_id = node_raw.upper() if node_raw.upper().startswith("RX") else "RX1"
            rssi = float(parts[4]) if len(parts) > 4 and parts[4].replace("-", "").isdigit() else -50.0
            noise_floor = float(parts[15]) if len(parts) > 15 and parts[15].replace("-", "").isdigit() else -95.0
            ch_17 = int(parts[17]) if len(parts) > 17 and parts[17].isdigit() else 0
            ch_16 = int(parts[16]) if len(parts) > 16 and parts[16].isdigit() else 0
            channel = ch_17 if 1 <= ch_17 <= 165 else (ch_16 if 1 <= ch_16 <= 165 else 1)
            mac = parts[3] if len(parts) > 3 else "00:00:00:00:00:00"
            seq = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else self._seq_counter

            # Extract I/Q pairs resiliently
            if raw_numbers_str:
                raw_ints = [int(x) for x in re.findall(r"-?\d+", raw_numbers_str)]
            else:
                raw_ints = []
                for p in parts[24:]:
                    for m in re.findall(r"-?\d+", p):
                        raw_ints.append(int(m))

            if len(raw_ints) < 8:
                return None

            complex_vals = self._decode_esp32_iq_ints(raw_ints)
            num_subcarriers = len(complex_vals)
            amplitudes = np.abs(complex_vals)
            phases = np.angle(complex_vals)

            self._seq_counter += 1
            return CSIFrame(
                timestamp=time.time(),
                rssi=rssi,
                noise_floor=noise_floor,
                channel=channel,
                subcarrier_count=num_subcarriers,
                raw_amplitudes=amplitudes,
                raw_phases=phases,
                complex_csi=complex_vals,
                mac_address=mac,
                sequence_number=seq,
                node_id=node_id,
            )
        except Exception:
            return None

    def _parse_json(self, line: str) -> Optional[CSIFrame]:
        """
        Parses JSON formatted CSI frame:
        {"node_id": "RX1", "rssi": -45, "noise": -90, "channel": 6, "csi": [r0, i0, r1, i1, ...]}
        """
        try:
            data = json.loads(line)
            node_id = str(data.get("node_id", "RX1")).strip().upper() or "RX1"
            rssi = float(data.get("rssi", -50))
            noise_floor = float(data.get("noise", data.get("noise_floor", -95)))
            channel = int(data.get("channel", 1))
            timestamp = float(data.get("timestamp", time.time()))
            mac = data.get("mac", "00:00:00:00:00:00")
            seq = int(data.get("seq", self._seq_counter))

            raw_csi = data.get("csi", data.get("raw_csi", []))
            if not raw_csi or len(raw_csi) < 8:
                return None

            if data.get("esp32_iq"):
                raw_ints = [int(x) for x in raw_csi]
                complex_vals = self._decode_esp32_iq_ints(raw_ints)
            else:
                raw_array = np.array(raw_csi, dtype=np.float64)
                if np.iscomplexobj(raw_array) or len(raw_array.shape) == 2:
                    complex_vals = raw_array.astype(np.complex128)
                elif len(raw_array) % 2 == 0:
                    reals = raw_array[0::2]
                    imags = raw_array[1::2]
                    complex_vals = reals + 1j * imags
                else:
                    complex_vals = raw_array.astype(np.complex128)

            amplitudes = np.abs(complex_vals)
            phases = np.angle(complex_vals)

            self._seq_counter += 1
            return CSIFrame(
                timestamp=timestamp,
                rssi=rssi,
                noise_floor=noise_floor,
                channel=channel,
                subcarrier_count=len(complex_vals),
                raw_amplitudes=amplitudes,
                raw_phases=phases,
                complex_csi=complex_vals,
                mac_address=mac,
                sequence_number=seq,
                agc_gain=int(data.get("agc", 0)),
                node_id=node_id,
            )
        except Exception:
            return None

    def _parse_generic_csv(self, line: str) -> Optional[CSIFrame]:
        """
        Parses generic formatted string with bracketed numbers.
        """
        try:
            bracket_match = re.search(r"\[(.*?)\]", line)
            if not bracket_match:
                return None
            numbers_str = bracket_match.group(1)
            raw_ints = [float(x.strip()) for x in numbers_str.split(",") if x.strip()]
            if len(raw_ints) < 8:
                return None

            num_subcarriers = len(raw_ints) // 2
            complex_vals = np.zeros(num_subcarriers, dtype=np.complex128)
            for i in range(num_subcarriers):
                complex_vals[i] = complex(raw_ints[i * 2], raw_ints[i * 2 + 1])

            self._seq_counter += 1
            return CSIFrame(
                timestamp=time.time(),
                rssi=-50.0,
                noise_floor=-95.0,
                channel=1,
                subcarrier_count=num_subcarriers,
                raw_amplitudes=np.abs(complex_vals),
                raw_phases=np.angle(complex_vals),
                complex_csi=complex_vals,
                sequence_number=self._seq_counter,
            )
        except Exception:
            return None
