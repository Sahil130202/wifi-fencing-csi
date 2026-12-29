/**
 * High-Performance HTML5 Canvas Chart and Spectrogram Renderer
 */

class TacticalChartRenderer {
  constructor() {
    this.oscCanvas = document.getElementById('oscilloscopeCanvas');
    this.waterfallCanvas = document.getElementById('waterfallCanvas');
    this.subcarrierCanvas = document.getElementById('subcarrierProfileCanvas');

    this.oscCtx = this.oscCanvas ? this.oscCanvas.getContext('2d') : null;
    this.waterfallCtx = this.waterfallCanvas ? this.waterfallCanvas.getContext('2d') : null;
    this.subcarrierCtx = this.subcarrierCanvas ? this.subcarrierCanvas.getContext('2d') : null;

    // Buffer limits
    this.maxPoints = 160;
    this.scoreHistory = [];
    this.threshHistory = [];
    this.stateHistory = [];

    // Waterfall memory
    this.maxWaterfallColumns = 160;
    this.waterfallHistory = []; // Array of arrays of subcarrier amplitudes

    // DPR Scaling for crisp canvas
    this.initCanvasDPI();
    window.addEventListener('resize', () => this.initCanvasDPI());
  }

  initCanvasDPI() {
    [this.oscCanvas, this.waterfallCanvas, this.subcarrierCanvas].forEach(canvas => {
      if (!canvas) return;
      const rect = canvas.parentElement.getBoundingClientRect();
      const dpr = window.devicePixelRatio || 1;
      canvas.width = rect.width * dpr;
      canvas.height = rect.height * dpr;
      const ctx = canvas.getContext('2d');
      ctx.scale(dpr, dpr);
      canvas.style.width = `${rect.width}px`;
      canvas.style.height = `${rect.height}px`;
    });
  }

  pushTelemetry(score, threshold, state, subcarriers) {
    // Oscilloscope history
    this.scoreHistory.push(score);
    this.threshHistory.push(threshold);
    this.stateHistory.push(state);

    if (this.scoreHistory.length > this.maxPoints) {
      this.scoreHistory.shift();
      this.threshHistory.shift();
      this.stateHistory.shift();
    }

    // Waterfall history
    if (subcarriers && subcarriers.length > 0) {
      this.waterfallHistory.push(subcarriers);
      if (this.waterfallHistory.length > this.maxWaterfallColumns) {
        this.waterfallHistory.shift();
      }
    }
  }

  render(latestSubcarriers = []) {
    this.renderOscilloscope();
    this.renderWaterfall();
    this.renderSubcarrierProfile(latestSubcarriers);
  }

  /* ==========================================================================
     1. OSCILLOSCOPE (SCORE vs CFAR THRESHOLD)
     ========================================================================== */
  renderOscilloscope() {
    if (!this.oscCtx || this.scoreHistory.length < 2) return;
    const ctx = this.oscCtx;
    const w = this.oscCanvas.parentElement.clientWidth;
    const h = this.oscCanvas.parentElement.clientHeight;

    ctx.clearRect(0, 0, w, h);

    // Gridlines
    ctx.strokeStyle = 'rgba(255, 255, 255, 0.06)';
    ctx.lineWidth = 1;
    for (let y = 0; y < h; y += 40) {
      ctx.beginPath();
      ctx.moveTo(0, y);
      ctx.lineTo(w, y);
      ctx.stroke();
    }

    // Dynamic Y scaling
    const maxScore = Math.max(1.5, ...this.scoreHistory, ...this.threshHistory);
    const yScale = (h - 30) / maxScore;

    const getX = (i) => (i / (this.maxPoints - 1)) * w;
    const getY = (val) => h - 15 - (val * yScale);

    // 1. Draw Threshold Area / Line (Dashed Gold)
    ctx.beginPath();
    ctx.strokeStyle = '#ffb700';
    ctx.lineWidth = 1.5;
    ctx.setLineDash([4, 4]);
    for (let i = 0; i < this.threshHistory.length; i++) {
      const x = getX(i);
      const y = getY(this.threshHistory[i]);
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    }
    ctx.stroke();
    ctx.setLineDash([]); // Reset dash

    // 2. Draw Score Filled Gradient & Line (Cyan)
    ctx.beginPath();
    const grad = ctx.createLinearGradient(0, 0, 0, h);
    grad.addColorStop(0, 'rgba(0, 240, 255, 0.35)');
    grad.addColorStop(1, 'rgba(0, 240, 255, 0.0)');
    ctx.fillStyle = grad;

    for (let i = 0; i < this.scoreHistory.length; i++) {
      const x = getX(i);
      const y = getY(this.scoreHistory[i]);
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    }
    ctx.lineTo(getX(this.scoreHistory.length - 1), h);
    ctx.lineTo(getX(0), h);
    ctx.closePath();
    ctx.fill();

    // Score Line Stroke with State-based color (Red on breach)
    ctx.beginPath();
    ctx.lineWidth = 2.2;
    for (let i = 0; i < this.scoreHistory.length; i++) {
      const x = getX(i);
      const y = getY(this.scoreHistory[i]);
      const state = this.stateHistory[i];

      if (state === 'BREACH_CONFIRMED') {
        ctx.strokeStyle = '#ff003c';
      } else if (state === 'PERTURBATION') {
        ctx.strokeStyle = '#ffb700';
      } else {
        ctx.strokeStyle = '#00f0ff';
      }

      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    }
    ctx.stroke();
  }

  /* ==========================================================================
     2. SUBCARRIER SPECTROGRAM WATERFALL
     ========================================================================== */
  renderWaterfall() {
    if (!this.waterfallCtx || this.waterfallHistory.length === 0) return;
    const ctx = this.waterfallCtx;
    const w = this.waterfallCanvas.parentElement.clientWidth;
    const h = this.waterfallCanvas.parentElement.clientHeight;

    ctx.clearRect(0, 0, w, h);

    const numCols = this.waterfallHistory.length;
    const numSubcarriers = this.waterfallHistory[0].length || 64;
    const colWidth = Math.max(1, w / this.maxWaterfallColumns);
    const rowHeight = h / numSubcarriers;

    for (let c = 0; c < numCols; c++) {
      const colData = this.waterfallHistory[c];
      const x = c * colWidth;

      for (let r = 0; r < numSubcarriers; r++) {
        const val = colData[r] || 0;
        const y = h - (r + 1) * rowHeight; // Low subcarriers at bottom

        // Colormap: Deep slate -> Cyan -> Amber -> Threat Red
        ctx.fillStyle = this.getHeatmapColor(val);
        ctx.fillRect(x, y, colWidth + 0.5, rowHeight + 0.5);
      }
    }
  }

  getHeatmapColor(val) {
    // Normal amplitude ranges around 10 - 45
    const norm = Math.min(1.0, Math.max(0.0, (val - 5.0) / 40.0));
    if (norm < 0.25) {
      // Dark navy to deep blue
      const t = norm / 0.25;
      return `rgb(${Math.round(8 + t * 0)}, ${Math.round(15 + t * 40)}, ${Math.round(40 + t * 120)})`;
    } else if (norm < 0.6) {
      // Deep blue to cyan
      const t = (norm - 0.25) / 0.35;
      return `rgb(${Math.round(0 + t * 0)}, ${Math.round(55 + t * 185)}, ${Math.round(160 + t * 95)})`;
    } else if (norm < 0.85) {
      // Cyan to bright amber
      const t = (norm - 0.6) / 0.25;
      return `rgb(${Math.round(t * 255)}, ${Math.round(240 - t * 50)}, ${Math.round(255 - t * 255)})`;
    } else {
      // Bright amber to alarm red
      const t = (norm - 0.85) / 0.15;
      return `rgb(255, ${Math.round(190 - t * 190)}, ${Math.round(t * 60)})`;
    }
  }

  /* ==========================================================================
     3. SUBCARRIER INSTANTANEOUS PROFILE
     ========================================================================== */
  renderSubcarrierProfile(subcarriers) {
    if (!this.subcarrierCtx || !subcarriers || subcarriers.length === 0) return;
    const ctx = this.subcarrierCtx;
    const w = this.subcarrierCanvas.parentElement.clientWidth;
    const h = this.subcarrierCanvas.parentElement.clientHeight;

    ctx.clearRect(0, 0, w, h);

    const n = subcarriers.length;
    const barWidth = Math.max(2, (w - 40) / n);
    const maxVal = Math.max(50, ...subcarriers);

    for (let i = 0; i < n; i++) {
      const val = subcarriers[i];
      const barH = (val / maxVal) * (h - 30);
      const x = 20 + i * barWidth;
      const y = h - 15 - barH;

      const grad = ctx.createLinearGradient(0, y, 0, h);
      grad.addColorStop(0, '#00f0ff');
      grad.addColorStop(1, 'rgba(0, 240, 255, 0.2)');

      ctx.fillStyle = grad;
      ctx.fillRect(x, y, barWidth - 1, barH);
    }
  }
}

window.tacticalCharts = new TacticalChartRenderer();
