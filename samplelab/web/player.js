'use strict';
// Streams raw samples and schedules them back to back: loops and switches are gapless and exact,
// and an hour-long recording never has to be loaded as a whole.
class Player {
  constructor() { this.ctxs = {}; this.volume = 1; this.run = 0; this.playing = false; this.onstop = () => {}; }

  // src: {ref, sr, channels, frames, gain?, offset?}   from/loop in seconds of src
  async play(src, {from = 0, start = 0, end = src.frames / src.sr, loop = false} = {}) {
    this.stop(true);
    const run = ++this.run, sr = src.sr;
    this.ctx = this.ctxs[sr] ??= new AudioContext({sampleRate: sr});
    if (this.ctx.state === 'suspended') this.ctx.resume();
    this.src = src; this.playing = true; this.log = []; this.nodes = new Set(); this.cache = new Map();
    this.gain = this.ctx.createGain(); this.gain.connect(this.ctx.destination); this.setVolume(this.volume);
    this.a = Math.max(0, Math.round(start * sr)); this.b = Math.min(src.frames, Math.round(end * sr));
    this.loop = loop && this.b - this.a > sr * 0.02;
    this.next = Math.min(Math.max(Math.round(from * sr), 0), src.frames);
    if (this.next >= this.b) this.next = this.a;
    this.when = 0; this.first = true; this.finished = false;
    try { while (run === this.run && !this.finished) { await this.fill(run); await new Promise(r => setTimeout(r, 60)); } }
    catch (e) { if (run === this.run) { this.stop(); throw e; } }
  }

  async fill(run) {
    const {ctx, src} = this, sr = src.sr;
    while (run === this.run && !this.finished && this.when < ctx.currentTime + 1.5) {
      const from = this.next, n = Math.min(this.b - from, Math.round(sr * (this.first ? 0.6 : 3)));
      if (n <= 0) { this.finish(run); return; }
      const buf = await this.load(src, from, n);
      if (run !== this.run) return;
      this.when = Math.max(this.when, ctx.currentTime + 0.03);
      const node = ctx.createBufferSource();
      node.buffer = buf; node.connect(this.gain); node.start(this.when);
      this.nodes.add(node); node.onended = () => this.nodes.delete(node);
      this.log.push({t: this.when, from, n}); if (this.log.length > 400) this.log.shift();
      this.when += n / sr; this.next = from + n; this.first = false;
      if (this.next >= this.b) { if (this.loop) this.next = this.a; else this.finish(run); }
    }
  }

  async load(src, from, n) {
    const k = src.ref + ':' + from + ':' + n;
    if (this.cache.has(k)) return this.cache.get(k);
    const r = await fetch(`/api/pcm?ref=${encodeURIComponent(src.ref)}&from=${from}&count=${n}`);
    if (!r.ok) throw Error((await r.json()).error);
    const x = new Int16Array(await r.arrayBuffer()), c = src.channels;
    const buf = this.ctxs[src.sr].createBuffer(c, Math.max(1, x.length / c), src.sr);
    for (let ch = 0; ch < c; ch++) { const d = buf.getChannelData(ch); for (let i = ch, j = 0; i < x.length; i += c) d[j++] = x[i] / 32768; }
    if (this.cache.size > 12) this.cache.delete(this.cache.keys().next().value);
    this.cache.set(k, buf);
    return buf;
  }

  finish(run) {
    this.finished = true;
    setTimeout(() => { if (run === this.run) this.stop(); }, Math.max(0, (this.when - this.ctx.currentTime) * 1000));
  }

  // seconds within src
  position() {
    if (!this.playing || !this.log.length) return null;
    const t = this.ctx.currentTime - (this.ctx.outputLatency || 0);
    let e = this.log[0];
    for (const x of this.log) if (x.t <= t) e = x; else break;
    return (e.from + Math.min(e.n, Math.max(0, (t - e.t) * this.src.sr))) / this.src.sr;
  }

  setVolume(v) { this.volume = v; if (this.gain) this.gain.gain.value = v * v * (this.src?.gain ?? 1); }

  stop(silent) {
    const was = this.playing;
    this.run++; this.playing = false;
    if (this.gain) {
      const g = this.gain, t = this.ctx.currentTime, nodes = this.nodes;
      g.gain.setValueAtTime(g.gain.value, t); g.gain.linearRampToValueAtTime(0, t + 0.008);   // no click
      setTimeout(() => { for (const n of nodes) try { n.stop(); } catch {} g.disconnect(); }, 30);
      this.gain = null;
    }
    if (was && !silent) this.onstop();
  }
}
