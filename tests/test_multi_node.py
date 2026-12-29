"""
Unit & Integration Tests for Multi-Receiver Wireless UDP Sectors and 3D Topologies.
"""

import json
import socket
import pytest
from fastapi import HTTPException

from engine.csi_parser import CSIParser
from engine.detector import DetectionState
from server.app import TopologyRequest, set_topology, manager
from server.manager import SystemManager


def test_parser_node_id_and_esp32_iq_json():
    """Verifies JSON parser extracts node_id and decodes esp32_iq hardware payload cleanly."""
    parser = CSIParser(default_subcarrier_count=64)
    iq = [14, -32, 0, 0] + [12, -8] * 62  # 128 ints with ESP32 first_word header
    payload = json.dumps({
        "node_id": "RX2",
        "seq": 42,
        "rssi": -41,
        "noise": -95,
        "channel": 10,
        "mac": "E8:48:B8:5A:69:A3",
        "esp32_iq": 1,
        "csi": iq,
    })
    frame = parser.parse_packet(payload)
    assert frame is not None
    assert frame.node_id == "RX2"
    assert frame.channel == 10
    assert frame.rssi == -41.0
    assert frame.subcarrier_count == 64
    # first_word [14, -32] was stripped/interpolated rather than kept as outlier magnitude ~34.9
    assert frame.raw_amplitudes[0] < 20.0


def test_dual_sector_opposite_localization():
    """Verifies Opposite Arch (-x | 0 | +x) localization across RX1 and RX2."""
    mgr = SystemManager({})
    mgr.set_topology("opposite")
    s1 = mgr._get_or_create_sector("RX1")
    s2 = mgr._get_or_create_sector("RX2")

    s1.current_state = DetectionState.IDLE
    s2.current_state = DetectionState.IDLE
    assert mgr.compute_localized_zone() == "PERIMETER SECURE"

    s1.current_state = DetectionState.BREACH_CONFIRMED
    s2.current_state = DetectionState.IDLE
    assert mgr.compute_localized_zone() == "LEFT WING (-x to 0)"

    s1.current_state = DetectionState.IDLE
    s2.current_state = DetectionState.BREACH_CONFIRMED
    assert mgr.compute_localized_zone() == "RIGHT WING (0 to +x)"

    s1.current_state = DetectionState.BREACH_CONFIRMED
    s2.current_state = DetectionState.PERTURBATION
    assert mgr.compute_localized_zone() == "CENTER / BOTH WINGS (-x & +x)"


def test_dual_sector_collinear_localization():
    """Verifies Collinear Cascaded (0 -> +x -> x+n) localization across RX1 and RX2."""
    mgr = SystemManager({})
    mgr.set_topology("collinear")
    s1 = mgr._get_or_create_sector("RX1")
    s2 = mgr._get_or_create_sector("RX2")

    s1.current_state = DetectionState.BREACH_CONFIRMED
    s2.current_state = DetectionState.BREACH_CONFIRMED
    assert mgr.compute_localized_zone() == "NEAR ZONE (0 to +x)"

    s1.current_state = DetectionState.IDLE
    s2.current_state = DetectionState.BREACH_CONFIRMED
    assert mgr.compute_localized_zone() == "FAR ZONE (+x to +(x+n))"

    s1.current_state = DetectionState.BREACH_CONFIRMED
    s2.current_state = DetectionState.IDLE
    assert mgr.compute_localized_zone() == "NEAR NODE (+x)"


@pytest.mark.anyio
async def test_api_topology_endpoint():
    """Verifies /api/topology switches modes and rejects invalid topologies."""
    manager.reset()
    res = await set_topology(TopologyRequest(topology="collinear"))
    assert res["status"] == "updated"
    assert res["topology"] == "collinear"

    res2 = await set_topology(TopologyRequest(topology="opposite"))
    assert res2["topology"] == "opposite"

    with pytest.raises(HTTPException) as exc:
        await set_topology(TopologyRequest(topology="invalid_topo"))
    assert exc.value.status_code == 400


def test_udp_hello_discovery_handshake():
    """Verifies UDP HELLO:<node_id> triggers ACK_HOST reply and registers peer sector."""
    mgr = SystemManager({})
    srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    srv.bind(("127.0.0.1", 0))
    cli = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    cli.bind(("127.0.0.1", 0))
    cli.settimeout(1.0)
    try:
        mgr._udp_sock = srv
        frame = mgr._handle_udp_datagram(b"HELLO:RX2", cli.getsockname())
        assert frame is None
        assert "RX2" in mgr.sectors
        assert mgr._udp_peers["RX2"] == cli.getsockname()
        reply, _ = cli.recvfrom(1024)
        assert reply == b"ACK_HOST"
    finally:
        srv.close()
        cli.close()


def test_resolve_serial_port_windows(monkeypatch):
    """Verifies Windows explicit COM ports and auto/Unix-path fallback via list_ports."""
    import sys
    import types
    from server import manager as mgr_mod

    mgr = SystemManager({})
    monkeypatch.setattr(mgr_mod.sys, "platform", "win32")

    # Explicit COM port should pass through untouched
    assert mgr._resolve_serial_port("COM5") == "COM5"
    assert mgr._resolve_serial_port(r"\\.\COM12") == r"\\.\COM12"

    # Mock serial.tools.list_ports.comports() preferring USB-UART bridge
    fake_p1 = types.SimpleNamespace(device="COM1", description="Communications Port", hwid="", manufacturer="")
    fake_p2 = types.SimpleNamespace(
        device="COM7",
        description="Silicon Labs CP210x USB to UART Bridge",
        hwid="USB VID:PID=10C4:EA60",
        manufacturer="Silicon Labs",
    )
    fake_list_ports = types.ModuleType("serial.tools.list_ports")
    fake_list_ports.comports = lambda: [fake_p1, fake_p2]
    fake_tools = types.ModuleType("serial.tools")
    fake_tools.list_ports = fake_list_ports
    fake_serial = types.ModuleType("serial")
    fake_serial.tools = fake_tools

    monkeypatch.setitem(sys.modules, "serial", fake_serial)
    monkeypatch.setitem(sys.modules, "serial.tools", fake_tools)
    monkeypatch.setitem(sys.modules, "serial.tools.list_ports", fake_list_ports)

    assert mgr._resolve_serial_port("auto") == "COM7"
    assert mgr._resolve_serial_port("/dev/cu.usbserial-0001") == "COM7"


def test_load_config_env_overrides(monkeypatch):
    """Verifies CLI env overrides propagate into server.app.load_config()."""
    from server.app import load_config

    monkeypatch.setenv("WIFI_FENCING_MODE", "udp")
    monkeypatch.setenv("WIFI_FENCING_SERIAL_PORT", "COM9")
    monkeypatch.setenv("WIFI_FENCING_UDP_PORT", "6000")

    cfg = load_config()
    assert cfg["system"]["source_mode"] == "udp"
    assert cfg["system"]["serial"]["port"] == "COM9"
    assert cfg["system"]["udp"]["port"] == 6000
