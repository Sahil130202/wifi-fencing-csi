/**
 * Tactical Web Audio Siren & Alarm Generator for WiFi Fencing
 */
class TacticalAudioAlarm {
  constructor() {
    this.audioCtx = null;
    this.isArmed = true;
    this.isPlaying = false;
    this.oscillator1 = null;
    this.oscillator2 = null;
    this.gainNode = null;
    this.pulseInterval = null;
  }

  _initContext() {
    if (!this.audioCtx) {
      const AudioContextClass = window.AudioContext || window.webkitAudioContext;
      if (AudioContextClass) {
        this.audioCtx = new AudioContextClass();
      }
    }
    if (this.audioCtx && this.audioCtx.state === 'suspended') {
      this.audioCtx.resume();
    }
  }

  setArmed(armed) {
    this.isArmed = !!armed;
    if (!this.isArmed && this.isPlaying) {
      this.stopAlarm();
    }
  }

  triggerAlarm(durationMs = 1800) {
    if (!this.isArmed) return;
    this._initContext();
    if (!this.audioCtx) return;

    if (this.isPlaying) return; // Already alarming
    this.isPlaying = true;

    try {
      const now = this.audioCtx.currentTime;

      // Master gain
      this.gainNode = this.audioCtx.createGain();
      this.gainNode.gain.setValueAtTime(0.18, now);
      this.gainNode.connect(this.audioCtx.destination);

      // Dual Tactical Siren Oscillators (880 Hz & 1100 Hz warble)
      this.oscillator1 = this.audioCtx.createOscillator();
      this.oscillator1.type = 'sawtooth';
      this.oscillator1.frequency.setValueAtTime(880, now);

      this.oscillator2 = this.audioCtx.createOscillator();
      this.oscillator2.type = 'square';
      this.oscillator2.frequency.setValueAtTime(440, now);

      // Low Frequency Oscillator (LFO) for warble modulation
      const lfo = this.audioCtx.createOscillator();
      lfo.frequency.setValueAtTime(6.0, now); // 6 Hz warble pulse
      const lfoGain = this.audioCtx.createGain();
      lfoGain.gain.setValueAtTime(220, now);
      lfo.connect(lfoGain);
      lfoGain.connect(this.oscillator1.frequency);

      this.oscillator1.connect(this.gainNode);
      this.oscillator2.connect(this.gainNode);

      lfo.start(now);
      this.oscillator1.start(now);
      this.oscillator2.start(now);

      // Auto stop after duration
      setTimeout(() => {
        this.stopAlarm();
      }, durationMs);
    } catch (e) {
      console.warn("Audio alarm playback error:", e);
      this.isPlaying = false;
    }
  }

  stopAlarm() {
    if (!this.isPlaying) return;
    try {
      if (this.oscillator1) {
        this.oscillator1.stop();
        this.oscillator1.disconnect();
      }
      if (this.oscillator2) {
        this.oscillator2.stop();
        this.oscillator2.disconnect();
      }
      if (this.gainNode) {
        this.gainNode.disconnect();
      }
    } catch (e) {
      // Ignore cleanup error
    }
    this.oscillator1 = null;
    this.oscillator2 = null;
    this.gainNode = null;
    this.isPlaying = false;
  }

  playTestBeep() {
    this._initContext();
    if (!this.audioCtx) return;

    try {
      const now = this.audioCtx.currentTime;
      const osc = this.audioCtx.createOscillator();
      const gain = this.audioCtx.createGain();

      osc.type = 'sine';
      osc.frequency.setValueAtTime(1046.5, now); // C6 Note

      gain.gain.setValueAtTime(0.15, now);
      gain.gain.exponentialRampToValueAtTime(0.001, now + 0.3);

      osc.connect(gain);
      gain.connect(this.audioCtx.destination);

      osc.start(now);
      osc.stop(now + 0.35);
    } catch (e) {
      console.warn("Test beep error:", e);
    }
  }
}

window.tacticalAlarm = new TacticalAudioAlarm();
