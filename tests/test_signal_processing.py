"""
Unit & Integration Tests for WiFi Fencing Signal Processing and Detection Core.
"""

import numpy as np
import pytest
import time

from engine.csi_parser import CSIParser, CSIFrame
from engine.preprocessor import CSIPreprocessor
from engine.feature_extractor import CSIFeatureExtractor
from engine.detector import IntrusionDetector, DetectionState
from simulator.csi_simulator import CSISimulator


def test_csi_parser_json():
    parser = CSIParser(default_subcarrier_count=64)
    json_line = '{"rssi": -45.0, "noise": -92.0, "channel": 6, "csi": [10, 5, -12, 8, 15, -3, 9, 2]}'
    frame = parser.parse_line(json_line)
    
    assert frame is not None
    assert frame.rssi == -45.0
    assert frame.channel == 6
    assert frame.subcarrier_count == 4
    assert len(frame.raw_amplitudes) == 4
    assert len(frame.raw_phases) == 4


def test_csi_parser_esp32_csv():
    parser = CSIParser(default_subcarrier_count=64)
    csv_line = (
        "CSI_DATA,1,100,24:0A:C4:00:11:22,-48,11,1,0,0,0,0,0,0,0,0,-95,1,6,0,1234567,1,128,0,8,0,"
        "[10,20,-15,25,30,-5,12,8]"
    )
    frame = parser.parse_line(csv_line)
    
    assert frame is not None
    assert frame.rssi == -48.0
    assert frame.channel == 6
    assert frame.subcarrier_count == 4
    assert frame.sequence_number == 100


def test_csi_parser_nexmon_binary():
    import struct
    parser = CSIParser(default_subcarrier_count=64)
    
    # Construct synthetic Nexmon binary packet:
    # 4B magic (0x11111111) + 6B MAC + 2B seq + 2B core + 2B chanspec + 2B chip + 64*4B IQ payload
    magic = b"\x11\x11\x11\x11"
    mac = b"\xb8\x27\xeb\x11\x22\x33"
    seq = 42
    core = 1
    chanspec = 0x1006 # Channel 6
    chip = 0x4345
    header = magic + mac + struct.pack("<HHHH", seq, core, chanspec, chip)
    
    # 64 subcarriers of (int16 Real, int16 Imaginary)
    iq_data = []
    for k in range(64):
        iq_data.extend([k * 10, -k * 5])
    payload = struct.pack(f"<{len(iq_data)}h", *iq_data)
    
    raw_packet = header + payload
    frame = parser.parse_packet(raw_packet)
    
    assert frame is not None
    assert frame.channel == 6
    assert frame.subcarrier_count == 64
    assert frame.sequence_number == 42
    assert frame.mac_address == "B8:27:EB:11:22:33"
    assert len(frame.raw_amplitudes) == 64
    assert len(frame.raw_phases) == 64


def test_preprocessor_pipeline():
    preprocessor = CSIPreprocessor(
        sample_rate_hz=100.0,
        subcarrier_count=64,
        enable_agc_debiasing=True,
        enable_phase_sanitization=True,
        enable_bandpass=True,
    )

    # Generate synthetic noisy frame
    raw_amps = np.random.uniform(20.0, 30.0, 64)
    raw_phases = np.linspace(-np.pi, np.pi, 64) + np.random.normal(0, 0.1, 64)
    complex_csi = raw_amps * np.exp(1j * raw_phases)

    frame = CSIFrame(
        timestamp=time.time(),
        rssi=-50.0,
        noise_floor=-95.0,
        channel=6,
        subcarrier_count=64,
        raw_amplitudes=raw_amps,
        raw_phases=raw_phases,
        complex_csi=complex_csi,
    )

    cleaned_amps, sanitized_phases, filtered_amps = preprocessor.process(frame)

    assert len(cleaned_amps) == 64
    assert len(sanitized_phases) == 64
    assert len(filtered_amps) == 64
    # Sanitized phase slope should be close to 0
    slope, _ = np.polyfit(np.arange(64), sanitized_phases, 1)
    assert abs(slope) < 0.1


def test_feature_extractor_and_pca():
    extractor = CSIFeatureExtractor(
        window_size=30,
        sample_rate_hz=100.0,
        subcarrier_count=32,
    )

    for i in range(40):
        # Inject sinusoidal movement perturbation
        pert = np.sin(2 * np.pi * 3.0 * i / 100.0) * 5.0
        amps = np.full(32, 25.0) + pert + np.random.normal(0, 0.1, 32)
        phases = np.zeros(32)

        feat = extractor.extract(
            timestamp=time.time() + i * 0.01,
            cleaned_amps=amps,
            sanitized_phases=phases,
            filtered_amps=amps,
        )

    assert feat.composite_perturbation_score > 0.0
    assert len(feat.subcarrier_amplitudes) == 32


def test_intrusion_detector_breach_trigger():
    detector = IntrusionDetector(
        guard_cells=5,
        training_cells=15,
        threshold_factor=2.0,
        perturbation_window=3,
        breach_window=6,
        min_breach_energy=0.5,
    )

    # 1. Feed baseline clear noise
    for i in range(40):
        dummy_feat = CSIFeatureExtractor(30, 100.0, 16).extract(
            timestamp=time.time() + i * 0.01,
            cleaned_amps=np.full(16, 20.0),
            sanitized_phases=np.zeros(16),
            filtered_amps=np.full(16, 20.0),
        )
        dummy_feat.composite_perturbation_score = 0.05 + np.random.normal(0, 0.01)
        state, score, thresh, breach = detector.update(dummy_feat)
        assert state == DetectionState.IDLE

    # 2. Inject strong intrusion perturbation
    breached = False
    for i in range(40, 60):
        dummy_feat = CSIFeatureExtractor(30, 100.0, 16).extract(
            timestamp=time.time() + i * 0.01,
            cleaned_amps=np.full(16, 20.0),
            sanitized_phases=np.zeros(16),
            filtered_amps=np.full(16, 20.0),
        )
        dummy_feat.composite_perturbation_score = 3.5 # Strong human perturbation spike
        state, score, thresh, breach = detector.update(dummy_feat)
        if state == DetectionState.BREACH_CONFIRMED:
            breached = True

    assert breached, "Expected BREACH_CONFIRMED state upon strong intrusion signal"


def test_simulator_walk_through():
    sim = CSISimulator(sample_rate_hz=100.0, subcarrier_count=64)
    sim.trigger_intrusion("walk")

    # Run for 2.5 seconds (250 frames)
    max_score = 0.0
    preprocessor = CSIPreprocessor(100.0, 64)
    extractor = CSIFeatureExtractor(60, 100.0, 64)

    for _ in range(250):
        frame = sim.generate_frame()
        cleaned_amps, sanitized_phases, filtered_amps = preprocessor.process(frame)
        feat = extractor.extract(frame.timestamp, cleaned_amps, sanitized_phases, filtered_amps)
        if feat.composite_perturbation_score > max_score:
            max_score = feat.composite_perturbation_score

    assert max_score > 1.0, f"Simulator walk-through perturbation peak was {max_score:.2f}, expected > 1.0"
