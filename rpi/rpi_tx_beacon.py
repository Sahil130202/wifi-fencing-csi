#!/usr/bin/env python3
"""
Raspberry Pi TX Beacon / Packet Generator.
Transmits continuous periodic packets (100 Hz) to form the active virtual fence between TX and RX.
"""

import argparse
import socket
import time
import os

def run_udp_beacon(target_ip: str, target_port: int, rate_hz: float = 100.0):
    """
    Broadcasts UDP beacon packets at a fixed frequency (e.g., 100 Hz).
    """
    print(f"==================================================")
    print(f" WiFi Fencing - TX Beacon Transmitter")
    print(f" Target RX:  {target_ip}:{target_port}")
    print(f" Frame Rate: {rate_hz:.1f} Hz (Period: {1000.0/rate_hz:.2f} ms)")
    print(f"==================================================")

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)

    interval = 1.0 / rate_hz
    seq = 0
    start_time = time.time()

    try:
        next_tick = time.time()
        while True:
            seq += 1
            payload = f"WIFI_FENCE_BEACON_SEQ_{seq}_{time.time():.6f}".encode("utf-8")
            sock.sendto(payload, (target_ip, target_port))

            next_tick += interval
            sleep_dur = next_tick - time.time()
            if sleep_dur > 0:
                time.sleep(sleep_dur)
            else:
                # Catch up if lagging
                next_tick = time.time()

            if seq % int(rate_hz) == 0:
                elapsed = time.time() - start_time
                actual_rate = seq / max(1e-3, elapsed)
                print(f"[TX Beacon] Sent {seq} beacons | Actual Rate: {actual_rate:.1f} Hz")

    except KeyboardInterrupt:
        print("\nStopping TX Beacon...")
    finally:
        sock.close()


def main():
    parser = argparse.ArgumentParser(description="WiFi Fencing TX Beacon Generator")
    parser.add_argument("--target-ip", type=str, default="192.168.4.1", help="Target RX IP or broadcast IP (default: 192.168.4.1)")
    parser.add_argument("--port", type=int, default=5555, help="Target UDP port (default: 5555)")
    parser.add_argument("--rate", type=float, default=100.0, help="Beacon transmission rate in Hz (default: 100.0)")
    args = parser.parse_args()

    run_udp_beacon(args.target_ip, args.port, rate_hz=args.rate)


if __name__ == "__main__":
    main()
