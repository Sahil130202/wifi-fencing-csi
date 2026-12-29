"""
System Pipeline Orchestrator: Ingestion, Processing Pipeline, and WebSocket Distribution.
"""

import asyncio
from dataclasses import dataclass
import json
import logging
import re
import socket
import sys
import time
from typing import Any, Dict, List, Optional, Set, Tuple
import numpy as np

from engine.csi_parser import CSIParser, CSIFrame
from engine.preprocessor import CSIPreprocessor
from engine.feature_extractor import CSIFeatureExtractor, FeatureVector
from engine.detector import IntrusionDetector, DetectionState, BreachEvent
from engine.alarm_manager import AlarmManager
from simulator.csi_simulator import CSISimulator
from simulator.island_physics_engine import IslandPhysicsEngine

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("WiFiFencing")


@dataclass
class SectorPipeline:
    """Independent DSP + CFAR pipeline for a single receiver node (e.g., RX1, RX2)."""
    node_id: str
    preprocessor: CSIPreprocessor
    feature_extractor: CSIFeatureExtractor
    detector: IntrusionDetector
    current_state: DetectionState = DetectionState.IDLE
    current_score: float = 0.0
    current_static_score: float = 0.0
    current_threshold: float = 0.5
    current_detection_mode: str = "NONE"
    current_rssi: float = -50.0
    current_noise_floor: float = -95.0
    current_channel: int = 1
    fps_counter: int = 0
    current_fps: float = 0.0
    last_fps_time: float = 0.0
    last_seen: float = 0.0
    total_frames: int = 0


class SystemManager:
    """
    Central coordinator managing data sources (Serial/UDP/Sim/3D Island),
    real-time signal processing pipelines across multi-receiver sectors,
    and WebSocket client broadcasts.
    """

    _STATE_SEVERITY = {
        DetectionState.IDLE: 0,
        DetectionState.COOLDOWN: 1,
        DetectionState.PERTURBATION: 2,
        DetectionState.BREACH_CONFIRMED: 3,
    }

    def __init__(self, config: dict):
        self.config = config
        self.sample_rate = float(config.get("system", {}).get("sample_rate_hz", 100.0))
        self.subcarrier_count = int(config.get("system", {}).get("subcarrier_count", 64))
        self.source_mode = config.get("system", {}).get("source_mode", "simulator")

        # Signal Processing Parser & Sector Pipelines
        self.parser = CSIParser(default_subcarrier_count=self.subcarrier_count)
        self.sectors: Dict[str, SectorPipeline] = {"RX1": self._create_sector("RX1")}
        self._sync_primary_aliases()

        alm_cfg = config.get("alarm", {})
        self.alarm_manager = AlarmManager(
            log_file_path=alm_cfg.get("log_file_path", "logs/breach_audit_log.csv"),
            max_stored_events=alm_cfg.get("max_stored_events", 500),
            enable_csv_logging=alm_cfg.get("log_events_to_csv", True),
        )

        # Simulator & 3D Island Engine
        self.simulator = CSISimulator(
            sample_rate_hz=self.sample_rate,
            subcarrier_count=self.subcarrier_count,
        )
        self.island_engine = IslandPhysicsEngine(
            sample_rate_hz=self.sample_rate,
            subcarrier_count=self.subcarrier_count,
        )

        # State tracking
        self.is_running = False
        self.current_state: DetectionState = DetectionState.IDLE
        self.current_score: float = 0.0
        self.current_threshold: float = 0.5
        self.current_static_score: float = 0.0
        self.current_detection_mode: str = "NONE"
        self.topology_mode: str = "opposite"  # "opposite" (-x | 0 | +x) or "collinear" (0 -> +x -> x+n)
        self.localized_zone: str = "PERIMETER SECURE"
        self.total_frames_processed = 0
        self.fps_counter = 0
        self.current_fps = 0.0
        self._last_fps_time = time.time()

        # Telemetry broadcast throttling (~30 FPS to UI clients)
        self.stream_fps = config.get("web_server", {}).get("stream_fps", 30)
        self._last_broadcast_time = 0.0

        # Connected WebSocket Clients
        self.active_websockets: Set[Any] = set()

        # Async worker tasks & UDP peer discovery
        self._worker_task: Optional[asyncio.Task] = None
        self._serial_conn = None
        self._last_serial_frame_time: float = 0.0
        self._udp_sock: Optional[socket.socket] = None
        self._udp_host = config.get("system", {}).get("udp", {}).get("host", "0.0.0.0")
        self._udp_port = int(config.get("system", {}).get("udp", {}).get("port", 5555))
        self._udp_peers: Dict[str, Tuple[str, int]] = {}
        self._last_udp_ack_time: float = 0.0

    def _create_sector(self, node_id: str) -> SectorPipeline:
        """Creates an independent DSP + CFAR sector pipeline for a receiver node."""
        proc_cfg = self.config.get("preprocessing", {})
        sp_cfg = self.config.get("signal_processing", {})
        bp_cfg = proc_cfg.get("bandpass", sp_cfg.get("bandpass", {}))
        preprocessor = CSIPreprocessor(
            sample_rate_hz=self.sample_rate,
            subcarrier_count=self.subcarrier_count,
            enable_agc_debiasing=proc_cfg.get("enable_agc_debiasing", sp_cfg.get("agc_debiasing", True)),
            enable_phase_sanitization=proc_cfg.get("enable_phase_sanitization", sp_cfg.get("phase_sanitization", True)),
            enable_bandpass=proc_cfg.get("enable_bandpass_filter", bp_cfg.get("enabled", True)),
            low_cutoff_hz=bp_cfg.get("lowcut_hz", bp_cfg.get("low_cutoff_hz", 0.5)),
            high_cutoff_hz=bp_cfg.get("highcut_hz", bp_cfg.get("high_cutoff_hz", 12.0)),
        )

        feat_cfg = self.config.get("features", {})
        feature_extractor = CSIFeatureExtractor(
            window_size=feat_cfg.get("pca_window_size", 60),
            sample_rate_hz=self.sample_rate,
            subcarrier_count=self.subcarrier_count,
        )

        det_cfg = self.config.get("detection", {})
        cfar_cfg = det_cfg.get("cfar", {})
        sm_cfg = det_cfg.get("state_machine", {})
        detector = IntrusionDetector(
            guard_cells=cfar_cfg.get("guard_cells", 15),
            training_cells=cfar_cfg.get("training_cells", 40),
            threshold_factor=cfar_cfg.get("threshold_factor", 2.8),
            perturbation_window=sm_cfg.get("perturbation_window", 6),
            breach_window=sm_cfg.get("breach_window", 14),
            cooldown_seconds=sm_cfg.get("cooldown_seconds", 2.0),
            min_breach_energy=sm_cfg.get("min_breach_energy", 0.55),
        )
        # Preserve sensitivity if user adjusted it
        if hasattr(self, "sectors") and "RX1" in self.sectors:
            detector.set_sensitivity(self.sectors["RX1"].detector.sensitivity)

        now = time.time()
        return SectorPipeline(
            node_id=node_id,
            preprocessor=preprocessor,
            feature_extractor=feature_extractor,
            detector=detector,
            last_fps_time=now,
        )

    def _sync_primary_aliases(self):
        """Keeps legacy self.preprocessor / feature_extractor / detector synced to RX1."""
        primary = self.sectors["RX1"]
        self.preprocessor = primary.preprocessor
        self.feature_extractor = primary.feature_extractor
        self.detector = primary.detector

    def _get_or_create_sector(self, node_id: str) -> SectorPipeline:
        """Returns existing sector pipeline or spawns a newly discovered node pipeline."""
        nid = (node_id or "RX1").strip().upper()
        if nid not in self.sectors:
            sector = self._create_sector(nid)
            if self.source_mode in ("serial", "udp"):
                sector.feature_extractor.start_baseline_capture()
                sector.detector.start_calibration(num_samples=600, duration_seconds=5.0)
            self.sectors[nid] = sector
            logger.info(f"Registered new receiver sector pipeline: {nid}")
        return self.sectors[nid]

    async def start(self):
        """Starts the background acquisition and processing loop."""
        if self.is_running:
            return
        self.is_running = True
        if self.source_mode in ("serial", "udp"):
            for sector in self.sectors.values():
                sector.feature_extractor.start_baseline_capture()
                sector.detector.start_calibration(num_samples=600, duration_seconds=5.0)
        self._worker_task = asyncio.create_task(self._pipeline_loop())
        logger.info(f"WiFi Fencing System started in '{self.source_mode}' mode.")

    async def stop(self):
        """Stops the system pipeline."""
        self.is_running = False
        if self._worker_task:
            self._worker_task.cancel()
            try:
                await self._worker_task
            except asyncio.CancelledError:
                pass
        if self._serial_conn:
            try:
                self._serial_conn.close()
            except Exception:
                pass
        if self._udp_sock:
            try:
                self._udp_sock.close()
                self._udp_sock = None
            except Exception:
                pass
        logger.info("WiFi Fencing System stopped.")

    def set_source_mode(self, mode: str):
        """Switches ingestion mode ('simulator', 'serial', 'udp')."""
        if mode not in ["simulator", "serial", "udp"]:
            raise ValueError(f"Invalid mode: {mode}")
        self.source_mode = mode
        for sector in self.sectors.values():
            sector.preprocessor.reset()
            sector.feature_extractor.reset()
            sector.detector.reset()
            sector.current_state = DetectionState.IDLE
            sector.current_score = 0.0
            sector.current_static_score = 0.0
            sector.current_detection_mode = "NONE"
            if mode in ("serial", "udp"):
                sector.feature_extractor.start_baseline_capture()
                sector.detector.start_calibration(num_samples=600, duration_seconds=5.0)
        self.current_state = DetectionState.IDLE
        self.current_score = 0.0
        self.current_static_score = 0.0
        self.current_detection_mode = "NONE"
        self.localized_zone = "PERIMETER SECURE"
        logger.info(f"Switched data source mode to: {mode}")

    def set_topology(self, topology: str):
        """Sets 3D multi-receiver layout topology ('opposite' or 'collinear')."""
        topo = (topology or "").strip().lower()
        if topo not in ("opposite", "collinear"):
            raise ValueError(f"Invalid topology: {topology}")
        self.topology_mode = topo
        self.localized_zone = self.compute_localized_zone()
        logger.info(f"Switched 3D multi-receiver topology to: {topo}")

    def compute_localized_zone(self) -> str:
        """Determines breached spatial zone across active multi-receiver sectors."""
        breach_states = (DetectionState.BREACH_CONFIRMED, DetectionState.PERTURBATION)
        now = time.time()
        breached_nodes = [
            nid for nid, s in self.sectors.items()
            if s.current_state in breach_states and (s.last_seen == 0.0 or (now - s.last_seen) < 5.0)
        ]
        if not breached_nodes:
            return "PERIMETER SECURE"

        has_rx1 = "RX1" in breached_nodes
        has_rx2 = "RX2" in breached_nodes

        if self.topology_mode == "collinear":
            # Router(0) -> RX1(+x) -> RX2(x+n)
            if has_rx1 and has_rx2:
                return "NEAR ZONE (0 to +x)"
            if has_rx2 and not has_rx1:
                return "FAR ZONE (+x to +(x+n))"
            if has_rx1:
                return "NEAR NODE (+x)"
        else:
            # Opposite arch: RX1(-x) <-> Router(0) <-> RX2(+x)
            if has_rx1 and has_rx2:
                return "CENTER / BOTH WINGS (-x & +x)"
            if has_rx1:
                return "LEFT WING (-x to 0)"
            if has_rx2:
                return "RIGHT WING (0 to +x)"

        return f"SECTOR {', '.join(sorted(breached_nodes))} BREACHED"

    def trigger_simulated_breach(self, mode: str = "walk"):
        """Triggers a simulated intruder walk across the fence."""
        self.simulator.trigger_intrusion(mode)
        self.island_engine.trigger_3d_intrusion(mode)
        logger.info(f"Triggered simulated intruder [{mode}]")

    def trigger_3d_custom_intrusion(
        self,
        mode: str = "walk",
        start_pos: Optional[Tuple[float, float, float]] = None,
        target_pos: Optional[Tuple[float, float, float]] = None,
        speed: Optional[float] = None,
    ):
        """Triggers custom 3D coordinate intruder infiltration."""
        self.island_engine.trigger_3d_intrusion(mode, start_pos, target_pos, speed)
        logger.info(f"Triggered 3D custom intruder [{mode}] at speed {speed or 1.25} m/s")

    def calibrate(self):
        """Recalibrates ambient RF noise baseline and frozen hybrid profile across all nodes."""
        for sector in self.sectors.values():
            sector.feature_extractor.start_baseline_capture()
            sector.detector.start_calibration(num_samples=1500, duration_seconds=10.0)
        self.localized_zone = "PERIMETER SECURE"
        logger.info(f"Baseline RF & hybrid static calibration initiated (10s window across {len(self.sectors)} nodes).")

    def set_sensitivity(self, sensitivity: float):
        """Updates sensitivity setting across all receiver sectors."""
        for sector in self.sectors.values():
            sector.detector.set_sensitivity(sensitivity)

    def reset(self):
        """Resets all internal sector pipelines and simulator state."""
        self.sectors = {"RX1": self._create_sector("RX1")}
        self._sync_primary_aliases()
        self.current_state = DetectionState.IDLE
        self.current_score = 0.0
        self.current_static_score = 0.0
        self.current_threshold = 0.5
        self.current_detection_mode = "NONE"
        self.localized_zone = "PERIMETER SECURE"
        self.simulator = CSISimulator(
            sample_rate_hz=self.sample_rate,
            subcarrier_count=self.subcarrier_count,
        )
        self.island_engine = IslandPhysicsEngine(
            sample_rate_hz=self.sample_rate,
            subcarrier_count=self.subcarrier_count,
        )

    async def _pipeline_loop(self):
        """Main processing loop supporting Simulator, Serial, and UDP."""
        dt = 1.0 / self.sample_rate

        while self.is_running:
            start_t = time.time()
            frame: Optional[CSIFrame] = None

            try:
                if self.source_mode == "simulator":
                    if self.island_engine.intruder.is_active:
                        frame = self.island_engine.step_simulation()
                    else:
                        frame = self.simulator.generate_frame()
                elif self.source_mode == "serial":
                    frame = await self._read_serial_frame()
                elif self.source_mode == "udp":
                    frame = await self._read_udp_frame()

                if frame:
                    self._process_single_frame(frame)

                # Maintain sample rate pacing for simulator
                if self.source_mode == "simulator":
                    elapsed = time.time() - start_t
                    sleep_time = max(0.001, dt - elapsed)
                    await asyncio.sleep(sleep_time)
                else:
                    await asyncio.sleep(0.001)

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Error in pipeline loop: {e}", exc_info=True)
                await asyncio.sleep(0.1)

    def _process_single_frame(self, frame: CSIFrame):
        """Processes one CSI frame through its node's sector pipeline and aggregates multi-node state."""
        now = time.time()
        self.total_frames_processed += 1
        self.fps_counter += 1

        if now - self._last_fps_time >= 1.0:
            self.current_fps = self.fps_counter / (now - self._last_fps_time)
            self.fps_counter = 0
            self._last_fps_time = now

        sector = self._get_or_create_sector(frame.node_id)
        sector.total_frames += 1
        sector.fps_counter += 1
        sector.last_seen = now
        sector.current_rssi = float(frame.rssi)
        sector.current_noise_floor = float(frame.noise_floor)
        sector.current_channel = int(frame.channel)
        if now - sector.last_fps_time >= 1.0:
            sector.current_fps = sector.fps_counter / (now - sector.last_fps_time)
            sector.fps_counter = 0
            sector.last_fps_time = now

        # Step 1: Preprocessing
        cleaned_amps, sanitized_phases, filtered_amps = sector.preprocessor.process(frame)

        # Step 2: Feature Extraction
        features = sector.feature_extractor.extract(
            timestamp=frame.timestamp,
            cleaned_amps=cleaned_amps,
            sanitized_phases=sanitized_phases,
            filtered_amps=filtered_amps,
            rssi=frame.rssi,
        )

        # Step 3: Intrusion Detection
        was_calibrating = sector.detector._is_calibrating
        state, score, cfar_thresh, completed_breach = sector.detector.update(features)
        if was_calibrating and not sector.detector._is_calibrating:
            sector.feature_extractor.finish_baseline_capture()
            logger.info(
                f"[{sector.node_id}] Hybrid static baseline locked "
                f"(frozen RSSI={sector.feature_extractor._frozen_rssi}, "
                f"corr_floor={sector.feature_extractor._frozen_corr_floor:.4f})."
            )

        sector.current_state = state
        sector.current_score = score
        sector.current_threshold = cfar_thresh
        sector.current_static_score = features.static_presence_score
        sector.current_detection_mode = features.detection_mode

        # Aggregate state across active sectors (highest threat wins)
        active_sectors = [
            s for s in self.sectors.values()
            if s.total_frames > 0 and (s.last_seen == 0.0 or (now - s.last_seen) < 5.0)
        ] or [sector]
        top_sector = max(
            active_sectors,
            key=lambda s: (self._STATE_SEVERITY.get(s.current_state, 0), s.current_score),
        )
        self.current_state = top_sector.current_state
        self.current_score = top_sector.current_score
        self.current_threshold = top_sector.current_threshold
        self.current_static_score = top_sector.current_static_score
        self.current_detection_mode = top_sector.current_detection_mode
        self.localized_zone = self.compute_localized_zone()

        # Step 4: Handle Breach Event
        if completed_breach:
            completed_breach.notes = f"[{frame.node_id}] {self.localized_zone}"
            self.alarm_manager.register_breach(completed_breach)
            logger.warning(
                f"🚨 [BREACH AUDIT RECORDED] Node: {frame.node_id} | ID: {completed_breach.event_id} | "
                f"Zone: {self.localized_zone} | Peak: {completed_breach.peak_score:.2f} | "
                f"Duration: {completed_breach.duration_sec:.2f}s | "
                f"Confidence: {completed_breach.confidence_percent:.1f}%"
            )

        # Step 5: Throttled WebSocket Broadcast (~30 FPS)
        if now - self._last_broadcast_time >= (1.0 / self.stream_fps):
            self._last_broadcast_time = now
            self._broadcast_telemetry(
                frame, features, self.current_state, self.current_score, self.current_threshold
            )

    def get_nodes_snapshot(self) -> Dict[str, dict]:
        """Returns live per-node status across all registered receiver sectors."""
        now = time.time()
        snapshot = {}
        for nid in sorted(self.sectors.keys()):
            s = self.sectors[nid]
            online = s.total_frames > 0 and (now - s.last_seen) < 3.0
            snapshot[nid] = {
                "node_id": nid,
                "online": online,
                "state": s.current_state.value,
                "score": round(float(s.current_score), 4),
                "static_score": round(float(s.current_static_score), 4),
                "threshold": round(float(s.current_threshold), 4),
                "rssi": round(float(s.current_rssi), 1),
                "channel": int(s.current_channel),
                "fps": round(float(s.current_fps), 1),
                "detection_mode": s.current_detection_mode,
                "is_calibrating": s.detector._is_calibrating,
                "hybrid_baseline_locked": s.feature_extractor._frozen_amp_profile is not None,
                "total_frames": s.total_frames,
            }
        return snapshot

    def _broadcast_telemetry(
        self,
        frame: CSIFrame,
        features: FeatureVector,
        state: DetectionState,
        score: float,
        cfar_thresh: float,
    ):
        """Packages and sends live telemetry to UI WebSockets."""
        if not self.active_websockets:
            return

        payload = {
            "type": "telemetry",
            "timestamp": frame.timestamp,
            "node_id": frame.node_id,
            "state": state.value,
            "score": round(float(score), 4),
            "threshold": round(float(cfar_thresh), 4),
            "rssi": round(float(frame.rssi), 1),
            "noise_floor": round(float(frame.noise_floor), 1),
            "channel": frame.channel,
            "pc0_val": round(float(features.pca_first_component), 4),
            "moving_var": round(float(features.moving_variance), 5),
            "phase_var": round(float(features.phase_diff_variance), 5),
            "doppler_e": round(float(features.doppler_energy), 5),
            "fps": round(self.current_fps, 1),
            "subcarriers": [round(float(a), 2) for a in features.subcarrier_amplitudes],
            "phases": [round(float(p), 2) for p in features.subcarrier_phases],
            "static_score": round(float(self.current_static_score), 4),
            "detection_mode": self.current_detection_mode,
            "topology": self.topology_mode,
            "localized_zone": self.localized_zone,
            "nodes": self.get_nodes_snapshot(),
            "total_breaches": len(self.alarm_manager.events),
            "is_calibrating": any(s.detector._is_calibrating for s in self.sectors.values()),
            "calibration_remaining_s": round(
                max((s.detector.get_calibration_remaining() for s in self.sectors.values()), default=0.0),
                1,
            ),
            "island": self.island_engine.get_island_state(),
        }

        json_str = json.dumps(payload)
        asyncio.create_task(self._send_to_all_clients(json_str))

    async def _send_to_all_clients(self, message: str):
        """Asynchronously sends JSON payload to all active WebSockets."""
        dead_clients = []
        for ws in self.active_websockets:
            try:
                await ws.send_text(message)
            except Exception:
                dead_clients.append(ws)
        for dead in dead_clients:
            self.active_websockets.discard(dead)

    def _resolve_serial_port(self, configured_port: str) -> str:
        """Resolves serial port cross-platform across Windows, Linux, and macOS."""
        import glob
        import os

        port = (configured_port or "").strip() or "auto"
        preferred_tokens = ("CP210", "SILABS", "CH340", "CH910", "FTDI", "ESP", "USB-SERIAL", "UART")

        def _pick_from_comports() -> Optional[str]:
            try:
                from serial.tools import list_ports

                ports = list(list_ports.comports())
            except Exception:
                return None
            if not ports:
                return None
            for p in ports:
                desc = f"{getattr(p, 'description', '')} {getattr(p, 'hwid', '')} {getattr(p, 'manufacturer', '')}".upper()
                if any(tok in desc for tok in preferred_tokens):
                    return p.device
            return ports[0].device

        if sys.platform.startswith("win"):
            if re.match(r"^(\\\\\.\\)?COM\d+$", port, re.IGNORECASE):
                return port
            detected = _pick_from_comports()
            return detected if detected else "COM3"

        if port.lower() != "auto" and os.path.exists(port):
            return port

        for pattern in (
            "/dev/ttyUSB*",
            "/dev/ttyACM*",
            "/dev/cu.usbserial*",
            "/dev/cu.SLAB_USBtoUART*",
            "/dev/cu.wchusbserial*",
            "/dev/cu.usbmodem*",
        ):
            matches = sorted(glob.glob(pattern))
            if matches:
                return matches[0]

        detected = _pick_from_comports()
        if detected:
            return detected
        return "/dev/ttyUSB0" if port.lower() == "auto" else port

    async def _read_serial_frame(self) -> Optional[CSIFrame]:
        """Reads and parses a frame from serial connection with auto-discovery and watchdog recovery."""
        import serial

        ser_cfg = self.config.get("system", {}).get("serial", {})
        port = ser_cfg.get("port", "auto")
        baud = ser_cfg.get("baudrate", 921600)

        # Stall watchdog: if open for >6s with zero valid frames, reset connection
        now = time.time()
        if (
            self._serial_conn is not None
            and self._serial_conn.is_open
            and self._last_serial_frame_time > 0
            and (now - self._last_serial_frame_time) > 6.0
        ):
            logger.warning(f"Serial link stalled (>6s with no CSI frames on {port}); reconnecting...")
            try:
                self._serial_conn.close()
            except Exception:
                pass
            self._serial_conn = None

        if self._serial_conn is None or not self._serial_conn.is_open:
            target_port = self._resolve_serial_port(port)
            try:
                self._serial_conn = serial.Serial(target_port, baudrate=baud, timeout=0.1)
                self._serial_conn.reset_input_buffer()
                self._last_serial_frame_time = time.time()
                logger.info(f"Opened Serial port: {target_port} @ {baud} baud")
            except Exception as e:
                logger.error(f"Failed to open serial port {target_port}: {e}")
                await asyncio.sleep(2.0)
                return None

        try:
            line = self._serial_conn.readline()
            if line:
                frame = self.parser.parse_line(line)
                if frame is not None:
                    self._last_serial_frame_time = time.time()
                return frame
        except Exception as e:
            logger.warning(f"Serial read error ({e}); closing for auto-reconnect.")
            try:
                self._serial_conn.close()
            except Exception:
                pass
            self._serial_conn = None
            await asyncio.sleep(0.5)
            return None
        return None

    def _handle_udp_datagram(self, data: bytes, addr: Tuple[str, int]) -> Optional[CSIFrame]:
        """Handles UDP discovery HELLO handshake or CSI payload datagram."""
        if data.startswith(b"HELLO:"):
            nid = data.decode("utf-8", errors="ignore").split(":", 1)[1].strip().upper() or "RX1"
            self._udp_peers[nid] = addr
            self._get_or_create_sector(nid)
            if self._udp_sock is not None:
                try:
                    self._udp_sock.sendto(b"ACK_HOST", addr)
                except Exception:
                    pass
            logger.info(f"Discovered wireless node {nid} at {addr[0]}:{addr[1]} -> sent ACK_HOST")
            return None

        frame = self.parser.parse_packet(data)
        if frame is not None:
            self._udp_peers[frame.node_id] = addr
            now = time.time()
            if self._udp_sock is not None and (now - self._last_udp_ack_time) >= 2.0:
                self._last_udp_ack_time = now
                for peer_addr in list(self._udp_peers.values()):
                    try:
                        self._udp_sock.sendto(b"ACK_HOST", peer_addr)
                    except Exception:
                        pass
        return frame

    async def _read_udp_frame(self) -> Optional[CSIFrame]:
        """Reads UDP CSI packets & handles HELLO/ACK_HOST wireless auto-discovery."""
        if self._udp_sock is None:
            try:
                self._udp_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                self._udp_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                self._udp_sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                self._udp_sock.bind((self._udp_host, self._udp_port))
                self._udp_sock.setblocking(False)
                logger.info(f"Listening for Wireless ESP32/Nexmon CSI on UDP {self._udp_host}:{self._udp_port}")
            except Exception as e:
                logger.error(f"Failed to bind UDP socket on {self._udp_host}:{self._udp_port}: {e}")
                await asyncio.sleep(2.0)
                return None

        try:
            data, addr = self._udp_sock.recvfrom(4096)
            if data:
                return self._handle_udp_datagram(data, addr)
        except (BlockingIOError, InterruptedError):
            await asyncio.sleep(0.002)
            return None
        except (asyncio.CancelledError, KeyboardInterrupt):
            raise
        except Exception:
            await asyncio.sleep(0.005)
            return None
        return None

    def get_system_status(self) -> dict:
        """Returns full diagnostic status dictionary."""
        return {
            "is_running": self.is_running,
            "source_mode": self.source_mode,
            "current_state": self.current_state.value,
            "current_score": round(self.current_score, 4),
            "current_threshold": round(self.current_threshold, 4),
            "fps": round(self.current_fps, 1),
            "total_frames_processed": self.total_frames_processed,
            "sensitivity": self.detector.sensitivity,
            "total_breaches": len(self.alarm_manager.events),
            "is_calibrating": any(s.detector._is_calibrating for s in self.sectors.values()),
            "calibration_remaining_s": round(
                max((s.detector.get_calibration_remaining() for s in self.sectors.values()), default=0.0),
                1,
            ),
            "static_score": round(self.current_static_score, 4),
            "detection_mode": self.current_detection_mode,
            "hybrid_baseline_locked": all(
                s.feature_extractor._frozen_amp_profile is not None for s in self.sectors.values()
            ),
            "topology": self.topology_mode,
            "localized_zone": self.localized_zone,
            "nodes": self.get_nodes_snapshot(),
        }
