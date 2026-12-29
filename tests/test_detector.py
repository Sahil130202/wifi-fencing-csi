"""
Benchmark & Defense Reliability Tests for WiFi Fencing Tripwire Detector.
Tests: Zero False Alarm under static noise, 100% Recall on Human Crossing, and Glitch Rejection.
"""

import time
import numpy as np
import pytest

from engine.preprocessor import CSIPreprocessor
from engine.feature_extractor import CSIFeatureExtractor
from engine.detector import IntrusionDetector, DetectionState
from simulator.csi_simulator import CSISimulator


def test_zero_false_alarms_under_static_channel():
    """
    Ensures that under static baseline multipath with thermal noise,
    the system produces 0 false positive breach alerts over 2,000 frames (20 seconds).
    """
    sim = CSISimulator(sample_rate_hz=100.0, subcarrier_count=64)
    preprocessor = CSIPreprocessor(100.0, 64)
    extractor = CSIFeatureExtractor(60, 100.0, 64)
    # Settle signal processing rolling buffers
    for _ in range(50):
        frame = sim.generate_frame()
        c_a, s_p, f_a = preprocessor.process(frame)
        extractor.extract(frame.timestamp, c_a, s_p, f_a)

    detector = IntrusionDetector(
        guard_cells=15,
        training_cells=40,
        threshold_factor=2.4,
        perturbation_window=5,
        breach_window=14,
        min_breach_energy=0.45,
    )

    breaches = 0
    for _ in range(2000):
        frame = sim.generate_frame()
        cleaned_amps, sanitized_phases, filtered_amps = preprocessor.process(frame)
        features = extractor.extract(frame.timestamp, cleaned_amps, sanitized_phases, filtered_amps)
        state, score, thresh, completed_event = detector.update(features)

        if state == DetectionState.BREACH_CONFIRMED or completed_event is not None:
            breaches += 1

    assert breaches == 0, f"Expected 0 false alarm breaches on clean channel, but got {breaches}"


def test_walk_intrusion_detection():
    """
    Verifies that a standard human walk (1.25 m/s) across the beam
    is reliably detected and logged as a breach.
    """
    sim = CSISimulator(sample_rate_hz=100.0, subcarrier_count=64)
    preprocessor = CSIPreprocessor(100.0, 64)
    extractor = CSIFeatureExtractor(60, 100.0, 64)
    for _ in range(50):
        frame = sim.generate_frame()
        c_a, s_p, f_a = preprocessor.process(frame)
        extractor.extract(frame.timestamp, c_a, s_p, f_a)

    detector = IntrusionDetector(
        guard_cells=15,
        training_cells=40,
        threshold_factor=2.4,
        perturbation_window=5,
        breach_window=14,
        min_breach_energy=0.45,
    )

    # Let baseline settle
    for _ in range(50):
        frame = sim.generate_frame()
        c_a, s_p, f_a = preprocessor.process(frame)
        feat = extractor.extract(frame.timestamp, c_a, s_p, f_a)
        detector.update(feat)

    # Trigger walk intrusion
    sim.trigger_intrusion("walk")

    detected_breach = False
    for _ in range(500): # 5 seconds
        frame = sim.generate_frame()
        c_a, s_p, f_a = preprocessor.process(frame)
        feat = extractor.extract(frame.timestamp, c_a, s_p, f_a)
        state, score, thresh, completed_event = detector.update(feat)

        if state == DetectionState.BREACH_CONFIRMED:
            detected_breach = True
            break

    assert detected_breach, "Failed to detect human walk across virtual fence"


def test_run_intrusion_detection():
    """
    Verifies that a fast runner (3.2 m/s) across the beam is detected.
    """
    sim = CSISimulator(sample_rate_hz=100.0, subcarrier_count=64)
    preprocessor = CSIPreprocessor(100.0, 64)
    extractor = CSIFeatureExtractor(60, 100.0, 64)
    for _ in range(50):
        frame = sim.generate_frame()
        c_a, s_p, f_a = preprocessor.process(frame)
        extractor.extract(frame.timestamp, c_a, s_p, f_a)

    detector = IntrusionDetector(
        guard_cells=15,
        training_cells=40,
        threshold_factor=2.4,
        perturbation_window=5,
        breach_window=14,
        min_breach_energy=0.45,
    )

    # Settle baseline
    for _ in range(50):
        frame = sim.generate_frame()
        c_a, s_p, f_a = preprocessor.process(frame)
        feat = extractor.extract(frame.timestamp, c_a, s_p, f_a)
        detector.update(feat)

    # Trigger fast run
    sim.trigger_intrusion("run")

    detected_breach = False
    for _ in range(300):
        frame = sim.generate_frame()
        c_a, s_p, f_a = preprocessor.process(frame)
        feat = extractor.extract(frame.timestamp, c_a, s_p, f_a)
        state, score, thresh, completed_event = detector.update(feat)

        if state == DetectionState.BREACH_CONFIRMED:
            detected_breach = True
            break

    assert detected_breach, "Failed to detect fast intruder running across virtual fence"


def test_crawl_intrusion_detection():
    """
    Verifies that a slow stealth intruder (crawling at 0.45 m/s) is reliably detected.
    """
    sim = CSISimulator(sample_rate_hz=100.0, subcarrier_count=64)
    preprocessor = CSIPreprocessor(100.0, 64)
    extractor = CSIFeatureExtractor(60, 100.0, 64)
    for _ in range(50):
        frame = sim.generate_frame()
        c_a, s_p, f_a = preprocessor.process(frame)
        extractor.extract(frame.timestamp, c_a, s_p, f_a)

    detector = IntrusionDetector(
        guard_cells=15,
        training_cells=40,
        threshold_factor=2.4,
        perturbation_window=5,
        breach_window=14,
        min_breach_energy=0.45,
    )

    # Settle baseline
    for _ in range(50):
        frame = sim.generate_frame()
        c_a, s_p, f_a = preprocessor.process(frame)
        feat = extractor.extract(frame.timestamp, c_a, s_p, f_a)
        detector.update(feat)

    # Trigger crawl
    sim.trigger_intrusion("crawl")

    detected_breach = False
    for _ in range(1500):
        frame = sim.generate_frame()
        c_a, s_p, f_a = preprocessor.process(frame)
        feat = extractor.extract(frame.timestamp, c_a, s_p, f_a)
        state, score, thresh, completed_event = detector.update(feat)

        if state == DetectionState.BREACH_CONFIRMED:
            detected_breach = True
            break

    assert detected_breach, "Failed to detect slow stealth crawling intruder"


def test_transient_rf_glitch_rejection():
    """
    Verifies that a single transient RF glitch or brief noise burst does not cause a false breach alarm.
    """
    sim = CSISimulator(sample_rate_hz=100.0, subcarrier_count=64)
    preprocessor = CSIPreprocessor(100.0, 64)
    extractor = CSIFeatureExtractor(60, 100.0, 64)
    detector = IntrusionDetector(
        guard_cells=15,
        training_cells=40,
        threshold_factor=2.4,
        perturbation_window=5,
        breach_window=14,
        min_breach_energy=0.45,
    )

    # Settle baseline
    for _ in range(100):
        frame = sim.generate_frame()
        c_a, s_p, f_a = preprocessor.process(frame)
        feat = extractor.extract(frame.timestamp, c_a, s_p, f_a)
        detector.update(feat)

    # Trigger high-speed glitch
    sim.trigger_intrusion("glitch")

    breached = False
    for _ in range(60):
        frame = sim.generate_frame()
        c_a, s_p, f_a = preprocessor.process(frame)
        feat = extractor.extract(frame.timestamp, c_a, s_p, f_a)
        state, score, thresh, completed_event = detector.update(feat)

        if state == DetectionState.BREACH_CONFIRMED:
            breached = True

    assert not breached, "Transient RF glitch incorrectly triggered BREACH_CONFIRMED"


def test_hybrid_static_presence_detection():
    """
    Verifies that after empty-beam baseline calibration, a completely stationary
    person blocking/standing in the beam triggers BREACH_CONFIRMED via static presence
    and recovers to IDLE once the obstruction leaves.
    """
    from engine.csi_parser import CSIFrame

    preprocessor = CSIPreprocessor(100.0, 64)
    extractor = CSIFeatureExtractor(60, 100.0, 64)
    detector = IntrusionDetector(
        guard_cells=15,
        training_cells=40,
        threshold_factor=2.8,
        perturbation_window=6,
        breach_window=14,
        min_breach_energy=0.55,
    )

    rng = np.random.default_rng(42)
    base_amp = 20.0 + 5.0 * np.sin(np.linspace(0, 2 * np.pi, 64))
    base_phase = np.linspace(-0.5, 0.5, 64)
    t = time.time()

    def make_frame(amp_vec: np.ndarray, rssi_val: float, idx: int) -> CSIFrame:
        noisy_amp = np.maximum(1.0, amp_vec + rng.normal(0, 0.15, 64))
        noisy_phase = base_phase + rng.normal(0, 0.01, 64)
        return CSIFrame(
            timestamp=t + idx * 0.01,
            rssi=rssi_val + float(rng.normal(0, 0.25)),
            noise_floor=-95.0,
            channel=10,
            subcarrier_count=64,
            raw_amplitudes=noisy_amp,
            raw_phases=noisy_phase,
            complex_csi=noisy_amp * np.exp(1j * noisy_phase),
            mac_address="E8:48:B8:5A:69:A3",
            sequence_number=idx,
        )

    # 1. Calibrate empty beam
    extractor.start_baseline_capture()
    detector.start_calibration(num_samples=60, duration_seconds=0.0)
    idx = 0
    for _ in range(80):
        frame = make_frame(base_amp, -40.0, idx)
        idx += 1
        c_a, s_p, f_a = preprocessor.process(frame)
        feat = extractor.extract(frame.timestamp, c_a, s_p, f_a, rssi=frame.rssi)
        was_cal = detector._is_calibrating
        detector.update(feat)
        if was_cal and not detector._is_calibrating:
            extractor.finish_baseline_capture()
    if extractor._capturing_static_baseline:
        extractor.finish_baseline_capture()
    assert not detector._is_calibrating

    # 2. Verify empty beam stays IDLE with near-zero static score
    for _ in range(100):
        frame = make_frame(base_amp, -40.0, idx)
        idx += 1
        c_a, s_p, f_a = preprocessor.process(frame)
        feat = extractor.extract(frame.timestamp, c_a, s_p, f_a, rssi=frame.rssi)
        state, score, thresh, _ = detector.update(feat)
        assert feat.static_presence_score < 0.2
        assert state != DetectionState.BREACH_CONFIRMED

    # 3. Stationary person stands in the beam (frequency-selective distortion + -6.0 dB shadowing, zero motion)
    standing_amp = base_amp + 8.0 * np.cos(np.linspace(0, 4 * np.pi, 64))
    detected_static_breach = False
    for _ in range(120):
        frame = make_frame(standing_amp, -46.0, idx)
        idx += 1
        c_a, s_p, f_a = preprocessor.process(frame)
        feat = extractor.extract(frame.timestamp, c_a, s_p, f_a, rssi=frame.rssi)
        state, score, thresh, _ = detector.update(feat)
        if state == DetectionState.BREACH_CONFIRMED and feat.static_presence_score >= 0.6:
            assert feat.detection_mode in ("STATIC_PRESENCE", "HYBRID")
            detected_static_breach = True

    assert detected_static_breach, "Failed to detect stationary person standing in the beam"

    # 4. Person leaves -> clean recovery back to IDLE
    recovered_idle = False
    for _ in range(150):
        frame = make_frame(base_amp, -40.0, idx)
        idx += 1
        c_a, s_p, f_a = preprocessor.process(frame)
        feat = extractor.extract(frame.timestamp, c_a, s_p, f_a, rssi=frame.rssi)
        state, score, thresh, _ = detector.update(feat)
        if state == DetectionState.IDLE:
            recovered_idle = True

    assert recovered_idle, "Failed to recover to IDLE after stationary person exited the beam"


