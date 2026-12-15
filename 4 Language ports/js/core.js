// JavaScript (Node.js) port of SPEC.md. Run: node core.js trace.bin
"use strict";
const fs = require("fs");

// keys are fid * 2^24 + off (< 2^53, exact as Numbers)
class Fifo {
  constructor() { this.k = new Float64Array(1024); this.g = new Float64Array(1024); this.head = 0; this.tail = 0; }
  push(kk, gg) {
    if (this.tail === this.k.length) {
      const n = this.tail - this.head;
      const cap = this.head > n ? this.k.length : this.k.length * 2;
      const nk = new Float64Array(cap), ng = new Float64Array(cap);
      nk.set(this.k.subarray(this.head, this.tail)); ng.set(this.g.subarray(this.head, this.tail));
      this.k = nk; this.g = ng; this.head = 0; this.tail = n;
    }
    this.k[this.tail] = kk; this.g[this.tail] = gg; this.tail++;
  }
}

class S3 {
  constructor(cap) {
    this.cap = cap; this.m = new Map(); this.ghost = new Map();
    this.small = new Fifo(); this.main = new Fifo(); this.gq = new Fifo();
    this.sused = 0; this.mused = 0; this.nmain = 0; this.ngen = 0;
  }
  contains(k) { return this.m.has(k); }
  hit(k) { const e = this.m.get(k); if (e === undefined) return false; if (e.freq < 3) e.freq++; return true; }
  remove(k) {
    const e = this.m.get(k); if (e === undefined) return;
    if (e.inMain) { this.mused -= e.size; this.nmain--; } else this.sused -= e.size;
    this.m.delete(k);
  }
  insert(k, size, ev) {
    ev.length = 0;
    if (this.m.has(k)) { this.hit(k); return; }
    while (this.sused + this.mused + size > this.cap && (this.sused > 0 || this.mused > 0)) this.evictOne(ev);
    if (size > this.cap) return;
    const g = ++this.ngen;
    if (this.ghost.has(k)) {
      this.ghost.delete(k);
      this.m.set(k, { gen: g, size, freq: 0, inMain: true }); this.main.push(k, g); this.mused += size; this.nmain++;
    } else {
      this.m.set(k, { gen: g, size, freq: 0, inMain: false }); this.small.push(k, g); this.sused += size;
    }
  }
  evictOne(ev) {
    if (this.sused > 0 && (this.sused > Math.floor(this.cap / 10) || this.mused === 0)) {
      let k, e;
      for (;;) { k = this.small.k[this.small.head]; const g = this.small.g[this.small.head]; this.small.head++; e = this.m.get(k); if (e !== undefined && e.gen === g && !e.inMain) break; }
      if (e.freq > 0) { e.freq = 0; e.inMain = true; e.gen = ++this.ngen; this.main.push(k, e.gen); this.sused -= e.size; this.mused += e.size; this.nmain++; }
      else {
        this.m.delete(k); this.sused -= e.size; ev.push(k, e.size);
        const gg = ++this.ngen; this.ghost.set(k, gg); this.gq.push(k, gg);
        while (this.ghost.size > this.nmain + 1) {
          const kk = this.gq.k[this.gq.head], g2 = this.gq.g[this.gq.head]; this.gq.head++;
          if (this.ghost.get(kk) === g2) this.ghost.delete(kk);
        }
      }
    } else {
      let k, e;
      for (;;) { k = this.main.k[this.main.head]; const g = this.main.g[this.main.head]; this.main.head++; e = this.m.get(k); if (e !== undefined && e.gen === g) break; }
      if (e.freq > 0) { e.freq--; e.gen = ++this.ngen; this.main.push(k, e.gen); }
      else { this.m.delete(k); this.mused -= e.size; this.nmain--; ev.push(k, e.size); }
    }
  }
}

const buf = fs.readFileSync(process.argv[2]);
const rd = (i) => Number(buf.readBigUInt64LE(i));
const nf = rd(0), na = rd(8), ramCap = rd(16), ssdcCap = rd(24), ssdCap = rd(32), epoch = rd(40);
const size = new Float64Array(nf);
for (let i = 0; i < nf; i++) size[i] = rd(48 + 8 * i);
const base = 48 + 8 * nf;
const ram = new S3(ramCap), ssdc = new S3(ssdcCap);
const lastOff = new Float64Array(nf).fill(-2), runl = new Float64Array(nf), score = new Float64Array(nf);
const pinned = new Uint8Array(nf);
const dirty = new Set();
let sRam = 0, sSsdc = 0, sSsd = 0, sHdd = 0, lat = 0, hw = 0, hwb = 0, moves = 0, mb = 0, ssdUsed = 0;
const ev = [], scratch = [];
const dd = (s) => (s < 4096 ? 4096 : s);
const LIM = 2 ** 53;
const prod = (a, b) => { const p = a * b; if (p >= LIM) throw new Error("product exceeds exact Number range"); return p; };

function ramIns(k, bsz, d) {
  if (d) dirty.add(k);
  ram.insert(k, bsz, ev);
  if (d && !ram.contains(k)) { dirty.delete(k); hw++; hwb += bsz; }
  for (let i = 0; i < ev.length; i += 2) if (dirty.delete(ev[i])) { hw++; hwb += ev[i + 1]; }
}

for (let j = 0; j < na; j++) {
  const p = base + 9 * j;
  const fid = buf.readUInt32LE(p), off = buf.readUInt32LE(p + 4), w = buf[p + 8] !== 0;
  const k = fid * 16777216 + off;
  const bsz = size[fid] < 4096 ? size[fid] : 4096;
  if (lastOff[fid] === off - 1) runl[fid]++; else runl[fid] = 0;
  lastOff[fid] = off;
  if (w) { lat += 5; if (ssdc.contains(k)) ssdc.remove(k); ramIns(k, bsz, true); }
  else if (ram.hit(k)) { lat += 5; sRam++; }
  else if (ssdc.hit(k)) { lat += 800; sSsdc++; ramIns(k, bsz, false); }
  else {
    if (pinned[fid]) { lat += 1000; sSsd++; } else { lat += 60000; sHdd++; }
    score[fid]++;
    if (!pinned[fid] && runl[fid] * 4096 < 4194304) ssdc.insert(k, bsz, scratch);
    ramIns(k, bsz, false);
  }
  if ((j + 1) % epoch === 0) {
    const cands = [], res = [];
    for (let f = 0; f < nf; f++) { if (pinned[f]) res.push(f); else if (score[f] > 0) cands.push(f); }
    const cmp = (a, b) => { const x = prod(score[a], dd(size[b])), y = prod(score[b], dd(size[a])); return x === y ? 0 : (x > y ? 1 : -1); };
    cands.sort((a, b) => { const c = cmp(a, b); return c !== 0 ? -c : a - b; });
    res.sort((a, b) => { const c = cmp(a, b); return c !== 0 ? c : a - b; });
    let i = 0;
    for (const f of cands) {
      if (ssdUsed + size[f] <= ssdCap) { pinned[f] = 1; ssdUsed += size[f]; moves++; mb += size[f]; continue; }
      while (ssdUsed + size[f] > ssdCap && i < res.length) {
        const r = res[i];
        if (prod(2 * score[r], dd(size[f])) >= prod(score[f], dd(size[r]))) break;
        pinned[r] = 0; ssdUsed -= size[r]; moves++; i++;
      }
      if (ssdUsed + size[f] <= ssdCap) { pinned[f] = 1; ssdUsed += size[f]; moves++; mb += size[f]; }
    }
  }
}
if (lat >= LIM || hwb >= LIM || mb >= LIM) throw new Error("total exceeds exact Number range");
console.log([na, sRam, sSsdc, sSsd, sHdd, lat, hw, hwb, moves, mb].join(" "));
