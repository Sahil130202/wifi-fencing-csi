/**
 * Main Tactical Client Controller for WiFi Fencing
 */

class TacticalApp {
  constructor() {
    this.ws = null;
    this.reconnectTimer = null;
    this.soundArmed = true;
    this.lastState = 'IDLE';

    // DOM Elements
    this.connBadge = document.getElementById('connStatusBadge');
    this.connText = document.getElementById('connStatusText');
    this.perimeterCard = document.getElementById('perimeterStatusCard');
    this.hudSymbol = document.getElementById('hudSymbol');
    this.hudStateText = document.getElementById('hudStateText');
    this.confidenceVal = document.getElementById('confidenceVal');
    this.fpsVal = document.getElementById('fpsVal');

    this.currentScoreVal = document.getElementById('currentScoreVal');
    this.currentThreshVal = document.getElementById('currentThreshVal');
    this.rssiVal = document.getElementById('rssiVal');
    this.noiseVal = document.getElementById('noiseVal');
    this.totalBreachesVal = document.getElementById('totalBreachesVal');

    this.sourceModeSelect = document.getElementById('sourceModeSelect');
    this.sensitivitySlider = document.getElementById('sensitivitySlider');
    this.sensitivityBadge = document.getElementById('sensitivityBadge');
    this.soundToggleBtn = document.getElementById('soundToggleBtn');
    this.soundLabel = document.getElementById('soundLabel');
    this.soundIcon = document.getElementById('soundIcon');
    this.testAlarmBtn = document.getElementById('testAlarmBtn');
    this.recalibrateBtn = document.getElementById('recalibrateBtn');
    this.exportCsvBtn = document.getElementById('exportCsvBtn');
    this.clearLogsBtn = document.getElementById('clearLogsBtn');
    this.breachTableBody = document.getElementById('breachLogTableBody');
    this.systemClock = document.getElementById('systemClock');
    this.topoOppositeBtn = document.getElementById('topoOppositeBtn');
    this.topoCollinearBtn = document.getElementById('topoCollinearBtn');
    this.localizedZoneVal = document.getElementById('localizedZoneVal');
    this.nodesGrid = document.getElementById('nodesGrid');

    this.initEventListeners();
    this.startClock();
    this.syncInitialStatus();
    this.connectWebSocket();
    this.fetchRecentEvents();
  }

  async syncInitialStatus() {
    try {
      const res = await fetch('/api/status');
      const status = await res.json();
      if (this.sourceModeSelect && status.source_mode) {
        this.sourceModeSelect.value = status.source_mode;
      }
      if (this.sensitivitySlider && status.sensitivity !== undefined) {
        this.sensitivitySlider.value = status.sensitivity;
        if (this.sensitivityBadge) this.sensitivityBadge.textContent = `${Number(status.sensitivity).toFixed(1)}x`;
      }
      if (status.topology) this.updateTopologyUI(status.topology);
      if (status.localized_zone) this.updateLocalizedZone(status.localized_zone);
      if (status.nodes) this.renderNodes(status.nodes);
    } catch (err) {
      console.error("Failed to sync initial status:", err);
    }
  }

  initEventListeners() {
    // Mode selector
    if (this.sourceModeSelect) {
      this.sourceModeSelect.addEventListener('change', (e) => {
        this.setMode(e.target.value);
      });
    }

    // Sensitivity Slider
    if (this.sensitivitySlider) {
      this.sensitivitySlider.addEventListener('input', (e) => {
        const val = parseFloat(e.target.value);
        if (this.sensitivityBadge) this.sensitivityBadge.textContent = `${val.toFixed(1)}x`;
      });
      this.sensitivitySlider.addEventListener('change', (e) => {
        this.setSensitivity(parseFloat(e.target.value));
      });
    }

    // Recalibrate
    if (this.recalibrateBtn) {
      this.recalibrateBtn.addEventListener('click', () => this.calibrate());
    }

    // Sound Arm Toggle
    if (this.soundToggleBtn) {
      this.soundToggleBtn.addEventListener('click', () => this.toggleSound());
    }

    // Test Alarm
    if (this.testAlarmBtn) {
      this.testAlarmBtn.addEventListener('click', () => {
        if (window.tacticalAlarm) {
          window.tacticalAlarm.playTestBeep();
        }
      });
    }

    // Export CSV
    if (this.exportCsvBtn) {
      this.exportCsvBtn.addEventListener('click', () => {
        window.location.href = '/api/export_logs';
      });
    }

    // Clear Logs
    if (this.clearLogsBtn) {
      this.clearLogsBtn.addEventListener('click', () => this.clearLogs());
    }

    // Topology Switcher
    if (this.topoOppositeBtn) {
      this.topoOppositeBtn.addEventListener('click', () => this.setTopology('opposite'));
    }
    if (this.topoCollinearBtn) {
      this.topoCollinearBtn.addEventListener('click', () => this.setTopology('collinear'));
    }

    // Global trigger sim function
    window.triggerSim = (mode) => this.triggerSimulation(mode);
  }

  startClock() {
    setInterval(() => {
      if (this.systemClock) {
        const now = new Date();
        this.systemClock.textContent = `SYSTEM TIME: ${now.toTimeString().split(' ')[0]} UTC+5:30`;
      }
    }, 1000);
  }

  connectWebSocket() {
    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const wsUrl = `${protocol}//${window.location.host}/ws/telemetry`;

    this.ws = new WebSocket(wsUrl);

    this.ws.onopen = () => {
      this.setConnectionState(true);
      if (this.reconnectTimer) {
        clearInterval(this.reconnectTimer);
        this.reconnectTimer = null;
      }
    };

    this.ws.onmessage = (event) => {
      try {
        const msg = JSON.parse(event.data);
        if (msg.type === 'telemetry') {
          this.handleTelemetry(msg);
        }
      } catch (err) {
        console.error("Telemetry parse error:", err);
      }
    };

    this.ws.onclose = () => {
      this.setConnectionState(false);
      this.scheduleReconnect();
    };

    this.ws.onerror = () => {
      this.setConnectionState(false);
    };
  }

  scheduleReconnect() {
    if (!this.reconnectTimer) {
      this.reconnectTimer = setInterval(() => {
        this.connectWebSocket();
      }, 2000);
    }
  }

  setConnectionState(online) {
    if (online) {
      if (this.connBadge) {
        this.connBadge.style.borderColor = 'rgba(0, 255, 136, 0.3)';
        this.connBadge.style.color = 'var(--color-green)';
      }
      if (this.connText) this.connText.textContent = 'ONLINE (LOCKED)';
    } else {
      if (this.connBadge) {
        this.connBadge.style.borderColor = 'rgba(255, 0, 60, 0.5)';
        this.connBadge.style.color = 'var(--color-red)';
      }
      if (this.connText) this.connText.textContent = 'DISCONNECTED';
    }
  }

  handleTelemetry(data) {
    // 1. Update Metrics
    if (this.currentScoreVal) this.currentScoreVal.textContent = data.score.toFixed(3);
    if (this.currentThreshVal) this.currentThreshVal.textContent = data.threshold.toFixed(3);
    if (this.rssiVal) this.rssiVal.textContent = data.rssi.toFixed(1);
    if (this.noiseVal) this.noiseVal.textContent = `${data.noise_floor.toFixed(1)} dBm`;
    if (this.fpsVal) this.fpsVal.textContent = `${data.fps} FPS`;
    if (this.totalBreachesVal) this.totalBreachesVal.textContent = data.total_breaches;

    // 2. Update HUD Status & Threat Level
    const state = data.state;
    this.updateHUDState(state, data.score, data.threshold, data.is_calibrating, data.calibration_remaining_s, data.detection_mode || 'NONE');
    if (data.topology) this.updateTopologyUI(data.topology);
    if (data.localized_zone) this.updateLocalizedZone(data.localized_zone);
    if (data.nodes) this.renderNodes(data.nodes);

    // 3. Trigger Siren Audio on Breach
    if (state === 'BREACH_CONFIRMED' && this.lastState !== 'BREACH_CONFIRMED') {
      if (window.tacticalAlarm && this.soundArmed) {
        window.tacticalAlarm.triggerAlarm(2200);
      }
      this.fetchRecentEvents(); // Refresh breach log
    }
    this.lastState = state;

    // 4. Feed Canvas Chart Renderer
    if (window.tacticalCharts) {
      window.tacticalCharts.pushTelemetry(data.score, data.threshold, state, data.subcarriers);
      window.tacticalCharts.render(data.subcarriers);
    }

    // 5. Update 3D Island Studio
    if (window.islandStudio) {
      window.islandStudio.updateFromTelemetry(data);
    }
  }

  updateHUDState(state, score, threshold, isCalibrating = false, calRemaining = 0, detectionMode = 'NONE') {
    if (!this.perimeterCard) return;

    this.perimeterCard.className = 'perimeter-status-card';

    if (isCalibrating) {
      this.perimeterCard.classList.add('state-perturbation');
      if (this.hudSymbol) this.hudSymbol.textContent = '🎯';
      if (this.hudStateText) this.hudStateText.textContent = `CALIBRATING BASELINE (${calRemaining.toFixed(1)}s)`;
      if (this.confidenceVal) this.confidenceVal.textContent = '0.0%';
      return;
    }

    if (state === 'IDLE') {
      this.perimeterCard.classList.add('state-idle');
      if (this.hudSymbol) this.hudSymbol.textContent = '🟢';
      if (this.hudStateText) this.hudStateText.textContent = 'PERIMETER SECURE';
      if (this.confidenceVal) this.confidenceVal.textContent = '0.0%';
    } else if (state === 'PERTURBATION') {
      this.perimeterCard.classList.add('state-perturbation');
      if (this.hudSymbol) this.hudSymbol.textContent = '🟡';
      if (this.hudStateText) this.hudStateText.textContent = 'RF DISTURBANCE DETECTED';
      const conf = Math.min(85.0, (score / Math.max(0.01, threshold)) * 50.0);
      if (this.confidenceVal) this.confidenceVal.textContent = `${conf.toFixed(1)}%`;
    } else if (state === 'BREACH_CONFIRMED') {
      this.perimeterCard.classList.add('state-breach');
      if (detectionMode === 'STATIC_PRESENCE') {
        if (this.hudSymbol) this.hudSymbol.textContent = '🧍';
        if (this.hudStateText) this.hudStateText.textContent = 'STATIC PRESENCE / OBSTRUCTION DETECTED';
      } else if (detectionMode === 'HYBRID') {
        if (this.hudSymbol) this.hudSymbol.textContent = '🚨';
        if (this.hudStateText) this.hudStateText.textContent = 'INTRUDER BREACH (MOTION + PRESENCE)';
      } else {
        if (this.hudSymbol) this.hudSymbol.textContent = '🚨';
        if (this.hudStateText) this.hudStateText.textContent = 'INTRUDER TRESPASS DETECTED';
      }
      const conf = Math.min(99.9, Math.max(75.0, 50.0 + 15.0 * (score / Math.max(0.01, threshold))));
      if (this.confidenceVal) this.confidenceVal.textContent = `${conf.toFixed(1)}%`;
    } else if (state === 'COOLDOWN') {
      this.perimeterCard.classList.add('state-cooldown');
      if (this.hudSymbol) this.hudSymbol.textContent = '🔵';
      if (this.hudStateText) this.hudStateText.textContent = 'PERIMETER RESET (COOLDOWN)';
    }
  }

  async setTopology(topology) {
    try {
      const res = await fetch('/api/topology', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ topology }),
      });
      const data = await res.json();
      if (data.topology) this.updateTopologyUI(data.topology);
      if (data.localized_zone) this.updateLocalizedZone(data.localized_zone);
    } catch (err) {
      console.error("Failed to switch topology:", err);
    }
  }

  updateTopologyUI(topology) {
    if (this.topoOppositeBtn) this.topoOppositeBtn.classList.toggle('active', topology === 'opposite');
    if (this.topoCollinearBtn) this.topoCollinearBtn.classList.toggle('active', topology === 'collinear');
  }

  updateLocalizedZone(zoneText) {
    if (!this.localizedZoneVal) return;
    this.localizedZoneVal.textContent = zoneText;
    this.localizedZoneVal.classList.toggle('alert', zoneText !== 'PERIMETER SECURE');
  }

  renderNodes(nodes) {
    if (!this.nodesGrid || !nodes) return;
    const entries = Object.values(nodes);
    this.nodesGrid.innerHTML = entries.map((n) => {
      const cls = [
        'node-card',
        n.online ? '' : 'offline',
        n.state === 'BREACH_CONFIRMED' ? 'state-breach' : (n.state === 'PERTURBATION' ? 'state-perturbation' : ''),
      ].filter(Boolean).join(' ');
      const badge = n.online ? `${n.fps} FPS` : 'OFFLINE';
      return `
        <div class="${cls}">
          <div class="node-card-header">
            <span>📡 ${n.node_id}</span>
            <span class="node-pill ${n.online ? '' : 'offline'}">${badge}</span>
          </div>
          <div class="node-card-metrics">
            <span>RSSI: ${n.rssi} dBm (CH ${n.channel})</span>
            <span>${n.state}</span>
          </div>
          <div class="node-card-metrics">
            <span>Score: ${Number(n.score).toFixed(2)} / ${Number(n.threshold).toFixed(2)}</span>
            <span>${n.is_calibrating ? 'CALIBRATING' : n.detection_mode}</span>
          </div>
        </div>
      `;
    }).join('');
  }

  async setMode(mode) {
    try {
      await fetch('/api/mode', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ mode }),
      });
    } catch (err) {
      console.error("Failed to switch mode:", err);
    }
  }

  async setSensitivity(val) {
    try {
      await fetch('/api/sensitivity', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ sensitivity: val }),
      });
    } catch (err) {
      console.error("Failed to set sensitivity:", err);
    }
  }

  async triggerSimulation(mode) {
    try {
      await fetch('/api/trigger_simulation', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ mode }),
      });
    } catch (err) {
      console.error("Failed to trigger simulation:", err);
    }
  }

  async calibrate() {
    try {
      if (this.calTimer) {
        clearInterval(this.calTimer);
      }
      if (this.recalibrateBtn) {
        this.recalibrateBtn.classList.add('btn-warning');
        this.recalibrateBtn.disabled = true;
      }
      await fetch('/api/calibrate', { method: 'POST' });

      let remaining = 10;
      if (this.recalibrateBtn) {
        this.recalibrateBtn.innerHTML = `<span class="btn-icon">⏳</span> Calibrating (${remaining}s)...`;
      }
      this.calTimer = setInterval(() => {
        remaining -= 1;
        if (remaining > 0) {
          if (this.recalibrateBtn) {
            this.recalibrateBtn.innerHTML = `<span class="btn-icon">⏳</span> Calibrating (${remaining}s)...`;
          }
        } else {
          clearInterval(this.calTimer);
          this.calTimer = null;
          if (this.recalibrateBtn) {
            this.recalibrateBtn.classList.remove('btn-warning');
            this.recalibrateBtn.disabled = false;
            this.recalibrateBtn.innerHTML = `<span class="btn-icon">🎯</span> Recalibrate`;
          }
        }
      }, 1000);
    } catch (err) {
      console.error("Failed to calibrate:", err);
      if (this.recalibrateBtn) {
        this.recalibrateBtn.classList.remove('btn-warning');
        this.recalibrateBtn.disabled = false;
        this.recalibrateBtn.innerHTML = `<span class="btn-icon">🎯</span> Recalibrate`;
      }
    }
  }

  toggleSound() {
    this.soundArmed = !this.soundArmed;
    if (window.tacticalAlarm) {
      window.tacticalAlarm.setArmed(this.soundArmed);
    }
    if (this.soundToggleBtn) {
      if (this.soundArmed) {
        this.soundToggleBtn.classList.add('active');
        if (this.soundLabel) this.soundLabel.textContent = 'SIREN ARMED';
        if (this.soundIcon) this.soundIcon.textContent = '🔊';
      } else {
        this.soundToggleBtn.classList.remove('active');
        if (this.soundLabel) this.soundLabel.textContent = 'SIREN MUTED';
        if (this.soundIcon) this.soundIcon.textContent = '🔇';
      }
    }
  }

  async fetchRecentEvents() {
    try {
      const res = await fetch('/api/events');
      const events = await res.json();
      this.renderBreachTable(events);
    } catch (err) {
      console.error("Failed to fetch events:", err);
    }
  }

  async clearLogs() {
    try {
      await fetch('/api/events/clear', { method: 'POST' });
      this.renderBreachTable([]);
      if (this.totalBreachesVal) this.totalBreachesVal.textContent = '0';
    } catch (err) {
      console.error("Failed to clear logs:", err);
    }
  }

  renderBreachTable(events) {
    if (!this.breachTableBody) return;

    if (!events || events.length === 0) {
      this.breachTableBody.innerHTML = `
        <tr>
          <td colspan="6" class="empty-row">No security breaches detected. Perimeter clear.</td>
        </tr>
      `;
      return;
    }

    this.breachTableBody.innerHTML = events.map(ev => `
      <tr>
        <td style="color: var(--color-cyan); font-weight: 700;">${ev.event_id}</td>
        <td>${ev.timestamp}</td>
        <td>${ev.duration_sec}s</td>
        <td style="color: var(--color-amber);">${ev.peak_score}</td>
        <td style="color: ${ev.confidence > 80 ? 'var(--color-red)' : 'var(--color-amber)'};">${ev.confidence}%</td>
        <td><span class="status-badge-${ev.status.toLowerCase()}">${ev.status}</span></td>
      </tr>
    `).join('');
  }
}

// 3D Island Studio Global Event Wireups
function initIslandStudioControls() {
  const container = document.getElementById('island3dContainer');
  if (container && window.Island3DStudio) {
    window.islandStudio = new Island3DStudio('island3dContainer');
  }

  // Island Radius Slider
  const radiusSlider = document.getElementById('islandRadiusSlider');
  const radiusVal = document.getElementById('islandRadiusVal');
  if (radiusSlider && radiusVal) {
    radiusSlider.addEventListener('input', (e) => {
      radiusVal.textContent = `${e.target.value}m`;
      if (window.islandStudio) {
        window.islandStudio.islandRadius = parseFloat(e.target.value);
        window.islandStudio.buildIslandTerrain();
      }
    });
    radiusSlider.addEventListener('change', () => syncIslandConfig());
  }

  // Terrain Elevation Slider
  const elevSlider = document.getElementById('terrainElevSlider');
  const elevVal = document.getElementById('terrainElevVal');
  if (elevSlider && elevVal) {
    elevSlider.addEventListener('input', (e) => {
      elevVal.textContent = `${e.target.value}m`;
      if (window.islandStudio) {
        window.islandStudio.terrainElevation = parseFloat(e.target.value);
        window.islandStudio.buildIslandTerrain();
      }
    });
    elevSlider.addEventListener('change', () => syncIslandConfig());
  }

  // Carrier Frequency Select
  const freqSelect = document.getElementById('freqSelect');
  const fresnelTag = document.getElementById('fresnelRadiusTag');
  if (freqSelect) {
    freqSelect.addEventListener('change', (e) => {
      const freq = parseFloat(e.target.value);
      if (window.islandStudio) window.islandStudio.setFrequencyGhz(freq);
      if (fresnelTag) {
        fresnelTag.textContent = freq < 3.0 ? 'FRESNEL RADIUS: 0.56m (2.4 GHz)' : 'FRESNEL RADIUS: 0.39m (5.0 GHz)';
      }
      fetch('/api/island/node', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ node_id: 'TX-01', x: -18.0, y: 0.0, z: 1.8, freq_ghz: freq }),
      });
    });
  }

  // Weather Sliders
  const fogSlider = document.getElementById('fogSlider');
  const fogVal = document.getElementById('fogVal');
  const rainSlider = document.getElementById('rainSlider');
  const rainVal = document.getElementById('rainVal');

  const updateWeather = () => {
    const fog = parseFloat(fogSlider.value) / 100.0;
    const rain = parseFloat(rainSlider.value) / 100.0;
    if (fogVal) fogVal.textContent = `${fogSlider.value}%`;
    if (rainVal) rainVal.textContent = `${rainSlider.value}%`;
    if (window.islandStudio) window.islandStudio.setWeather(fog, rain);
    syncIslandConfig();
  };

  if (fogSlider) fogSlider.addEventListener('input', updateWeather);
  if (rainSlider) rainSlider.addEventListener('input', updateWeather);

  // Vision Mode Switcher
  window.setIslandVision = (mode) => {
    document.querySelectorAll('.view-mode-tabs .tab-btn').forEach(b => b.classList.remove('active'));
    const btn = document.getElementById(`viewMode${mode.charAt(0).toUpperCase() + mode.slice(1)}`);
    if (btn) btn.classList.add('active');
    if (window.islandStudio) window.islandStudio.setVisionMode(mode);
  };

  // Launch 3D Intrusion
  window.trigger3dInfiltration = () => {
    const modeSelect = document.getElementById('intruderModeSelect');
    const mode = modeSelect ? modeSelect.value : 'walk';
    fetch('/api/island/intruder', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ mode: mode }),
    });
  };

  function syncIslandConfig() {
    const radius = radiusSlider ? parseFloat(radiusSlider.value) : 50.0;
    const elev = elevSlider ? parseFloat(elevSlider.value) : 8.0;
    const fog = fogSlider ? parseFloat(fogSlider.value) / 100.0 : 0.2;
    const rain = rainSlider ? parseFloat(rainSlider.value) / 100.0 : 0.0;

    fetch('/api/island/config', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        island_radius: radius,
        terrain_elevation: elev,
        fog_density: fog,
        rain_intensity: rain,
      }),
    });
  }
}

// Instantiate on load
window.addEventListener('DOMContentLoaded', () => {
  window.tacticalApp = new TacticalApp();
  initIslandStudioControls();
});
