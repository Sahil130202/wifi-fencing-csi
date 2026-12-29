#!/usr/bin/env python3
"""
Raspberry Pi Nexmon CSI Forwarder / Extractor.
Captures Nexmon raw CSI UDP packets on the Pi and forwards them to the Defense System,
or reads from tcpdump / raw socket interface.
"""

import argparse
import socket
import sys
import time

def run_forwarder(listen_port: int, target_host: str, target_port: int, buffer_size: int = 4096):
    """
    Listens for Nexmon CSI packets on local UDP port and forwards to target processing server.
    """
    print(f"==================================================")
    print(f" Raspberry Pi Nexmon CSI Forwarder")
    print(f" Listening on UDP: 0.0.0.0:{listen_port}")
    print(f" Forwarding to:    {target_host}:{target_port}")
    print(f"==================================================")

    # Inbound socket (from Nexmon Wi-Fi firmware)
    in_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    in_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    in_sock.bind(("0.0.0.0", listen_port))

    # Outbound socket (to WiFi Fencing system)
    out_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    pkt_count = 0
    start_time = time.time()

    try:
        while True:
            data, addr = in_sock.recvfrom(buffer_size)
            if data:
                # Forward raw binary payload directly
                out_sock.sendto(data, (target_host, target_port))
                pkt_count += 1

                if pkt_count % 100 == 0:
                    elapsed = time.time() - start_time
                    fps = pkt_count / max(1e-3, elapsed)
                    sys.stdout.write(f"\r[RPi Nexmon Forwarder] Streamed {pkt_count} frames | Rate: {fps:.1f} FPS")
                    sys.stdout.flush()

    except KeyboardInterrupt:
        print("\nStopping forwarder...")
    finally:
        in_sock.close()
        out_sock.close()


def main():
    parser = argparse.ArgumentParser(description="Raspberry Pi Nexmon CSI UDP Forwarder")
    parser.add_argument("--listen-port", type=int, default=5500, help="Local port where Nexmon outputs CSI (default: 5500)")
    parser.add_argument("--target-host", type=str, default="127.0.0.1", help="Target WiFi Fencing host IP (default: 127.0.0.1)")
    parser.add_argument("--target-port", type=int, default=5555, help="Target WiFi Fencing UDP port (default: 5555)")
    args = parser.parse_args()

    run_forwarder(args.listen_port, args.target_host, args.target_port)


if __name__ == "__main__":
    main()
