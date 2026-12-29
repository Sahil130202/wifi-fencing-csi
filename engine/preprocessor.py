"""
CSI Preprocessing Module: AGC De-biasing, Phase Sanitization, Outlier Removal, and Bandpass Filtering.
"""

from collections import deque
from typing import Dict, List, Optional, Tuple
import numpy as np
from scipy import signal

from .csi_parser import CSIFrame


class CSIPreprocessor:
    """
    Robust signal preprocessor for raw Wi-Fi Channel State Information.
    Transforms noisy raw CSI into clean, physically meaningful perturbation signals.
    """

    def __init__(
        self,
        sample_rate_hz: float = 100.0,
        subcarrier_count: int = 64,
        enable_agc_debiasing: bool = True,
        enable_phase_sanitization: bool = True,
        enable_hampel: bool = True,
        hampel_window: int = 7,
        hampel_sigmas: float = 3.0,
        enable_bandpass: bool = True,
        low_cutoff_hz: float = 0.5,
        high_cutoff_hz: float = 12.0,
        filter_order: int = 4,
        history_buffer_len: int = 200,
    ):
        self.sample_rate_hz = sample_rate_hz
        self.subcarrier_count = subcarrier_count
        self.enable_agc_debiasing = enable_agc_debiasing
        self.enable_phase_sanitization = enable_phase_sanitization
        self.enable_hampel = enable_hampel
        self.hampel_window = hampel_window
        self.hampel_sigmas = hampel_sigmas
        self.enable_bandpass = enable_bandpass
        self.low_cutoff_hz = low_cutoff_hz
        self.high_cutoff_hz = high_cutoff_hz
        self.filter_order = filter_order
        self.history_buffer_len = history_buffer_len

        # Subcarrier sub-indices [-32..-1, 1..32] or [0..N-1]
        self.subcarrier_indices = np.arange(self.subcarrier_count)

        # Stateful IIR filter coefficients for online filtering
        nyq = 0.5 * self.sample_rate_hz
        low = max(0.01, min(self.low_cutoff_hz / nyq, 0.95))
        high = max(low + 0.01, min(self.high_cutoff_hz / nyq, 0.99))
        self.b, self.a = signal.butter(self.filter_order, [low, high], btype="bandpass")

        # Stateful filter delays: shape (subcarrier_count, max(len(a), len(b)) - 1)
        self.zi_amp = np.zeros((self.subcarrier_count, max(len(self.a), len(self.b)) - 1))
        self.zi_phase = np.zeros((self.subcarrier_count, max(len(self.a), len(self.b)) - 1))

        # Rolling history buffers for amplitude, phase, and sanitized metrics
        self.amp_history = deque(maxlen=self.history_buffer_len)
        self.phase_history = deque(maxlen=self.history_buffer_len)
        self.filtered_amp_history = deque(maxlen=self.history_buffer_len)
        self.rssi_history = deque(maxlen=5)
        self._filter_initialized = False

        # Baseline energy tracking for AGC stabilization
        self._baseline_rssi = -50.0
        self._rssi_alpha = 0.02
        self._baseline_energy = 0.0
        self._energy_alpha = 0.02

    def sanitize_phase(
        self,
        raw_phases: np.ndarray,
        raw_amplitudes: Optional[np.ndarray] = None,
    ) -> np.ndarray:
        """
        Eliminates Carrier Frequency Offset (CFO) and Sampling Frequency Offset (SFO)
        via weighted linear regression phase sanitization.
        Formula: phi_sanitized(i) = phi_unwrapped(i) - (slope * index + intercept)
        """
        if not self.enable_phase_sanitization:
            return raw_phases

        # 1. Unwrap phase across subcarrier dimensions
        unwrapped = np.unwrap(raw_phases)

        x = self.subcarrier_indices
        n = len(unwrapped)
        if n < 2:
            return unwrapped

        # Fit least-squares line (weighted by subcarrier SNR to avoid null-notch phase skew)
        if raw_amplitudes is not None and len(raw_amplitudes) == n:
            weights = np.maximum(0.05, raw_amplitudes / (np.max(raw_amplitudes) + 1e-6))
            poly_coeff = np.polyfit(x, unwrapped, 1, w=weights)
        else:
            poly_coeff = np.polyfit(x, unwrapped, 1)

        # 3. Subtract linear slope and mean
        sanitized = unwrapped - (poly_coeff[0] * x + poly_coeff[1])
        return sanitized

    def debias_agc(self, raw_amplitudes: np.ndarray, rssi: float, agc_gain: int = 0) -> np.ndarray:
        """
        Compensates for discrete RF Automatic Gain Control steps and power shifts.
        Normalizes amplitude vector by baseline frame L2 energy and smooths against RSSI drift.
        """
        if not self.enable_agc_debiasing:
            return raw_amplitudes

        total_energy = float(np.linalg.norm(raw_amplitudes))
        if total_energy < 1e-6:
            return raw_amplitudes

        self.rssi_history.append(rssi)
        med_rssi = float(np.median(self.rssi_history))

        if self._baseline_energy <= 1e-6:
            self._baseline_energy = total_energy
            self._baseline_rssi = med_rssi
        else:
            self._baseline_energy = (1.0 - self._energy_alpha) * self._baseline_energy + self._energy_alpha * total_energy

        # Normalize spatial energy pattern (reject discrete packet-type AGC jumps >12%)
        denom = total_energy if abs(total_energy - self._baseline_energy) > 0.12 * self._baseline_energy else self._baseline_energy
        normalized_amps = (raw_amplitudes / max(1e-3, denom)) * np.sqrt(len(raw_amplitudes))

        # Dynamic RSSI compensation using median-filtered RSSI
        self._baseline_rssi = (1.0 - self._rssi_alpha) * self._baseline_rssi + self._rssi_alpha * med_rssi
        rssi_delta = np.clip(med_rssi - self._baseline_rssi, -6.0, 6.0)
        scale = 10.0 ** (rssi_delta / 40.0)

        return normalized_amps * scale

    def hampel_filter_1d(self, values: np.ndarray) -> np.ndarray:
        """
        Outlier suppression using Median Absolute Deviation (MAD).
        """
        if not self.enable_hampel or len(self.amp_history) < self.hampel_window:
            return values

        # Stack recent history
        hist = np.array(list(self.amp_history)[-self.hampel_window:])
        median = np.median(hist, axis=0)
        mad = np.median(np.abs(hist - median), axis=0) + 1e-6
        threshold = np.maximum(0.25, self.hampel_sigmas * 1.4826 * mad)

        diff = np.abs(values - median)
        outlier_mask = diff > threshold

        cleaned = values.copy()
        cleaned[outlier_mask] = median[outlier_mask]
        return cleaned

    def process(self, frame: CSIFrame) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
        """
        Runs the full preprocessing pipeline on a single incoming CSI frame.
        
        Returns:
            Tuple of (sanitized_amplitudes, sanitized_phases, bandpass_filtered_amplitudes)
        """
        # Ensure array size matches
        if len(frame.raw_amplitudes) != self.subcarrier_count:
            # Resample or pad/crop if necessary
            self.subcarrier_count = len(frame.raw_amplitudes)
            self.subcarrier_indices = np.arange(self.subcarrier_count)
            self.zi_amp = np.zeros((self.subcarrier_count, max(len(self.a), len(self.b)) - 1))
            self.zi_phase = np.zeros((self.subcarrier_count, max(len(self.a), len(self.b)) - 1))
            self.amp_history.clear()
            self.phase_history.clear()
            self.filtered_amp_history.clear()
            self._filter_initialized = False

        # Step 1: AGC Gain compensation
        debiased_amps = self.debias_agc(frame.raw_amplitudes, frame.rssi, frame.agc_gain)

        # Step 2: Phase Sanitization (weighted by subcarrier amplitudes)
        sanitized_phases = self.sanitize_phase(frame.raw_phases, frame.raw_amplitudes)

        # Step 3: Hampel Outlier Filter
        cleaned_amps = self.hampel_filter_1d(debiased_amps)
        self.amp_history.append(cleaned_amps)
        self.phase_history.append(sanitized_phases)

        # Step 4: Real-time Online Bandpass Filter (0.5 - 12 Hz)
        if self.enable_bandpass:
            if not self._filter_initialized:
                zi_init = signal.lfilter_zi(self.b, self.a)
                for k in range(self.subcarrier_count):
                    self.zi_amp[k] = zi_init * cleaned_amps[k]
                self._filter_initialized = True

            filtered_amps = np.zeros_like(cleaned_amps)
            for k in range(self.subcarrier_count):
                filtered_val, self.zi_amp[k] = signal.lfilter(
                    self.b, self.a, [cleaned_amps[k]], zi=self.zi_amp[k]
                )
                filtered_amps[k] = filtered_val[0]
        else:
            filtered_amps = cleaned_amps

        self.filtered_amp_history.append(filtered_amps)

        return cleaned_amps, sanitized_phases, filtered_amps

    def reset(self):
        """Reset internal filter states and histories."""
        self.amp_history.clear()
        self.phase_history.clear()
        self.filtered_amp_history.clear()
        self.zi_amp.fill(0.0)
        self.zi_phase.fill(0.0)
        self._filter_initialized = False
        self._baseline_rssi = -50.0
        self._baseline_energy = 0.0
