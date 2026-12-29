"""
FastAPI Server REST API & SystemManager Route Integration Tests.
"""

import pytest
from server.app import get_status, set_sensitivity, trigger_simulation, get_events, set_mode, calibrate, ModeRequest, TriggerRequest, SensitivityRequest
from server.app import manager


@pytest.fixture(autouse=True)
def run_around_tests():
    manager.set_source_mode("simulator")
    manager.reset()
    yield
    manager.reset()


@pytest.mark.anyio
async def test_api_status_endpoint():
    data = await get_status()
    assert "is_running" in data
    assert data["source_mode"] == "simulator"
    assert "current_state" in data
    assert "fps" in data
    assert "sensitivity" in data


@pytest.mark.anyio
async def test_api_sensitivity_endpoint():
    req = SensitivityRequest(sensitivity=1.5)
    data = await set_sensitivity(req)
    assert data["status"] == "updated"
    assert data["sensitivity"] == 1.5


@pytest.mark.anyio
async def test_api_trigger_simulation_endpoint():
    req = TriggerRequest(mode="walk")
    data = await trigger_simulation(req)
    assert data["status"] == "triggered"
    assert data["mode"] == "walk"


@pytest.mark.anyio
async def test_api_calibrate_endpoint():
    data = await calibrate()
    assert data["status"] == "calibrating"


@pytest.mark.anyio
async def test_api_events_endpoint():
    events = await get_events(limit=10)
    assert isinstance(events, list)


@pytest.mark.anyio
async def test_api_mode_switch():
    req = ModeRequest(mode="simulator")
    data = await set_mode(req)
    assert data["status"] == "success"
    assert data["mode"] == "simulator"
