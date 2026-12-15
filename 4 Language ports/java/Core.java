// Java port of SPEC.md. Build: javac Core.java ; run: java -Xmx4g Core trace.bin
import java.io.IOException;
import java.math.BigInteger;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.file.Files;
import java.nio.file.Paths;
import java.util.*;

public class Core {
    static final class Entry { long gen, size; int freq; boolean inMain; Entry(long g, long s, boolean m) { gen = g; size = s; inMain = m; } }

    // FIFO of (key, gen) pairs stored in two growable long arrays
    static final class Fifo {
        long[] k = new long[1024], g = new long[1024]; int head = 0, tail = 0;
        void push(long kk, long gg) {
            if (tail == k.length) {
                int n = tail - head;
                if (head > n) { System.arraycopy(k, head, k, 0, n); System.arraycopy(g, head, g, 0, n); }
                else { k = Arrays.copyOfRange(k, head, head + k.length * 2); g = Arrays.copyOfRange(g, head, head + g.length * 2); }
                head = 0; tail = n;
            }
            k[tail] = kk; g[tail] = gg; tail++;
        }
    }

    static final class S3 {
        long cap, sused, mused, nmain, ngen;
        HashMap<Long, Entry> m = new HashMap<>();
        HashMap<Long, Long> ghost = new HashMap<>();
        Fifo small = new Fifo(), main = new Fifo(), gq = new Fifo();
        S3(long c) { cap = c; }
        boolean contains(long k) { return m.containsKey(k); }
        boolean hit(long k) { Entry e = m.get(k); if (e == null) return false; if (e.freq < 3) e.freq++; return true; }
        void remove(long k) { Entry e = m.remove(k); if (e == null) return; if (e.inMain) { mused -= e.size; nmain--; } else sused -= e.size; }
        void insert(long k, long size, LongList ev) {
            ev.n = 0;
            if (m.containsKey(k)) { hit(k); return; }
            while (sused + mused + size > cap && (sused > 0 || mused > 0)) evictOne(ev);
            if (size > cap) return;
            long g = ++ngen;
            if (ghost.remove(k) != null) { m.put(k, new Entry(g, size, true)); main.push(k, g); mused += size; nmain++; }
            else { m.put(k, new Entry(g, size, false)); small.push(k, g); sused += size; }
        }
        void evictOne(LongList ev) {
            if (sused > 0 && (sused > cap / 10 || mused == 0)) {
                long k; Entry e;
                while (true) { k = small.k[small.head]; long g = small.g[small.head]; small.head++; e = m.get(k); if (e != null && e.gen == g && !e.inMain) break; }
                if (e.freq > 0) { e.freq = 0; e.inMain = true; e.gen = ++ngen; main.push(k, e.gen); sused -= e.size; mused += e.size; nmain++; }
                else {
                    m.remove(k); sused -= e.size; ev.add(k, e.size);
                    long gg = ++ngen; ghost.put(k, gg); gq.push(k, gg);
                    while (ghost.size() > nmain + 1) {
                        long kk = gq.k[gq.head], g2 = gq.g[gq.head]; gq.head++;
                        Long v = ghost.get(kk); if (v != null && v == g2) ghost.remove(kk);
                    }
                }
            } else {
                long k; Entry e;
                while (true) { k = main.k[main.head]; long g = main.g[main.head]; main.head++; e = m.get(k); if (e != null && e.gen == g) break; }
                if (e.freq > 0) { e.freq--; e.gen = ++ngen; main.push(k, e.gen); }
                else { m.remove(k); mused -= e.size; nmain--; ev.add(k, e.size); }
            }
        }
    }
    static final class LongList { long[] k = new long[64], s = new long[64]; int n; void add(long a, long b) { if (n == k.length) { k = Arrays.copyOf(k, n * 2); s = Arrays.copyOf(s, n * 2); } k[n] = a; s[n] = b; n++; } }

    static long[] size, score; static boolean[] pinned;
    static long dd(long s) { return s < 4096 ? 4096 : s; }
    static int cmpDense(int a, int b) {   // >0 if a is denser
        return Math.multiplyHigh(score[a], dd(size[b])) == 0 && Math.multiplyHigh(score[b], dd(size[a])) == 0
            ? Long.compareUnsigned(score[a] * dd(size[b]), score[b] * dd(size[a]))
            : BigInteger.valueOf(score[a]).multiply(BigInteger.valueOf(dd(size[b]))).compareTo(BigInteger.valueOf(score[b]).multiply(BigInteger.valueOf(dd(size[a]))));
    }

    public static void main(String[] args) throws IOException {
        ByteBuffer bb = ByteBuffer.wrap(Files.readAllBytes(Paths.get(args[0]))).order(ByteOrder.LITTLE_ENDIAN);
        int nf = (int) bb.getLong(0); long na = bb.getLong(8);
        long ramCap = bb.getLong(16), ssdcCap = bb.getLong(24), ssdCap = bb.getLong(32), epoch = bb.getLong(40);
        size = new long[nf]; for (int i = 0; i < nf; i++) size[i] = bb.getLong(48 + 8 * i);
        int base = 48 + 8 * nf;
        S3 ram = new S3(ramCap), ssdc = new S3(ssdcCap);
        long[] lastOff = new long[nf]; Arrays.fill(lastOff, -2); long[] runl = new long[nf]; score = new long[nf]; pinned = new boolean[nf];
        HashSet<Long> dirty = new HashSet<>();
        long sRam = 0, sSsdc = 0, sSsd = 0, sHdd = 0, lat = 0, hw = 0, hwb = 0, moves = 0, mb = 0, ssdUsed = 0;
        LongList ev = new LongList(), scratch = new LongList();
        for (long j = 0; j < na; j++) {
            int p = base + (int) (9 * j);
            int fid = bb.getInt(p); long off = Integer.toUnsignedLong(bb.getInt(p + 4)); boolean w = bb.get(p + 8) != 0;
            long k = ((long) fid << 24) | off;
            long bsz = size[fid] < 4096 ? size[fid] : 4096;
            if (lastOff[fid] == off - 1) runl[fid]++; else runl[fid] = 0;
            lastOff[fid] = off;
            int mode;   // 0 none, 1 dirty, 2 clean
            if (w) { lat += 5; if (ssdc.contains(k)) ssdc.remove(k); mode = 1; }
            else if (ram.hit(k)) { lat += 5; sRam++; mode = 0; }
            else if (ssdc.hit(k)) { lat += 800; sSsdc++; mode = 2; }
            else {
                if (pinned[fid]) { lat += 1000; sSsd++; } else { lat += 60000; sHdd++; }
                score[fid]++;
                if (!pinned[fid] && runl[fid] * 4096 < 4194304) ssdc.insert(k, bsz, scratch);
                mode = 2;
            }
            if (mode != 0) {
                boolean d = mode == 1;
                if (d) dirty.add(k);
                ram.insert(k, bsz, ev);
                if (d && !ram.contains(k)) { dirty.remove(k); hw++; hwb += bsz; }
                for (int i = 0; i < ev.n; i++) if (dirty.remove(ev.k[i])) { hw++; hwb += ev.s[i]; }
            }
            if ((j + 1) % epoch == 0) {
                ArrayList<Integer> cands = new ArrayList<>(), res = new ArrayList<>();
                for (int f = 0; f < nf; f++) { if (pinned[f]) res.add(f); else if (score[f] > 0) cands.add(f); }
                cands.sort((a, b) -> { int c = cmpDense(a, b); return c != 0 ? -c : Integer.compare(a, b); });
                res.sort((a, b) -> { int c = cmpDense(a, b); return c != 0 ? c : Integer.compare(a, b); });
                int i = 0;
                for (int f : cands) {
                    if (ssdUsed + size[f] <= ssdCap) { pinned[f] = true; ssdUsed += size[f]; moves++; mb += size[f]; continue; }
                    while (ssdUsed + size[f] > ssdCap && i < res.size()) {
                        int r = res.get(i);
                        BigInteger lhs = BigInteger.valueOf(2 * score[r]).multiply(BigInteger.valueOf(dd(size[f])));
                        BigInteger rhs = BigInteger.valueOf(score[f]).multiply(BigInteger.valueOf(dd(size[r])));
                        if (lhs.compareTo(rhs) >= 0) break;
                        pinned[r] = false; ssdUsed -= size[r]; moves++; i++;
                    }
                    if (ssdUsed + size[f] <= ssdCap) { pinned[f] = true; ssdUsed += size[f]; moves++; mb += size[f]; }
                }
            }
        }
        System.out.println(na + " " + sRam + " " + sSsdc + " " + sSsd + " " + sHdd + " " + lat + " " + hw + " " + hwb + " " + moves + " " + mb);
    }
}
