"""
Feature Extraction Engine: Principal Component Analysis (PCA), Multi-Carrier Variance,
Doppler Spectral Energy, and Phase Perturbation Metrics.
"""

from collections import deque
from dataclasses import dataclass
from typing import Deque, Dict, List, Optional, Tuple
import numpy as np


@dataclass
class FeatureVector:
    timestamp: float
    pca_first_component: float           # Value of the 1st Principal Component (PC0)
    pca_energy: float                    # Total variance explained by PC0
    moving_variance: float               # Short-term dynamic variance
    phase_diff_variance: float           # Variance of phase change across subcarriers
    doppler_energy: float                # Spectral energy in 1.0 - 8.0 Hz human motion band
    composite_perturbation_score: float  # Fused defense-grade disturbance metric
    subcarrier_amplitudes: np.ndarray    # Processed amplitude array for spectrogram rendering
    subcarrier_phases: np.ndarray        # Processed phase array
    subcarrier_corr_drop: float = 0.0    # Spatial frequency-selective decorrelation (1 - cosine_sim)
    static_presence_score: float = 0.0   # Frozen-baseline static obstruction / loitering score
    detection_mode: str = "NONE"         # "NONE", "MOTION", "STATIC_PRESENCE", "HYBRID"


class CSIFeatureExtractor:
    """
    Extracts discriminative features from preprocessed CSI frames over a temporal window.
    Designed for real-time virtual fence intrusion detection.
    """

    def __init__(
        self,
        window_size: int = 60,           # ~600 ms window at 100 Hz
        sample_rate_hz: float = 100.0,
        subcarrier_count: int = 64,
        pca_components: int = 3,
        pca_update_stride: int = 3,      # Update PCA eigenvectors every N frames for speed
    ):
        self.window_size = window_size
        self.sample_rate_hz = sample_rate_hz
        self.subcarrier_count = subcarrier_count
        self.pca_components = pca_components
        self.pca_update_stride = pca_update_stride

        # Rolling buffers for temporal window
        self.amp_window: Deque[np.ndarray] = deque(maxlen=self.window_size)
        self.phase_window: Deque[np.ndarray] = deque(maxlen=self.window_size)
        self.timestamps: Deque[float] = deque(maxlen=self.window_size)

        # PCA cache
        self._frame_count = 0
        self._pca_eigenvectors: Optional[np.ndarray] = None
        self._pca_mean: Optional[np.ndarray] = None

        # Short term variance history
        self._short_var_window = 15
        self.pc0_history: Deque[float] = deque(maxlen=self._short_var_window)
        self._baseline_phase_var: Optional[float] = None
        self._baseline_amp_profile: Optional[np.ndarray] = None
        self._baseline_corr_drop: float = 0.0

        # Static Presence / Loitering frozen baseline state
        self._smooth_unit_window: Deque[np.ndarray] = deque(maxlen=25)
        self._smooth_rssi_window: Deque[float] = deque(maxlen=25)
        self._capturing_static_baseline: bool = False
        self._cal_unit_profiles: List[np.ndarray] = []
        self._cal_rssi_samples: List[float] = []
        self._frozen_amp_profile: Optional[np.ndarray] = None
        self._frozen_corr_floor: float = 0.015
        self._frozen_rssi: Optional[float] = None
        self._frozen_rssi_spread: float = 1.5

    def start_baseline_capture(self):
        """Begin collecting empty-beam samples during calibration to freeze static reference."""
        self._capturing_static_baseline = True
        self._smooth_unit_window.clear()
        self._smooth_rssi_window.clear()
        self._cal_unit_profiles.clear()
        self._cal_rssi_samples.clear()
        self._frozen_amp_profile = None
        self._frozen_rssi = None
        self._baseline_phase_var = None

    def finish_baseline_capture(self):
        """Freeze settled empty-beam amplitude profile and RSSI for static presence detection."""
        self._capturing_static_baseline = False
        if len(self._cal_unit_profiles) >= 8:
            settled_u = self._cal_unit_profiles[len(self._cal_unit_profiles) // 4:]
            med_profile = np.median(np.array(settled_u), axis=0)
            norm_p = float(np.linalg.norm(med_profile))
            if norm_p > 1e-6:
                self._frozen_amp_profile = med_profile / norm_p
                cal_corrs = [
                    max(0.0, 1.0 - float(np.clip(np.dot(u, self._frozen_amp_profile), -1.0, 1.0)))
                    for u in settled_u
                ]
                self._frozen_corr_floor = max(0.008, float(np.percentile(cal_corrs, 90)))
        if len(self._cal_rssi_samples) >= 8:
            settled_r = np.array(self._cal_rssi_samples[len(self._cal_rssi_samples) // 4:])
            self._frozen_rssi = float(np.median(settled_r))
            self._frozen_rssi_spread = max(
                1.5, float(1.4826 * np.median(np.abs(settled_r - self._frozen_rssi)))
            )

    def update_pca(self, data_matrix: np.ndarray):
        """
        Computes PCA eigenvectors via SVD over the window data matrix shape (N_samples, N_subcarriers).
        """
        if data_matrix.shape[0] < 10:
            return

        # Mean centering
        self._pca_mean = np.mean(data_matrix, axis=0)
        centered = data_matrix - self._pca_mean

        # SVD
        try:
            _, s, vt = np.linalg.svd(centered, full_matrices=False)
            new_eigs = vt[:self.pca_components] # shape (k, subcarriers)

            # Enforce sign consistency with previous eigenvectors to prevent sign flips
            if self._pca_eigenvectors is not None:
                for k in range(min(len(self._pca_eigenvectors), len(new_eigs))):
                    if np.dot(new_eigs[k], self._pca_eigenvectors[k]) < 0:
                        new_eigs[k] = -new_eigs[k]

            self._pca_eigenvectors = new_eigs
        except Exception:
            pass

    def compute_doppler_energy(self, pc0_signal: np.ndarray) -> float:
        """
        Calculates spectral energy in the human motion band (1.0 Hz - 8.0 Hz).
        """
        n = len(pc0_signal)
        if n < 32:
            return 0.0

        # Zero-mean detrending to eliminate spectral leakage
        pc0_detrended = pc0_signal - np.mean(pc0_signal)
        windowed = pc0_detrended * np.hanning(n)
        fft_vals = np.abs(np.fft.rfft(windowed))
        freqs = np.fft.rfftfreq(n, d=1.0 / self.sample_rate_hz)

        # Human gait frequency band [0.8 Hz, 8.0 Hz]
        mask = (freqs >= 0.8) & (freqs <= 8.0)
        if np.any(mask):
            return float(np.sum(fft_vals[mask] ** 2) / (n * n))
        return 0.0

    def extract(
        self,
        timestamp: float,
        cleaned_amps: np.ndarray,
        sanitized_phases: np.ndarray,
        filtered_amps: np.ndarray,
        rssi: Optional[float] = None,
    ) -> FeatureVector:
        """
        Processes a single preprocessed frame and computes instant feature vector.
        """
        if len(self.amp_window) > 0 and len(self.amp_window[-1]) != len(filtered_amps):
            self.amp_window.clear()
            self.phase_window.clear()
            self.timestamps.clear()
            self.pc0_history.clear()
            self._pca_eigenvectors = None
            self._pca_mean = None
            self._baseline_phase_var = None
            self._baseline_amp_profile = None
            self._baseline_corr_drop = 0.0
            self._smooth_unit_window.clear()
            self._smooth_rssi_window.clear()
            self._cal_unit_profiles.clear()
            self._cal_rssi_samples.clear()
            self._frozen_amp_profile = None
            self._frozen_rssi = None

        self.amp_window.append(filtered_amps)
        self.phase_window.append(sanitized_phases)
        self.timestamps.append(timestamp)
        self._frame_count += 1

        # Periodic PCA update
        if (
            len(self.amp_window) >= 8
            and (self._frame_count % self.pca_update_stride == 0 or self._pca_eigenvectors is None)
        ):
            data_mat = np.array(list(self.amp_window))
            self.update_pca(data_mat)

        # 1. Compute PC0 projection
        if self._pca_eigenvectors is not None and self._pca_mean is not None:
            centered_curr = filtered_amps - self._pca_mean
            pc_projections = np.dot(self._pca_eigenvectors, centered_curr)
            pc0_val = float(pc_projections[0])
        else:
            pc0_val = float(np.mean(filtered_amps))

        self.pc0_history.append(pc0_val)

        # 2. Moving Variance of PC0
        if len(self.amp_window) >= 4 and self._pca_eigenvectors is not None and self._pca_mean is not None:
            recent_count = min(len(self.amp_window), self._short_var_window)
            recent_amps = np.array(list(self.amp_window)[-recent_count:]) - self._pca_mean
            recent_pc0 = np.dot(recent_amps, self._pca_eigenvectors[0])
            moving_var = float(np.var(recent_pc0))
        elif len(self.pc0_history) >= 4:
            moving_var = float(np.var(self.pc0_history))
        else:
            moving_var = 0.0

        # 3. Phase Difference Variance across subcarriers (with SNR weighting & global phasor dereferencing)
        if len(self.phase_window) >= 2:
            prev_phase = self.phase_window[-2]
            snr_weights = np.maximum(0.05, cleaned_amps / (np.mean(cleaned_amps) + 1e-6))
            snr_weights = snr_weights / np.sum(snr_weights)
            global_diff_phasor = np.sum(snr_weights * np.exp(1j * (sanitized_phases - prev_phase)))
            global_angle = np.angle(global_diff_phasor)
            subcarrier_residuals = np.angle(np.exp(1j * (sanitized_phases - prev_phase - global_angle)))
            raw_phase_var = float(np.sum(snr_weights * (subcarrier_residuals ** 2)))
            # Reject unphysical >0.15 rad^2 single-frame MIMO cyclic-shift / packet-boundary jumps
            if raw_phase_var > 0.15:
                raw_phase_var = float(np.var(filtered_amps)) * 0.25
            if self._baseline_phase_var is None:
                self._baseline_phase_var = raw_phase_var
            else:
                alpha_p = 0.08 if raw_phase_var > self._baseline_phase_var else 0.02
                self._baseline_phase_var = (1.0 - alpha_p) * self._baseline_phase_var + alpha_p * raw_phase_var
            amp_gate = min(1.0, moving_var / 0.025)
            phase_diff_var = max(0.0, raw_phase_var - 1.35 * self._baseline_phase_var) * amp_gate
        else:
            amp_gate = min(1.0, moving_var / 0.025)
            phase_diff_var = 0.0

        # 3b. Spatial Subcarrier Profile Decorrelation (dynamic & frozen-baseline static presence)
        norm_curr = float(np.linalg.norm(cleaned_amps))
        static_presence_score = 0.0
        if norm_curr > 1e-6:
            unit_curr = cleaned_amps / norm_curr
            if self._baseline_amp_profile is None or len(self._baseline_amp_profile) != len(unit_curr):
                self._baseline_amp_profile = unit_curr.copy()
                corr_drop = 0.0
            else:
                cos_sim = float(np.clip(np.dot(unit_curr, self._baseline_amp_profile), -1.0, 1.0))
                raw_corr_drop = max(0.0, 1.0 - cos_sim)
                if moving_var < 0.025:
                    # Slowly adapt reference profile during quiescent state
                    self._baseline_amp_profile = 0.98 * self._baseline_amp_profile + 0.02 * unit_curr
                    self._baseline_amp_profile /= max(1e-6, float(np.linalg.norm(self._baseline_amp_profile)))
                self._baseline_corr_drop = 0.95 * self._baseline_corr_drop + 0.05 * min(0.05, raw_corr_drop)
                corr_drop = max(0.0, raw_corr_drop - 1.3 * self._baseline_corr_drop) * amp_gate

            # Smoothed unit profile & RSSI for frozen-baseline Static Presence / Loitering branch
            if len(self._smooth_unit_window) > 0 and len(self._smooth_unit_window[-1]) != len(unit_curr):
                self._smooth_unit_window.clear()
            self._smooth_unit_window.append(unit_curr)
            mean_u = np.mean(np.array(self._smooth_unit_window), axis=0)
            norm_mu = float(np.linalg.norm(mean_u))
            smooth_unit = mean_u / norm_mu if norm_mu > 1e-6 else unit_curr
            if rssi is not None:
                self._smooth_rssi_window.append(float(rssi))

            if self._capturing_static_baseline:
                self._cal_unit_profiles.append(smooth_unit.copy())
                if len(self._smooth_rssi_window) > 0:
                    self._cal_rssi_samples.append(float(np.median(self._smooth_rssi_window)))
            elif self._frozen_amp_profile is not None and len(self._frozen_amp_profile) == len(smooth_unit):
                raw_static_corr = max(
                    0.0, 1.0 - float(np.clip(np.dot(smooth_unit, self._frozen_amp_profile), -1.0, 1.0))
                )
                static_corr_excess = max(0.0, raw_static_corr - max(0.012, 1.8 * self._frozen_corr_floor))
                if self._frozen_rssi is not None and len(self._smooth_rssi_window) >= 5:
                    smooth_rssi = float(np.median(self._smooth_rssi_window))
                    rssi_drop = max(0.0, self._frozen_rssi - smooth_rssi)
                    rssi_drop_excess = max(0.0, rssi_drop - max(2.5, 2.2 * self._frozen_rssi_spread))
                else:
                    rssi_drop_excess = 0.0
                static_presence_score = 4.2 * float(np.sqrt(static_corr_excess)) + 0.22 * rssi_drop_excess
        else:
            corr_drop = 0.0
            if rssi is not None:
                self._smooth_rssi_window.append(float(rssi))

        # 4. Doppler Energy from recent PC0 trajectory
        if len(self.amp_window) >= 32 and self._pca_eigenvectors is not None and self._pca_mean is not None:
            recent_mat = np.array(list(self.amp_window)) - self._pca_mean
            pc0_trajectory = np.dot(recent_mat, self._pca_eigenvectors[0])
            doppler_e = self.compute_doppler_energy(pc0_trajectory)
        else:
            doppler_e = 0.0

        # 5. Hybrid Perturbation Score (Motion Branch + Static Presence Branch)
        dynamic_score = float(
            2.5 * np.sqrt(max(0.0, moving_var))
            + 1.8 * np.sqrt(max(0.0, phase_diff_var))
            + 1.0 * np.sqrt(max(0.0, doppler_e))
            + 1.0 * np.sqrt(max(0.0, corr_drop))
        )
        comp_score = max(dynamic_score, static_presence_score) + 0.25 * min(
            dynamic_score, static_presence_score
        )
        if dynamic_score >= 0.45 and static_presence_score >= 0.45:
            detection_mode = "HYBRID"
        elif static_presence_score >= 0.45:
            detection_mode = "STATIC_PRESENCE"
        elif dynamic_score >= 0.45:
            detection_mode = "MOTION"
        else:
            detection_mode = "NONE"

        return FeatureVector(
            timestamp=timestamp,
            pca_first_component=pc0_val,
            pca_energy=moving_var,
            moving_variance=moving_var,
            phase_diff_variance=phase_diff_var,
            doppler_energy=doppler_e,
            composite_perturbation_score=comp_score,
            subcarrier_amplitudes=cleaned_amps,
            subcarrier_phases=sanitized_phases,
            subcarrier_corr_drop=corr_drop,
            static_presence_score=static_presence_score,
            detection_mode=detection_mode,
        )

    def reset(self):
        """Reset history and PCA states."""
        self.amp_window.clear()
        self.phase_window.clear()
        self.timestamps.clear()
        self.pc0_history.clear()
        self._pca_eigenvectors = None
        self._pca_mean = None
        self._frame_count = 0
        self._baseline_phase_var = None
        self._baseline_amp_profile = None
        self._baseline_corr_drop = 0.0
        self._smooth_unit_window.clear()
        self._smooth_rssi_window.clear()
        self._capturing_static_baseline = False
        self._cal_unit_profiles.clear()
        self._cal_rssi_samples.clear()
        self._frozen_amp_profile = None
        self._frozen_corr_floor = 0.015
        self._frozen_rssi = None
        self._frozen_rssi_spread = 1.5
