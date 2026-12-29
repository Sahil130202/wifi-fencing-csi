"""
FastAPI Server for WiFi Fencing: Telemetry WebSocket, REST Management API, and Static Dashboard UI.
"""

from contextlib import asynccontextmanager
import os
from pathlib import Path
from typing import Optional
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
import yaml

from server.manager import SystemManager

# Paths
BASE_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = BASE_DIR / "config.yaml"
WEB_UI_DIR = BASE_DIR / "web_ui"
LOGS_DIR = BASE_DIR / "logs"


def load_config() -> dict:
    """Loads system configuration from YAML and applies optional CLI env overrides."""
    cfg = {}
    if CONFIG_PATH.exists():
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}

    env_mode = os.environ.get("WIFI_FENCING_MODE")
    if env_mode:
        cfg.setdefault("system", {})["source_mode"] = env_mode.strip().lower()

    env_serial_port = os.environ.get("WIFI_FENCING_SERIAL_PORT")
    if env_serial_port:
        cfg.setdefault("system", {}).setdefault("serial", {})["port"] = env_serial_port.strip()

    env_udp_port = os.environ.get("WIFI_FENCING_UDP_PORT")
    if env_udp_port:
        cfg.setdefault("system", {}).setdefault("udp", {})["port"] = int(env_udp_port.strip())

    return cfg


config = load_config()
manager = SystemManager(config)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup and shutdown lifecycle."""
    await manager.start()
    yield
    await manager.stop()


app = FastAPI(
    title="WiFi Fencing - Tactical Perimeter Defense System",
    description="Defense-Grade Wi-Fi CSI Intrusion Detection and Virtual Tripwire",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# Pydantic Request Models
class ModeRequest(BaseModel):
    mode: str # 'simulator', 'serial', 'udp'


class TriggerRequest(BaseModel):
    mode: str = "walk" # 'walk', 'run', 'crawl', 'glitch'


class SensitivityRequest(BaseModel):
    sensitivity: float  # 0.1 to 3.0


class TopologyRequest(BaseModel):
    topology: str  # 'opposite' or 'collinear'


class IslandConfigRequest(BaseModel):
    island_radius: float = 60.0
    terrain_elevation: float = 10.0
    fog_density: float = 0.2
    rain_intensity: float = 0.0


class NodePositionRequest(BaseModel):
    node_id: str
    x: float
    y: float
    z: float
    freq_ghz: float = 2.437


class Intruder3DRequest(BaseModel):
    mode: str = "walk"
    speed: Optional[float] = None
    start_x: Optional[float] = None
    start_y: Optional[float] = None
    start_z: Optional[float] = None
    target_x: Optional[float] = None
    target_y: Optional[float] = None
    target_z: Optional[float] = None


# REST Endpoints
@app.get("/api/status")
async def get_status():
    """Returns current system health, state, and frame statistics."""
    return manager.get_system_status()


@app.post("/api/mode")
async def set_mode(req: ModeRequest):
    """Switches input mode between simulator, serial, and udp."""
    try:
        manager.set_source_mode(req.mode)
        return {"status": "success", "mode": req.mode}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/trigger_simulation")
async def trigger_simulation(req: TriggerRequest):
    """Triggers an intruder crossing the virtual fence in the simulator."""
    manager.trigger_simulated_breach(req.mode)
    return {"status": "triggered", "mode": req.mode}


@app.get("/api/island/config")
async def get_island_config():
    """Returns 3D island terrain, nodes, sectors, and intruder state."""
    return manager.island_engine.get_island_state()


@app.post("/api/island/config")
async def set_island_config(req: IslandConfigRequest):
    """Updates island terrain dimensions and environmental weather."""
    manager.island_engine.set_island_parameters(
        radius_m=req.island_radius,
        elevation_m=req.terrain_elevation,
        fog_density=req.fog_density,
        rain_intensity=req.rain_intensity,
    )
    return {"status": "updated", "island": manager.island_engine.get_island_state()}


@app.post("/api/island/node")
async def set_node_position(req: NodePositionRequest):
    """Updates 3D coordinate position and carrier frequency of a perimeter node."""
    manager.island_engine.update_node_position(
        req.node_id, req.x, req.y, req.z, req.freq_ghz
    )
    return {"status": "updated", "node_id": req.node_id, "island": manager.island_engine.get_island_state()}


@app.post("/api/island/intruder")
async def trigger_3d_intruder(req: Intruder3DRequest):
    """Triggers 3D intruder trajectory across the island terrain."""
    start_pos = (req.start_x, req.start_y, req.start_z) if req.start_x is not None else None
    target_pos = (req.target_x, req.target_y, req.target_z) if req.target_x is not None else None
    manager.trigger_3d_custom_intrusion(
        mode=req.mode,
        start_pos=start_pos,
        target_pos=target_pos,
        speed=req.speed,
    )
    return {
        "status": "triggered",
        "mode": req.mode,
        "intruder": manager.island_engine.get_island_state()["intruder"],
    }


@app.post("/api/calibrate")
async def calibrate():
    """Recalibrates ambient RF background noise."""
    manager.calibrate()
    return {"status": "calibrating"}


@app.post("/api/sensitivity")
async def set_sensitivity(req: SensitivityRequest):
    """Adjusts detection sensitivity multiplier."""
    manager.set_sensitivity(req.sensitivity)
    return {"status": "updated", "sensitivity": req.sensitivity}


@app.post("/api/topology")
async def set_topology(req: TopologyRequest):
    """Switches multi-receiver 3D topology ('opposite' vs 'collinear')."""
    try:
        manager.set_topology(req.topology)
        return {
            "status": "updated",
            "topology": manager.topology_mode,
            "localized_zone": manager.localized_zone,
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/events")
async def get_events(limit: int = 50):
    """Returns list of recent forensic breach events."""
    return manager.alarm_manager.get_recent_events(limit)


@app.post("/api/events/clear")
async def clear_events():
    """Clears stored event history."""
    manager.alarm_manager.clear_events()
    return {"status": "cleared"}


@app.get("/api/export_logs")
async def export_logs():
    """Downloads forensic CSV breach log."""
    csv_path = LOGS_DIR / "breach_audit_log.csv"
    if csv_path.exists():
        return FileResponse(
            path=str(csv_path),
            media_type="text/csv",
            filename="wifi_fencing_breach_audit_log.csv",
        )
    raise HTTPException(status_code=404, detail="Audit log is empty or does not exist.")


# WebSocket Telemetry Stream
@app.websocket("/ws/telemetry")
async def websocket_telemetry(websocket: WebSocket):
    """High-speed real-time telemetry stream to web client."""
    await websocket.accept()
    manager.active_websockets.add(websocket)
    try:
        while True:
            # Keep-alive receive
            data = await websocket.receive_text()
    except (WebSocketDisconnect, Exception):
        manager.active_websockets.discard(websocket)


# Mount Web UI Static Files
if WEB_UI_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(WEB_UI_DIR)), name="static")

    @app.get("/")
    async def serve_index():
        return FileResponse(str(WEB_UI_DIR / "index.html"))


def run():
    """Entrypoint to run uvicorn server directly."""
    import uvicorn
    host = config.get("web_server", {}).get("host", "0.0.0.0")
    port = config.get("web_server", {}).get("port", 8000)
    uvicorn.run("server.app:app", host=host, port=port, reload=False)


if __name__ == "__main__":
    run()
