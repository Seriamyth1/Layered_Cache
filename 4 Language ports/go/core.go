// Go port of SPEC.md. Build: go build -o core core.go
package main

import (
	"encoding/binary"
	"fmt"
	"math/big"
	"os"
	"sort"
)

type entry struct {
	gen, size uint64
	freq      uint32
	inMain    bool
}
type item struct{ k, g uint64 }

// simple FIFO built on a slice with a moving head
type fifo struct {
	buf  []item
	head int
}

func (q *fifo) push(x item) { q.buf = append(q.buf, x) }
func (q *fifo) pop() item {
	x := q.buf[q.head]
	q.head++
	if q.head > 4096 && q.head*2 > len(q.buf) {
		q.buf = append([]item(nil), q.buf[q.head:]...)
		q.head = 0
	}
	return x
}

type s3 struct {
	cap, sused, mused, nmain, ngen uint64
	m                              map[uint64]*entry
	ghost                          map[uint64]uint64
	small, main, gq                fifo
}

func newS3(c uint64) *s3 { return &s3{cap: c, m: map[uint64]*entry{}, ghost: map[uint64]uint64{}} }
func (c *s3) contains(k uint64) bool { _, ok := c.m[k]; return ok }
func (c *s3) hit(k uint64) bool {
	e, ok := c.m[k]
	if !ok {
		return false
	}
	if e.freq < 3 {
		e.freq++
	}
	return true
}
func (c *s3) remove(k uint64) {
	e, ok := c.m[k]
	if !ok {
		return
	}
	if e.inMain {
		c.mused -= e.size
		c.nmain--
	} else {
		c.sused -= e.size
	}
	delete(c.m, k)
}
func (c *s3) gen() uint64 { c.ngen++; return c.ngen }
func (c *s3) insert(k, size uint64, ev *[]item) {
	*ev = (*ev)[:0]
	if _, ok := c.m[k]; ok {
		c.hit(k)
		return
	}
	for c.sused+c.mused+size > c.cap && (c.sused > 0 || c.mused > 0) {
		c.evictOne(ev)
	}
	if size > c.cap {
		return
	}
	g := c.gen()
	if _, ok := c.ghost[k]; ok {
		delete(c.ghost, k)
		c.m[k] = &entry{g, size, 0, true}
		c.main.push(item{k, g})
		c.mused += size
		c.nmain++
	} else {
		c.m[k] = &entry{g, size, 0, false}
		c.small.push(item{k, g})
		c.sused += size
	}
}
func (c *s3) evictOne(ev *[]item) {
	if c.sused > 0 && (c.sused > c.cap/10 || c.mused == 0) {
		var k uint64
		var e *entry
		for {
			it := c.small.pop()
			if x, ok := c.m[it.k]; ok && x.gen == it.g && !x.inMain {
				k, e = it.k, x
				break
			}
		}
		if e.freq > 0 {
			e.freq, e.inMain, e.gen = 0, true, c.gen()
			c.main.push(item{k, e.gen})
			c.sused -= e.size
			c.mused += e.size
			c.nmain++
		} else {
			delete(c.m, k)
			c.sused -= e.size
			*ev = append(*ev, item{k, e.size})
			gg := c.gen()
			c.ghost[k] = gg
			c.gq.push(item{k, gg})
			for uint64(len(c.ghost)) > c.nmain+1 {
				it := c.gq.pop()
				if v, ok := c.ghost[it.k]; ok && v == it.g {
					delete(c.ghost, it.k)
				}
			}
		}
	} else {
		var k uint64
		var e *entry
		for {
			it := c.main.pop()
			if x, ok := c.m[it.k]; ok && x.gen == it.g {
				k, e = it.k, x
				break
			}
		}
		if e.freq > 0 {
			e.freq--
			e.gen = c.gen()
			c.main.push(item{k, e.gen})
		} else {
			delete(c.m, k)
			c.mused -= e.size
			c.nmain--
			*ev = append(*ev, item{k, e.size})
		}
	}
}

func main() {
	b, err := os.ReadFile(os.Args[1])
	if err != nil {
		panic(err)
	}
	le := binary.LittleEndian
	nf, na := le.Uint64(b[0:]), le.Uint64(b[8:])
	ramCap, ssdcCap, ssdCap, epoch := le.Uint64(b[16:]), le.Uint64(b[24:]), le.Uint64(b[32:]), le.Uint64(b[40:])
	size := make([]uint64, nf)
	for i := range size {
		size[i] = le.Uint64(b[48+8*i:])
	}
	base := 48 + 8*int(nf)
	ram, ssdc := newS3(ramCap), newS3(ssdcCap)
	lastOff := make([]int64, nf)
	for i := range lastOff {
		lastOff[i] = -2
	}
	runl, score := make([]uint64, nf), make([]uint64, nf)
	pinned := make([]bool, nf)
	dirty := map[uint64]struct{}{}
	var sRam, sSsdc, sSsd, sHdd, lat, hw, hwb, moves, mb, ssdUsed uint64
	ev, scratch := []item{}, []item{}
	dd := func(s uint64) uint64 {
		if s < 4096 {
			return 4096
		}
		return s
	}
	// products fit in uint64 for these traces (checked), big.Int fallback if they would overflow
	mul := func(a, b uint64) *big.Int { return new(big.Int).Mul(new(big.Int).SetUint64(a), new(big.Int).SetUint64(b)) }
	cmpDense := func(a, b uint64) int {
		x, y := score[a], score[b]
		da, db := dd(size[a]), dd(size[b])
		if x < 1<<31 && db < 1<<32 && y < 1<<31 && da < 1<<32 {
			p, q := x*db, y*da
			if p != q {
				if p > q {
					return 1
				}
				return -1
			}
			return 0
		}
		return mul(x, db).Cmp(mul(y, da))
	}
	ramIns := func(k, bsz uint64, d bool) {
		if d {
			dirty[k] = struct{}{}
		}
		ram.insert(k, bsz, &ev)
		if d && !ram.contains(k) {
			delete(dirty, k)
			hw++
			hwb += bsz
		}
		for _, it := range ev {
			if _, ok := dirty[it.k]; ok {
				delete(dirty, it.k)
				hw++
				hwb += it.g
			}
		}
	}
	for j := uint64(0); j < na; j++ {
		p := base + 9*int(j)
		fid := uint64(le.Uint32(b[p:]))
		off := uint64(le.Uint32(b[p+4:]))
		w := b[p+8] != 0
		k := fid<<24 | off
		bsz := size[fid]
		if bsz > 4096 {
			bsz = 4096
		}
		if lastOff[fid] == int64(off)-1 {
			runl[fid]++
		} else {
			runl[fid] = 0
		}
		lastOff[fid] = int64(off)
		if w {
			lat += 5
			if ssdc.contains(k) {
				ssdc.remove(k)
			}
			ramIns(k, bsz, true)
		} else if ram.hit(k) {
			lat += 5
			sRam++
		} else if ssdc.hit(k) {
			lat += 800
			sSsdc++
			ramIns(k, bsz, false)
		} else {
			if pinned[fid] {
				lat += 1000
				sSsd++
			} else {
				lat += 60000
				sHdd++
			}
			score[fid]++
			if !pinned[fid] && runl[fid]*4096 < 4194304 {
				ssdc.insert(k, bsz, &scratch)
			}
			ramIns(k, bsz, false)
		}
		if (j+1)%epoch == 0 {
			var cands, res []uint64
			for f := uint64(0); f < nf; f++ {
				if pinned[f] {
					res = append(res, f)
				} else if score[f] > 0 {
					cands = append(cands, f)
				}
			}
			sort.Slice(cands, func(i, j int) bool {
				c := cmpDense(cands[i], cands[j])
				if c != 0 {
					return c > 0
				}
				return cands[i] < cands[j]
			})
			sort.Slice(res, func(i, j int) bool {
				c := cmpDense(res[i], res[j])
				if c != 0 {
					return c < 0
				}
				return res[i] < res[j]
			})
			i := 0
			for _, f := range cands {
				if ssdUsed+size[f] <= ssdCap {
					pinned[f] = true
					ssdUsed += size[f]
					moves++
					mb += size[f]
					continue
				}
				for ssdUsed+size[f] > ssdCap && i < len(res) {
					r := res[i]
					if mul(2*score[r], dd(size[f])).Cmp(mul(score[f], dd(size[r]))) >= 0 {
						break
					}
					pinned[r] = false
					ssdUsed -= size[r]
					moves++
					i++
				}
				if ssdUsed+size[f] <= ssdCap {
					pinned[f] = true
					ssdUsed += size[f]
					moves++
					mb += size[f]
				}
			}
		}
	}
	fmt.Println(na, sRam, sSsdc, sSsd, sHdd, lat, hw, hwb, moves, mb)
}
