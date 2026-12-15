// Rust port of SPEC.md. Build: cargo build --release
use std::collections::{HashMap, HashSet, VecDeque};
use std::fs;

struct Entry { gen: u64, size: u64, freq: u32, in_main: bool }

struct S3 {
    cap: u64, m: HashMap<u64, Entry>, small: VecDeque<(u64, u64)>, main: VecDeque<(u64, u64)>,
    ghost: HashMap<u64, u64>, gq: VecDeque<(u64, u64)>, sused: u64, mused: u64, nmain: u64, ngen: u64,
}

impl S3 {
    fn new(cap: u64) -> Self {
        S3 { cap, m: HashMap::new(), small: VecDeque::new(), main: VecDeque::new(), ghost: HashMap::new(),
             gq: VecDeque::new(), sused: 0, mused: 0, nmain: 0, ngen: 0 }
    }
    fn contains(&self, k: u64) -> bool { self.m.contains_key(&k) }
    fn hit(&mut self, k: u64) -> bool {
        match self.m.get_mut(&k) { Some(e) => { if e.freq < 3 { e.freq += 1 } true } None => false }
    }
    fn remove(&mut self, k: u64) {
        if let Some(e) = self.m.remove(&k) {
            if e.in_main { self.mused -= e.size; self.nmain -= 1 } else { self.sused -= e.size }
        }
    }
    fn gen(&mut self) -> u64 { self.ngen += 1; self.ngen }
    fn insert(&mut self, k: u64, size: u64, ev: &mut Vec<(u64, u64)>) {
        ev.clear();
        if self.m.contains_key(&k) { self.hit(k); return; }
        while self.sused + self.mused + size > self.cap && (self.sused > 0 || self.mused > 0) { self.evict_one(ev); }
        if size > self.cap { return; }
        let g = self.gen();
        if self.ghost.remove(&k).is_some() {
            self.m.insert(k, Entry { gen: g, size, freq: 0, in_main: true });
            self.main.push_back((k, g)); self.mused += size; self.nmain += 1;
        } else {
            self.m.insert(k, Entry { gen: g, size, freq: 0, in_main: false });
            self.small.push_back((k, g)); self.sused += size;
        }
    }
    fn evict_one(&mut self, ev: &mut Vec<(u64, u64)>) {
        if self.sused > 0 && (self.sused > self.cap / 10 || self.mused == 0) {
            let k = loop {
                let (k, g) = self.small.pop_front().unwrap();
                if let Some(e) = self.m.get(&k) { if e.gen == g && !e.in_main { break k; } }
            };
            let (freq, size) = { let e = &self.m[&k]; (e.freq, e.size) };
            if freq > 0 {
                let g = self.gen();
                let e = self.m.get_mut(&k).unwrap(); e.freq = 0; e.in_main = true; e.gen = g;
                self.main.push_back((k, g)); self.sused -= size; self.mused += size; self.nmain += 1;
            } else {
                self.m.remove(&k); self.sused -= size; ev.push((k, size));
                let gg = self.gen(); self.ghost.insert(k, gg); self.gq.push_back((k, gg));
                while self.ghost.len() as u64 > self.nmain + 1 {
                    let (kk, g2) = self.gq.pop_front().unwrap();
                    if self.ghost.get(&kk) == Some(&g2) { self.ghost.remove(&kk); }
                }
            }
        } else {
            let k = loop {
                let (k, g) = self.main.pop_front().unwrap();
                if let Some(e) = self.m.get(&k) { if e.gen == g { break k; } }
            };
            let (freq, size) = { let e = &self.m[&k]; (e.freq, e.size) };
            if freq > 0 {
                let g = self.gen();
                let e = self.m.get_mut(&k).unwrap(); e.freq -= 1; e.gen = g; self.main.push_back((k, g));
            } else {
                self.m.remove(&k); self.mused -= size; self.nmain -= 1; ev.push((k, size));
            }
        }
    }
}

fn rd(b: &[u8], i: usize) -> u64 { u64::from_le_bytes(b[i..i + 8].try_into().unwrap()) }

fn main() {
    let path = std::env::args().nth(1).unwrap();
    let b = fs::read(path).unwrap();
    let nf = rd(&b, 0) as usize; let na = rd(&b, 8) as usize;
    let (ram_cap, ssdc_cap, ssd_cap, epoch) = (rd(&b, 16), rd(&b, 24), rd(&b, 32), rd(&b, 40));
    let size: Vec<u64> = (0..nf).map(|i| rd(&b, 48 + 8 * i)).collect();
    let base = 48 + 8 * nf;
    let mut ram = S3::new(ram_cap); let mut ssdc = S3::new(ssdc_cap);
    let mut last_off = vec![-2i64; nf]; let mut runl = vec![0u64; nf]; let mut score = vec![0u64; nf];
    let mut pinned = vec![false; nf]; let mut dirty: HashSet<u64> = HashSet::new();
    let (mut s_ram, mut s_ssdc, mut s_ssd, mut s_hdd, mut lat, mut hw, mut hwb, mut moves, mut mb) = (0u64, 0u64, 0u64, 0u64, 0u64, 0u64, 0u64, 0u64, 0u64);
    let mut ssd_used = 0u64;
    let mut ev: Vec<(u64, u64)> = Vec::new(); let mut scratch: Vec<(u64, u64)> = Vec::new();
    let dd = |s: u64| if s < 4096 { 4096u128 } else { s as u128 };

    for j in 0..na {
        let p = base + 9 * j;
        let fid = u32::from_le_bytes(b[p..p + 4].try_into().unwrap()) as usize;
        let off = u32::from_le_bytes(b[p + 4..p + 8].try_into().unwrap()) as u64;
        let w = b[p + 8] != 0;
        let k = ((fid as u64) << 24) | off;
        let bsz = if size[fid] < 4096 { size[fid] } else { 4096 };
        if last_off[fid] == off as i64 - 1 { runl[fid] += 1 } else { runl[fid] = 0 }
        last_off[fid] = off as i64;

        let mut ram_ins = |ram: &mut S3, dirty: &mut HashSet<u64>, k: u64, d: bool, hw: &mut u64, hwb: &mut u64| {
            if d { dirty.insert(k); }
            ram.insert(k, bsz, &mut ev);
            if d && !ram.contains(k) { dirty.remove(&k); *hw += 1; *hwb += bsz; }
            for &(kk, s) in ev.iter() { if dirty.remove(&kk) { *hw += 1; *hwb += s; } }
        };
        if w {
            lat += 5; if ssdc.contains(k) { ssdc.remove(k); }
            ram_ins(&mut ram, &mut dirty, k, true, &mut hw, &mut hwb);
        } else if ram.hit(k) { lat += 5; s_ram += 1; }
        else if ssdc.hit(k) { lat += 800; s_ssdc += 1; ram_ins(&mut ram, &mut dirty, k, false, &mut hw, &mut hwb); }
        else {
            if pinned[fid] { lat += 1000; s_ssd += 1 } else { lat += 60000; s_hdd += 1 }
            score[fid] += 1;
            if !pinned[fid] && runl[fid] * 4096 < 4194304 { ssdc.insert(k, bsz, &mut scratch); }
            ram_ins(&mut ram, &mut dirty, k, false, &mut hw, &mut hwb);
        }
        if (j as u64 + 1) % epoch == 0 {
            let mut cands: Vec<usize> = (0..nf).filter(|&f| score[f] > 0 && !pinned[f]).collect();
            let mut res: Vec<usize> = (0..nf).filter(|&f| pinned[f]).collect();
            let key = |a: usize, b: usize| (score[a] as u128 * dd(size[b]), score[b] as u128 * dd(size[a]));
            cands.sort_by(|&a, &b| { let (x, y) = key(a, b); y.cmp(&x).then(a.cmp(&b)) });
            res.sort_by(|&a, &b| { let (x, y) = key(a, b); x.cmp(&y).then(a.cmp(&b)) });
            let mut i = 0;
            for &f in &cands {
                if ssd_used + size[f] <= ssd_cap { pinned[f] = true; ssd_used += size[f]; moves += 1; mb += size[f]; continue; }
                while ssd_used + size[f] > ssd_cap && i < res.len() {
                    let r = res[i];
                    if 2 * score[r] as u128 * dd(size[f]) >= score[f] as u128 * dd(size[r]) { break; }
                    pinned[r] = false; ssd_used -= size[r]; moves += 1; i += 1;
                }
                if ssd_used + size[f] <= ssd_cap { pinned[f] = true; ssd_used += size[f]; moves += 1; mb += size[f]; }
            }
        }
    }
    println!("{} {} {} {} {} {} {} {} {} {}", na, s_ram, s_ssdc, s_ssd, s_hdd, lat, hw, hwb, moves, mb);
}
