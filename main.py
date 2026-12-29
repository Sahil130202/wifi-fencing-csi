#!/usr/bin/env python3
"""
Wi-Fi Fencing - Defense-Grade CSI Intrusion Detection & Perimeter Surveillance System.
Entrypoint CLI runner.
"""

import argparse
import os
import sys
import uvicorn
import yaml
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.yaml"


def load_config():
    if CONFIG_PATH.exists():
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            return yaml.safe_load(f)
    return {}


def main():
    parser = argparse.ArgumentParser(
        description="Wi-Fi Fencing: Defense-Grade CSI Intrusion Detection System"
    )
    parser.add_argument(
        "--mode",
        choices=["simulator", "serial", "udp"],
        default=None,
        help="Override input source mode (simulator / serial / udp)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8000,
        help="Web Server Port (default: 8000)",
    )
    parser.add_argument(
        "--host",
        type=str,
        default="0.0.0.0",
        help="Web Server Host (default: 0.0.0.0)",
    )
    parser.add_argument(
        "--serial-port",
        type=str,
        default=None,
        help="ESP32 serial port (e.g., COM3, /dev/ttyUSB0, or /dev/cu.usbserial-xxx)",
    )
    parser.add_argument(
        "--udp-port",
        type=int,
        default=None,
        help="Raspberry Pi Nexmon CSI UDP port (default: 5555)",
    )

    args = parser.parse_args()
    config = load_config()

    if args.mode:
        config.setdefault("system", {})["source_mode"] = args.mode
        os.environ["WIFI_FENCING_MODE"] = args.mode
    if args.serial_port:
        config.setdefault("system", {}).setdefault("serial", {})["port"] = args.serial_port
        os.environ["WIFI_FENCING_SERIAL_PORT"] = args.serial_port
    if args.udp_port is not None:
        config.setdefault("system", {}).setdefault("udp", {})["port"] = args.udp_port
        os.environ["WIFI_FENCING_UDP_PORT"] = str(args.udp_port)

    print("=" * 70)
    print(" 🛡️  DRDO WI-FI FENCING: TACTICAL PERIMETER DEFENSE SYSTEM")
    print("=" * 70)
    print(f" • Mode:        {config.get('system', {}).get('source_mode', 'simulator').upper()}")
    print(f" • Sample Rate: {config.get('system', {}).get('sample_rate_hz', 100)} Hz")
    print(f" • Subcarriers: {config.get('system', {}).get('subcarrier_count', 64)}")
    print(f" • Dashboard:   http://localhost:{args.port}")
    print("=" * 70)
    print(" Launching Tactical Server...\n")

    uvicorn.run("server.app:app", host=args.host, port=args.port, reload=False)


if __name__ == "__main__":
    main()
