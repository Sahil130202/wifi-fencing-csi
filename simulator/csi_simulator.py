"""
High-Fidelity Synthetic CSI Simulator for Wi-Fi Virtual Fencing.
Simulates multi-path propagation, subcarrier fading, and Fresnel zone human crossing dynamics.
"""

import math
import random
import time
from typing import Optional, Tuple
import numpy as np

from engine.csi_parser import CSIFrame


class CSISimulator:
    """
    Simulates real-world 802.11n OFDM Channel State Information (CSI) with
    physics-based Fresnel zone human intrusion disturbances.
    """

    def __init__(
        self,
        sample_rate_hz: float = 100.0,
        subcarrier_count: int = 64,
        center_freq_ghz: float = 2.437, # Channel 6
        tx_rx_distance_m: float = 6.0,
    ):
        self.sample_rate_hz = sample_rate_hz
        self.subcarrier_count = subcarrier_count
        self.center_freq_ghz = center_freq_ghz
        self.tx_rx_distance_m = tx_rx_distance_m
        self.dt = 1.0 / sample_rate_hz

        # Subcarrier center frequencies (312.5 kHz spacing for standard 20 MHz Wi-Fi)
        subcarrier_indices = np.arange(-subcarrier_count // 2, subcarrier_count // 2)
        self.freqs = (center_freq_ghz * 1e9) + (subcarrier_indices * 312.5e3)
        self.wavelengths = 3e8 / self.freqs

        # Generate realistic static multipath profile (walls, floor, ceiling reflections)
        self._init_static_channel()

        # Intrusion simulation state
        self._is_intruding = False
        self._intrusion_start_time = 0.0
        self._intruder_y = -3.0 # Position relative to line-of-sight in meters
        self._intruder_velocity = 1.2 # m/s
        self._cross_point_d1 = tx_rx_distance_m / 2.0 # Crossing midpoint
        self._cross_point_d2 = tx_rx_distance_m / 2.0
        self._human_rcs = 0.8 # Radar cross section scaling

        # Packet counter and time tracking
        self._seq = 0
        self._sim_time = time.time()
        self._agc_gain_level = 0
        self._time_since_last_agc_shift = 0.0

    def _init_static_channel(self):
        """Creates realistic baseline frequency-selective multipath channel."""
        # 3 distinct static multipath paths (Direct LoS + Floor reflection + Wall reflection)
        direct_path = 30.0 * np.exp(1j * (2 * np.pi * self.tx_rx_distance_m / self.wavelengths))
        wall_path = 12.0 * np.exp(1j * (2 * np.pi * 4.5 / self.wavelengths))
        floor_path = 8.0 * np.exp(1j * (2 * np.pi * 2.8 / self.wavelengths))

        self.static_csi = direct_path + wall_path + floor_path

    def trigger_intrusion(self, mode: str = "walk"):
        """
        Triggers a simulated intruder breaching the Wi-Fi fence line.
        Modes: 'walk' (1.2 m/s), 'run' (3.2 m/s), 'crawl' (0.5 m/s), 'glitch' (brief noise spike)
        """
        self._is_intruding = True
        self._intrusion_start_time = time.time()
        self._intruder_y = -3.0 # Start 3 meters away from fence line

        if mode == "walk":
            self._intruder_velocity = 1.25
            self._human_rcs = 0.9
        elif mode == "run":
            self._intruder_velocity = 3.2
            self._human_rcs = 1.1
        elif mode == "crawl":
            self._intruder_velocity = 0.45
            self._human_rcs = 0.5
        elif mode == "glitch":
            self._intruder_velocity = 150.0
            self._human_rcs = 0.2

    def generate_frame(self) -> CSIFrame:
        """
        Generates the next physics-accurate CSI frame.
        """
        now = time.time()
        self._seq += 1

        # 1. Base Static Multi-path CSI
        current_csi = self.static_csi.copy()

        # 2. Physics of Human Fresnel Zone Traversing
        if self._is_intruding:
            # Advance human position: y(t)
            self._intruder_y += self._intruder_velocity * self.dt

            # Human reflection path distance: d_reflected = sqrt(d1^2 + y^2) + sqrt(d2^2 + y^2)
            d_refl = (
                math.sqrt(self._cross_point_d1**2 + self._intruder_y**2)
                + math.sqrt(self._cross_point_d2**2 + self._intruder_y**2)
            )
            los_dist = self.tx_rx_distance_m
            path_diff = d_refl - los_dist

            # Fresnel zone shadow and Doppler reflection
            # Attenuation profile (Gaussian beam envelope)
            beam_width = 1.2 # meters
            envelope = math.exp(- (self._intruder_y ** 2) / (2 * (beam_width ** 2)))

            # Phase shift across subcarriers due to path difference
            phase_shifts = 2 * np.pi * path_diff / self.wavelengths

            # Doppler dynamic reflection vector
            reflection_amplitude = 18.0 * self._human_rcs * envelope
            dynamic_csi = reflection_amplitude * np.exp(1j * phase_shifts)

            # Direct LoS obstruction (Shadowing attenuation when y ~ 0)
            if abs(self._intruder_y) < 0.6:
                shadowing = 1.0 - (0.45 * (1.0 - abs(self._intruder_y) / 0.6))
                current_csi *= shadowing

            current_csi += dynamic_csi

            # Check if intruder has completely passed the fence (beyond +3.0 meters)
            if self._intruder_y > 3.0:
                self._is_intruding = False

        # 3. Add Ambient Thermal & Receiver Noise
        noise_real = np.random.normal(0, 0.4, self.subcarrier_count)
        noise_imag = np.random.normal(0, 0.4, self.subcarrier_count)
        current_csi += (noise_real + 1j * noise_imag)

        # 4. Realistic AGC Gain & RSSI
        base_rssi = -48.0
        if self._is_intruding and abs(self._intruder_y) < 1.0:
            base_rssi -= (1.0 - abs(self._intruder_y)) * 4.0

        rssi = base_rssi + np.random.normal(0, 0.3)
        noise_floor = -95.0 + np.random.normal(0, 0.2)

        amplitudes = np.abs(current_csi)
        phases = np.angle(current_csi)

        return CSIFrame(
            timestamp=now,
            rssi=float(rssi),
            noise_floor=float(noise_floor),
            channel=6,
            subcarrier_count=self.subcarrier_count,
            raw_amplitudes=amplitudes,
            raw_phases=phases,
            complex_csi=current_csi,
            mac_address="24:0A:C4:00:11:22",
            sequence_number=self._seq,
            agc_gain=self._agc_gain_level,
        )
