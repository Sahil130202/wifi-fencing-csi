"""
Intrusion Detection Engine: Adaptive CFAR Thresholding and Hysteresis State Machine.
"""

from collections import deque
from dataclasses import dataclass, field
from enum import Enum
import time
from typing import Deque, Dict, List, Optional, Tuple
import numpy as np

from .feature_extractor import FeatureVector


class DetectionState(str, Enum):
    IDLE = "IDLE"                                   # Perimeter Clear / Normal Baseline
    PERTURBATION = "PERTURBATION"                   # RF Disturbance Detected (Investigating)
    BREACH_CONFIRMED = "BREACH_CONFIRMED"           # Intruder Crossed Virtual Fence (Alarm Active)
    COOLDOWN = "COOLDOWN"                           # Post-Breach Stabilization


@dataclass
class BreachEvent:
    event_id: str
    start_time: float
    end_time: Optional[float] = None
    peak_score: float = 0.0
    duration_sec: float = 0.0
    confidence_percent: float = 0.0
    status: str = "ACTIVE"                          # ACTIVE, RESOLVED
    notes: str = "Virtual fence boundary penetrated"


class IntrusionDetector:
    """
    Defense-grade tripwire intrusion detector using Adaptive CFAR and Hysteresis State Machine.
    """

    def __init__(
        self,
        guard_cells: int = 15,
        training_cells: int = 40,
        threshold_factor: float = 2.4,
        perturbation_window: int = 5,
        breach_window: int = 14,
        cooldown_seconds: float = 2.0,
        min_breach_energy: float = 0.45,
        sensitivity: float = 1.0,                   # Multiplier (0.5 to 2.0)
    ):
        self.guard_cells = guard_cells
        self.training_cells = training_cells
        self.threshold_factor = threshold_factor
        self.perturbation_window = perturbation_window
        self.breach_window = breach_window
        self.cooldown_seconds = cooldown_seconds
        self.min_breach_energy = min_breach_energy
        self.sensitivity = sensitivity

        # CFAR rolling history
        self.total_cfar_window = 2 * (training_cells + guard_cells) + 1
        self.score_history: Deque[float] = deque(maxlen=self.total_cfar_window + 50)
        self.time_history: Deque[float] = deque(maxlen=self.total_cfar_window + 50)

        # Baseline noise tracking for low-latency initialization
        self.baseline_noise_mean = 0.08
        self.baseline_noise_std = 0.03
        self.alpha_noise = 0.01

        # State Machine Variables
        self.state: DetectionState = DetectionState.IDLE
        self._consecutive_over_threshold = 0
        self._state_transition_time = time.time()
        self._current_breach_event: Optional[BreachEvent] = None
        self._event_counter = 0
        self._idle_recovery_counter = 0

        # Calibration
        self._is_calibrating = False
        self._calibration_samples: List[float] = []
        self._calibration_start_time: float = 0.0
        self._calibration_duration_s: float = 10.0
        self._calibration_target_count: int = 1000
        # Dynamic energy accumulator
        self._perturbation_energy = 0.0

    def start_calibration(self, num_samples: int = 1000, duration_seconds: float = 10.0):
        """Initiates baseline environmental noise calibration for duration_seconds (default 10s)."""
        self._is_calibrating = True
        self._calibration_samples.clear()
        self._calibration_start_time = time.time()
        self._calibration_duration_s = duration_seconds
        self._calibration_target_count = num_samples
        self.state = DetectionState.IDLE
        self._consecutive_over_threshold = 0
        self._perturbation_energy = 0.0
        self._current_breach_event = None
        self._idle_recovery_counter = 0
        self.score_history.clear()
        self.time_history.clear()

    def get_calibration_remaining(self) -> float:
        """Returns remaining calibration seconds (0.0 if not calibrating)."""
        if not self._is_calibrating:
            return 0.0
        elapsed = time.time() - self._calibration_start_time
        return max(0.0, self._calibration_duration_s - elapsed)

    def calculate_cfar_threshold(self, current_score: float) -> Tuple[float, float]:
        """
        Calculates Cell-Averaging CFAR adaptive threshold.
        Prevents Target Self-Masking by freezing noise baseline during active perturbation.
        Returns: (cfar_threshold, local_noise_mean)
        """
        hist_len = len(self.score_history)
        effective_factor = max(1.1, self.threshold_factor / max(0.2, self.sensitivity))

        # If already in perturbation or breach, freeze baseline to pre-perturbation quiescent level
        if self.state != DetectionState.IDLE or hist_len < self.training_cells:
            noise_mean = self.baseline_noise_mean
            noise_std = self.baseline_noise_std
        else:
            scores_arr = np.array(self.score_history)
            n = len(scores_arr)
            test_idx = n - 1

            lead_end = test_idx - self.guard_cells
            lead_start = max(0, lead_end - self.training_cells)

            if lead_end > lead_start:
                ref_cells = scores_arr[lead_start:lead_end]
                noise_mean = float(np.median(ref_cells))
                noise_std = float(1.4826 * np.median(np.abs(ref_cells - noise_mean)))
                # Update moving baseline ONLY on true quiescent noise (prevents baseline corruption)
                if noise_mean < 0.45:
                    self.baseline_noise_mean = (1.0 - self.alpha_noise) * self.baseline_noise_mean + self.alpha_noise * noise_mean
                    self.baseline_noise_std = (1.0 - self.alpha_noise) * self.baseline_noise_std + self.alpha_noise * min(0.15, noise_std)
            else:
                noise_mean = self.baseline_noise_mean
                noise_std = self.baseline_noise_std

        # Adaptive threshold formula
        base_floor = max(0.40, self.min_breach_energy * 0.88)
        min_thresh = base_floor / max(0.2, self.sensitivity)
        cfar_thresh = noise_mean + effective_factor * max(noise_std, 0.04)
        cfar_thresh = max(min_thresh, cfar_thresh)

        return cfar_thresh, noise_mean

    def update(self, features: FeatureVector) -> Tuple[DetectionState, float, float, Optional[BreachEvent]]:
        """
        Evaluates new feature vector and transitions detection state.

        Returns:
            Tuple of (state, score, cfar_threshold, newly_completed_breach_event)
        """
        score = features.composite_perturbation_score
        curr_time = features.timestamp

        # Handle calibration phase (10-second duration window)
        if self._is_calibrating:
            self._calibration_samples.append(score)
            self.score_history.append(score)
            self.time_history.append(curr_time)
            elapsed = time.time() - self._calibration_start_time
            if (elapsed >= self._calibration_duration_s and len(self._calibration_samples) >= 20) or len(self._calibration_samples) >= max(self._calibration_target_count, 1000):
                arr = np.array(self._calibration_samples)
                settled = arr[len(arr) // 4:] if len(arr) >= 8 else arr
                med = float(np.median(settled))
                mad_std = float(1.4826 * np.median(np.abs(settled - med)))
                self.baseline_noise_mean = min(0.45, med)
                self.baseline_noise_std = min(0.12, mad_std)
                self.score_history.clear()
                for s in settled:
                    self.score_history.append(min(s, self.baseline_noise_mean + 2.0 * self.baseline_noise_std))
                self._is_calibrating = False
                self.state = DetectionState.IDLE
                self._consecutive_over_threshold = 0
                self._perturbation_energy = 0.0
            return DetectionState.IDLE, score, max(0.40, self.baseline_noise_mean + 2.4 * max(self.baseline_noise_std, 0.04)), None

        # Compute adaptive threshold
        cfar_thresh, local_noise = self.calculate_cfar_threshold(score)

        # Record history (prevent target energy from polluting quiescent CFAR reference cells)
        if self.state == DetectionState.IDLE:
            self.score_history.append(score)
        else:
            self.score_history.append(min(score, cfar_thresh * 0.95))
        self.time_history.append(curr_time)

        is_above_thresh = score >= cfar_thresh
        if is_above_thresh:
            self._consecutive_over_threshold = min(
                max(self.breach_window + 5, 25),
                self._consecutive_over_threshold + 1,
            )
            self._perturbation_energy = min(
                10.0,
                self._perturbation_energy + (score - cfar_thresh),
            )
            self._idle_recovery_counter = 0
        else:
            self._consecutive_over_threshold = max(0, self._consecutive_over_threshold - 1)
            if self._consecutive_over_threshold == 0:
                self._perturbation_energy = max(0.0, self._perturbation_energy * 0.70)
            else:
                self._perturbation_energy = max(0.0, self._perturbation_energy * 0.90)

        completed_event: Optional[BreachEvent] = None

        # ==========================================
        # State Machine Transitions
        # ==========================================
        if self.state == DetectionState.IDLE:
            if self._consecutive_over_threshold >= self.perturbation_window or self._perturbation_energy >= 1.5:
                self.state = DetectionState.PERTURBATION
                self._state_transition_time = curr_time
                self._idle_recovery_counter = 0

        elif self.state == DetectionState.PERTURBATION:
            if (self._consecutive_over_threshold >= self.breach_window or (self._consecutive_over_threshold >= 8 and self._perturbation_energy >= 3.0)) and score >= self.min_breach_energy:
                # CONFIRMED TRESPASSER BREACH
                self.state = DetectionState.BREACH_CONFIRMED
                self._state_transition_time = curr_time
                self._event_counter += 1
                self._idle_recovery_counter = 0
                
                # Confidence based on threshold overshoot
                overshoot_ratio = (score / max(1e-3, cfar_thresh))
                confidence = min(99.9, max(65.0, 50.0 + 15.0 * overshoot_ratio))

                self._current_breach_event = BreachEvent(
                    event_id=f"BRCH-{int(curr_time)}-{self._event_counter:03d}",
                    start_time=curr_time,
                    peak_score=score,
                    confidence_percent=confidence,
                    status="ACTIVE",
                )
            elif not is_above_thresh:
                self._idle_recovery_counter += 1
                if self._idle_recovery_counter >= 45 or self._perturbation_energy < 0.1:
                    # RF disturbance subsided without full breach
                    self.state = DetectionState.IDLE
                    self._consecutive_over_threshold = 0
                    self._perturbation_energy = 0.0
                    self._idle_recovery_counter = 0

        elif self.state == DetectionState.BREACH_CONFIRMED:
            if self._current_breach_event:
                if score > self._current_breach_event.peak_score:
                    self._current_breach_event.peak_score = score

            # Once perturbation drops (or max-hold 15s timeout reached for non-static motion), transition to cooldown
            static_held = features.static_presence_score >= cfar_thresh * 0.85
            timed_out = (not static_held) and (curr_time - self._state_transition_time > 15.0)
            if (self._consecutive_over_threshold == 0 and self._perturbation_energy < 0.5) or timed_out:
                if timed_out:
                    self._consecutive_over_threshold = 0
                    self._perturbation_energy = 0.0
                    self.baseline_noise_mean = min(0.45, max(self.baseline_noise_mean, score * 0.85))
                self.state = DetectionState.COOLDOWN
                self._state_transition_time = curr_time
                self._idle_recovery_counter = 0

        elif self.state == DetectionState.COOLDOWN:
            # Re-check if new sustained breach occurs during cooldown
            if self._consecutive_over_threshold >= self.perturbation_window and score >= self.min_breach_energy:
                self.state = DetectionState.BREACH_CONFIRMED
                self._consecutive_over_threshold = self.breach_window
                self._idle_recovery_counter = 0
            elif not is_above_thresh:
                self._idle_recovery_counter += 1
                if self._idle_recovery_counter >= 25:
                    # Recovery complete -> return to IDLE
                    self.state = DetectionState.IDLE
                    self._perturbation_energy = 0.0
                    self._idle_recovery_counter = 0
                    if self._current_breach_event:
                        self._current_breach_event.end_time = curr_time
                        self._current_breach_event.duration_sec = max(
                            0.1, curr_time - self._current_breach_event.start_time
                        )
                        self._current_breach_event.status = "RESOLVED"
                        completed_event = self._current_breach_event
                        self._current_breach_event = None

        return self.state, score, cfar_thresh, completed_event

    def set_sensitivity(self, sensitivity: float):
        """Update sensitivity multiplier."""
        self.sensitivity = max(0.1, min(5.0, sensitivity))

    def reset(self):
        """Reset state machine and histories."""
        self.score_history.clear()
        self.time_history.clear()
        self.state = DetectionState.IDLE
        self._consecutive_over_threshold = 0
        self._current_breach_event = None
