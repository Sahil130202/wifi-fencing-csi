"""
Unit & Integration Tests for 3D Island Physics Simulation Engine & REST API.
"""

import pytest
import numpy as np
import time

from simulator.island_physics_engine import IslandPhysicsEngine, Vector3D
from engine.preprocessor import CSIPreprocessor
from engine.feature_extractor import CSIFeatureExtractor
from engine.detector import IntrusionDetector, DetectionState
from server.app import get_island_config, set_island_config, set_node_position, trigger_3d_intruder
from server.app import IslandConfigRequest, NodePositionRequest, Intruder3DRequest
from server.app import manager


def test_island_physics_static_generation():
    engine = IslandPhysicsEngine(sample_rate_hz=100.0, subcarrier_count=64)
    frame = engine.step_simulation()
    
    assert frame is not None
    assert frame.subcarrier_count == 64
    assert len(frame.raw_amplitudes) == 64
    assert len(frame.raw_phases) == 64
    assert frame.rssi < -30.0
    assert frame.noise_floor == -95.0


def test_island_physics_parameters_update():
    engine = IslandPhysicsEngine(sample_rate_hz=100.0, subcarrier_count=64)
    engine.set_island_parameters(radius_m=85.0, elevation_m=15.0, fog_density=0.6, rain_intensity=0.4)
    
    state = engine.get_island_state()
    assert state["island_radius"] == 85.0
    assert state["terrain_elevation"] == 15.0
    assert state["fog_density"] == 0.6
    assert state["rain_intensity"] == 0.4


def test_island_physics_node_position_update():
    engine = IslandPhysicsEngine(sample_rate_hz=100.0, subcarrier_count=64)
    engine.update_node_position("TX-01", x=-25.0, y=5.0, z=3.0, freq_ghz=5.180)
    
    state = engine.get_island_state()
    tx_node = state["nodes"]["TX-01"]
    assert tx_node["x"] == -25.0
    assert tx_node["y"] == 5.0
    assert tx_node["z"] == 3.0
    assert tx_node["freq_ghz"] == 5.180


def test_island_physics_3d_walk_crossing():
    engine = IslandPhysicsEngine(sample_rate_hz=100.0, subcarrier_count=64)
    preprocessor = CSIPreprocessor(100.0, 64)
    extractor = CSIFeatureExtractor(60, 100.0, 64)

    # Warm up rolling filters
    for _ in range(50):
        frame = engine.step_simulation()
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
        frame = engine.step_simulation()
        c_a, s_p, f_a = preprocessor.process(frame)
        feat = extractor.extract(frame.timestamp, c_a, s_p, f_a)
        detector.update(feat)

    # Trigger 3D walk infiltration across fence
    engine.trigger_3d_intrusion(mode="walk", start_pos=(0.0, -6.0, 0.0), target_pos=(0.0, 6.0, 0.0), speed=1.25)

    detected_breach = False
    for _ in range(1200):
        frame = engine.step_simulation()
        c_a, s_p, f_a = preprocessor.process(frame)
        feat = extractor.extract(frame.timestamp, c_a, s_p, f_a)
        state, score, thresh, completed_event = detector.update(feat)

        if state == DetectionState.BREACH_CONFIRMED:
            detected_breach = True
            break

    assert detected_breach, "3D Island physics walk failed to trigger BREACH_CONFIRMED"


@pytest.mark.anyio
async def test_island_api_endpoints():
    # 1. Test GET /api/island/config
    config_data = await get_island_config()
    assert "island_radius" in config_data
    assert "nodes" in config_data
    assert "sectors" in config_data

    # 2. Test POST /api/island/config
    cfg_req = IslandConfigRequest(island_radius=70.0, terrain_elevation=12.0, fog_density=0.3, rain_intensity=0.1)
    updated_cfg = await set_island_config(cfg_req)
    assert updated_cfg["status"] == "updated"
    assert updated_cfg["island"]["island_radius"] == 70.0

    # 3. Test POST /api/island/node
    node_req = NodePositionRequest(node_id="TX-01", x=-20.0, y=0.0, z=2.0, freq_ghz=2.437)
    updated_node = await set_node_position(node_req)
    assert updated_node["status"] == "updated"
    assert updated_node["node_id"] == "TX-01"

    # 4. Test POST /api/island/intruder
    intruder_req = Intruder3DRequest(mode="run", speed=3.2, start_x=0.0, start_y=-5.0, target_x=0.0, target_y=5.0)
    triggered = await trigger_3d_intruder(intruder_req)
    assert triggered["status"] == "triggered"
    assert triggered["mode"] == "run"
