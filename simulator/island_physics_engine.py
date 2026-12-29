"""
3D Island Ray-Tracing & Multi-Node Physics Simulation Engine.
Models 3D spatial terrain, perimeter transmitter/receiver nodes,
3D Fresnel zone ellipsoids, and dynamic intruder infiltration trajectories.
"""

from dataclasses import dataclass, field
import math
import time
from typing import Dict, List, Optional, Tuple
import numpy as np

from engine.csi_parser import CSIFrame


@dataclass
class Vector3D:
    x: float
    y: float
    z: float

    def to_array(self) -> np.ndarray:
        return np.array([self.x, self.y, self.z], dtype=np.float64)

    def distance_to(self, other: "Vector3D") -> float:
        return math.sqrt((self.x - other.x)**2 + (self.y - other.y)**2 + (self.z - other.z)**2)


@dataclass
class PerimeterNode:
    node_id: str
    node_type: str  # "TX" or "RX"
    position: Vector3D
    sector_id: str = "Sector-Alpha"
    frequency_ghz: float = 2.437  # 2.437 (Ch 6) or 5.180 (Ch 36)
    antenna_height_m: float = 2.0
    tx_power_dbm: float = 20.0


@dataclass
class PerimeterSector:
    sector_id: str
    name: str
    tx_node_id: str
    rx_node_id: str
    is_breached: bool = False
    current_score: float = 0.0


@dataclass
class Intruder3D:
    intruder_id: str = "INTRUDER-01"
    position: Vector3D = field(default_factory=lambda: Vector3D(x=-35.0, y=0.0, z=0.0))
    velocity: float = 1.25  # m/s
    mode: str = "walk"  # "walk", "run", "crawl", "boat"
    heading_deg: float = 0.0  # Angle in degrees
    waypoints: List[Vector3D] = field(default_factory=list)
    current_waypoint_idx: int = 0
    is_active: bool = False
    radar_cross_section: float = 0.9


class IslandPhysicsEngine:
    """
    Simulates 3D electromagnetic multipath propagation across an island perimeter.
    Computes exact 3D Fresnel zone path difference, Doppler dispersion across
    64 subcarriers, and direct line-of-sight shadowing.
    """

    def __init__(
        self,
        sample_rate_hz: float = 100.0,
        subcarrier_count: int = 64,
        island_radius_m: float = 60.0,
        terrain_elevation_m: float = 10.0,
    ):
        self.sample_rate_hz = sample_rate_hz
        self.subcarrier_count = subcarrier_count
        self.island_radius_m = island_radius_m
        self.terrain_elevation_m = terrain_elevation_m
        self.dt = 1.0 / sample_rate_hz

        # Default perimeter nodes (North Beach Sector)
        self.nodes: Dict[str, PerimeterNode] = {
            "TX-01": PerimeterNode(
                node_id="TX-01",
                node_type="TX",
                position=Vector3D(x=-18.0, y=0.0, z=1.8),
                sector_id="Sector-Alpha",
                frequency_ghz=2.437,
            ),
            "RX-01": PerimeterNode(
                node_id="RX-01",
                node_type="RX",
                position=Vector3D(x=18.0, y=0.0, z=1.8),
                sector_id="Sector-Alpha",
                frequency_ghz=2.437,
            ),
        }

        self.sectors: Dict[str, PerimeterSector] = {
            "Sector-Alpha": PerimeterSector(
                sector_id="Sector-Alpha",
                name="North Coastal Perimeter",
                tx_node_id="TX-01",
                rx_node_id="RX-01",
            ),
        }

        # Subcarrier frequencies
        self._update_frequencies()

        # Intruder model
        self.intruder = Intruder3D()

        # Environmental parameters
        self.fog_density: float = 0.2
        self.rain_intensity: float = 0.0
        self.sea_spray: float = 0.1

        # Frame counter & timing
        self._seq = 0
        self._last_update_time = time.time()

        # Initialize base multipath
        self._init_island_multipath()

    def _update_frequencies(self):
        """Updates subcarrier wavelength vectors for the active transmitter."""
        tx_node = self.nodes.get("TX-01")
        center_freq = (tx_node.frequency_ghz if tx_node else 2.437) * 1e9
        subcarrier_indices = np.arange(-self.subcarrier_count // 2, self.subcarrier_count // 2)
        self.freqs = center_freq + (subcarrier_indices * 312.5e3)
        self.wavelengths = 3e8 / self.freqs

    def _init_island_multipath(self):
        """Generates static coastal multipath baseline (ground, sea surface, terrain)."""
        tx = self.nodes["TX-01"].position
        rx = self.nodes["RX-01"].position
        los_dist = tx.distance_to(rx)

        # 1. Direct LoS path
        direct_path = 32.0 * np.exp(1j * (2 * np.pi * los_dist / self.wavelengths))

        # 2. Sea / Ground Specular Reflection path
        sea_bounce_dist = math.sqrt(los_dist**2 + (tx.z + rx.z)**2)
        sea_path = 14.0 * np.exp(1j * (2 * np.pi * sea_bounce_dist / self.wavelengths))

        # 3. Island Terrain / Dune Scatter path
        dune_path = 7.0 * np.exp(1j * (2 * np.pi * (los_dist + 5.2) / self.wavelengths))

        self.static_csi = direct_path + sea_path + dune_path

    def set_island_parameters(self, radius_m: float, elevation_m: float, fog_density: float, rain_intensity: float):
        """Updates physical island environmental parameters."""
        self.island_radius_m = radius_m
        self.terrain_elevation_m = elevation_m
        self.fog_density = max(0.0, min(1.0, fog_density))
        self.rain_intensity = max(0.0, min(1.0, rain_intensity))
        self._init_island_multipath()

    def update_node_position(self, node_id: str, x: float, y: float, z: float, freq_ghz: float = 2.437):
        """Updates 3D coordinates and carrier frequency of a perimeter node."""
        if node_id in self.nodes:
            self.nodes[node_id].position = Vector3D(x, y, z)
            self.nodes[node_id].frequency_ghz = freq_ghz
            self._update_frequencies()
            self._init_island_multipath()

    def trigger_3d_intrusion(
        self,
        mode: str = "walk",
        start_pos: Optional[Tuple[float, float, float]] = None,
        target_pos: Optional[Tuple[float, float, float]] = None,
        speed: Optional[float] = None,
    ):
        """
        Triggers an intruder trajectory across the 3D island terrain.
        """
        self.intruder.mode = mode
        self.intruder.is_active = True

        if mode == "walk":
            self.intruder.velocity = speed or 1.25
            self.intruder.radar_cross_section = 0.9
        elif mode == "run":
            self.intruder.velocity = speed or 3.2
            self.intruder.radar_cross_section = 1.1
        elif mode == "crawl":
            self.intruder.velocity = speed or 0.45
            self.intruder.radar_cross_section = 0.5
        elif mode == "boat":
            self.intruder.velocity = speed or 4.5
            self.intruder.radar_cross_section = 2.5
        elif mode == "glitch":
            self.intruder.velocity = 150.0
            self.intruder.radar_cross_section = 0.2

        if start_pos:
            self.intruder.position = Vector3D(*start_pos)
        else:
            # Default: Cross perpendicularly from y = -6.0 to y = +6.0
            self.intruder.position = Vector3D(x=0.0, y=-6.0, z=0.0)

        if target_pos:
            self.intruder.waypoints = [Vector3D(*target_pos)]
        else:
            self.intruder.waypoints = [Vector3D(x=0.0, y=6.0, z=0.0)]
        self.intruder.current_waypoint_idx = 0

    def step_simulation(self) -> CSIFrame:
        """
        Advances the 3D physics simulation by 1 time step (dt = 1 / sample_rate).
        Computes 3D ray-tracing scattering and outputs the resulting CSIFrame.
        """
        now = time.time()
        self._seq += 1
        current_csi = self.static_csi.copy()

        # Attenuation from rain / sea fog
        weather_attenuation = 1.0 - (0.05 * self.rain_intensity + 0.02 * self.fog_density)
        current_csi *= weather_attenuation

        tx = self.nodes["TX-01"].position
        rx = self.nodes["RX-01"].position
        los_dist = tx.distance_to(rx)

        intruder_crossing_active = False

        if self.intruder.is_active and self.intruder.waypoints:
            target_wp = self.intruder.waypoints[self.intruder.current_waypoint_idx]
            dist_to_wp = self.intruder.position.distance_to(target_wp)

            if dist_to_wp > 0.1:
                # Move intruder toward current waypoint
                step_dist = self.intruder.velocity * self.dt
                step_ratio = min(1.0, step_dist / dist_to_wp)
                self.intruder.position.x += (target_wp.x - self.intruder.position.x) * step_ratio
                self.intruder.position.y += (target_wp.y - self.intruder.position.y) * step_ratio
                self.intruder.position.z += (target_wp.z - self.intruder.position.z) * step_ratio
            else:
                self.intruder.current_waypoint_idx += 1
                if self.intruder.current_waypoint_idx >= len(self.intruder.waypoints):
                    self.intruder.is_active = False

            # Compute 3D Ray-Tracing Path Difference:
            # d_refl = ||r_target - r_TX|| + ||r_target - r_RX||
            d_target_tx = self.intruder.position.distance_to(tx)
            d_target_rx = self.intruder.position.distance_to(rx)
            d_refl_3d = d_target_tx + d_target_rx
            path_diff_3d = d_refl_3d - los_dist

            # Calculate perpendicular distance from line-of-sight accounting for human body height
            ab = np.array([rx.x - tx.x, rx.y - tx.y, rx.z - tx.z])
            ap = np.array([self.intruder.position.x - tx.x, self.intruder.position.y - tx.y, self.intruder.position.z - tx.z])
            ab_norm = np.linalg.norm(ab)
            if ab_norm > 1e-3:
                proj_t = float(np.dot(ap, ab) / (ab_norm ** 2))
                # Beam altitude at projection point
                beam_z = tx.z + proj_t * (rx.z - tx.z)
                # Human torso/head extends upwards ~1.6m from base position
                body_height = 1.6 if self.intruder.mode in ["walk", "run"] else (0.5 if self.intruder.mode == "crawl" else 1.2)
                delta_z = max(0.0, abs(beam_z - self.intruder.position.z) - body_height)
                
                # Perpendicular distance in XY plane
                ab_xy = np.array([rx.x - tx.x, rx.y - tx.y])
                ap_xy = np.array([self.intruder.position.x - tx.x, self.intruder.position.y - tx.y])
                ab_xy_norm = np.linalg.norm(ab_xy)
                if ab_xy_norm > 1e-3:
                    proj_xy_t = float(np.dot(ap_xy, ab_xy) / (ab_xy_norm ** 2))
                    perp_dist_xy = float(np.linalg.norm(ap_xy - proj_xy_t * ab_xy))
                else:
                    perp_dist_xy = 0.0
                perp_dist = math.sqrt(perp_dist_xy ** 2 + delta_z ** 2)
            else:
                proj_t = 0.0
                perp_dist = self.intruder.position.distance_to(tx)

            # 3D Fresnel Zone Gaussian Envelope
            beam_radius = 1.4 if self.nodes["TX-01"].frequency_ghz < 3.0 else 0.8
            envelope = math.exp(-(perp_dist ** 2) / (2 * (beam_radius ** 2)))

            # Subcarrier Phase Shifts
            phase_shifts = 2 * np.pi * path_diff_3d / self.wavelengths

            # Scattered dynamic component
            scatter_amplitude = 22.0 * self.intruder.radar_cross_section * envelope
            dynamic_csi = scatter_amplitude * np.exp(1j * phase_shifts)

            # Direct Line-of-Sight Shadowing Blockage
            if perp_dist < 0.6 and 0.0 <= proj_t <= 1.0:
                shadow_loss = 1.0 - (0.45 * (1.0 - perp_dist / 0.6))
                current_csi *= shadow_loss
                intruder_crossing_active = True

            current_csi += dynamic_csi

        # Thermal Noise
        noise = (np.random.normal(0, 0.4, self.subcarrier_count) + 
                 1j * np.random.normal(0, 0.4, self.subcarrier_count))
        current_csi += noise

        # RSSI calculation
        base_rssi = -46.0 - (10.0 * math.log10(max(1.0, los_dist / 10.0)))
        if intruder_crossing_active:
            base_rssi -= 4.5
        base_rssi += np.random.normal(0, 0.3)

        amplitudes = np.abs(current_csi)
        phases = np.angle(current_csi)

        return CSIFrame(
            timestamp=now,
            rssi=float(base_rssi),
            noise_floor=-95.0,
            channel=6 if self.nodes["TX-01"].frequency_ghz < 3.0 else 36,
            subcarrier_count=self.subcarrier_count,
            raw_amplitudes=amplitudes,
            raw_phases=phases,
            complex_csi=current_csi,
            mac_address="24:0A:C4:00:11:22",
            sequence_number=self._seq,
        )

    def get_island_state(self) -> dict:
        """Returns 3D state dictionary for WebGL Three.js frontend sync."""
        tx = self.nodes["TX-01"].position
        rx = self.nodes["RX-01"].position
        los_dist = tx.distance_to(rx)
        freq = self.nodes["TX-01"].frequency_ghz
        fresnel_radius = 0.5 * math.sqrt((3e8 / (freq * 1e9)) * los_dist)

        return {
            "island_radius": self.island_radius_m,
            "terrain_elevation": self.terrain_elevation_m,
            "fog_density": self.fog_density,
            "rain_intensity": self.rain_intensity,
            "nodes": {
                k: {
                    "id": v.node_id,
                    "type": v.node_type,
                    "x": v.position.x,
                    "y": v.position.y,
                    "z": v.position.z,
                    "freq_ghz": v.frequency_ghz,
                }
                for k, v in self.nodes.items()
            },
            "sectors": {
                k: {
                    "id": v.sector_id,
                    "name": v.name,
                    "tx_id": v.tx_node_id,
                    "rx_id": v.rx_node_id,
                    "fresnel_radius": round(fresnel_radius, 2),
                    "beam_distance": round(los_dist, 2),
                }
                for k, v in self.sectors.items()
            },
            "intruder": {
                "id": self.intruder.intruder_id,
                "x": round(float(self.intruder.position.x or 0.0), 2),
                "y": round(float(self.intruder.position.y or 0.0), 2),
                "z": round(float(self.intruder.position.z or 0.0), 2),
                "is_active": self.intruder.is_active,
                "velocity": self.intruder.velocity,
                "mode": self.intruder.mode,
            },
        }
