/* C port of SPEC.md. Build: gcc -O2 -o core core.c */
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>

typedef uint64_t u64;

/* ---------- open-addressing hash map: u64 key -> {gen, size, freq, in_main} ---------- */
typedef struct { u64 gen, size; uint32_t freq, in_main; } Val;
typedef struct { u64 *keys; Val *vals; uint8_t *st; size_t cap, n, used; } Map;   /* st: 0 empty, 1 full, 2 tomb */

static u64 hsh(u64 x) { x ^= x >> 33; x *= 0xff51afd7ed558ccdULL; x ^= x >> 33; x *= 0xc4ceb9fe1a85ec53ULL; x ^= x >> 33; return x; }
static void map_init(Map *m, size_t cap) { m->cap = cap; m->n = m->used = 0; m->keys = calloc(cap, 8); m->vals = calloc(cap, sizeof(Val)); m->st = calloc(cap, 1); }
static void map_put(Map *m, u64 k, Val v);
static void map_grow(Map *m) {
    Map o = *m; size_t nc = o.n * 4 > o.cap ? o.cap * 2 : o.cap;
    map_init(m, nc < 16 ? 16 : nc);
    for (size_t i = 0; i < o.cap; i++) if (o.st[i] == 1) map_put(m, o.keys[i], o.vals[i]);
    free(o.keys); free(o.vals); free(o.st);
}
static Val *map_get(Map *m, u64 k) {
    size_t i = hsh(k) & (m->cap - 1);
    while (m->st[i]) { if (m->st[i] == 1 && m->keys[i] == k) return &m->vals[i]; i = (i + 1) & (m->cap - 1); }
    return NULL;
}
static void map_put(Map *m, u64 k, Val v) {
    if ((m->used + 1) * 2 > m->cap) map_grow(m);
    size_t i = hsh(k) & (m->cap - 1), tomb = (size_t)-1;
    while (m->st[i]) {
        if (m->st[i] == 1 && m->keys[i] == k) { m->vals[i] = v; return; }
        if (m->st[i] == 2 && tomb == (size_t)-1) tomb = i;
        i = (i + 1) & (m->cap - 1);
    }
    if (tomb != (size_t)-1) i = tomb; else m->used++;
    m->st[i] = 1; m->keys[i] = k; m->vals[i] = v; m->n++;
}
static int map_del(Map *m, u64 k) {
    size_t i = hsh(k) & (m->cap - 1);
    while (m->st[i]) { if (m->st[i] == 1 && m->keys[i] == k) { m->st[i] = 2; m->n--; return 1; } i = (i + 1) & (m->cap - 1); }
    return 0;
}

/* ---------- ring-buffer queue of (key, gen) ---------- */
typedef struct { u64 *k, *g; size_t cap, head, len; } Q;
static void q_init(Q *q) { q->cap = 1024; q->head = q->len = 0; q->k = malloc(8 * q->cap); q->g = malloc(8 * q->cap); }
static void q_push(Q *q, u64 k, u64 g) {
    if (q->len == q->cap) {
        u64 *nk = malloc(16 * q->cap), *ng = malloc(16 * q->cap);
        for (size_t i = 0; i < q->len; i++) { nk[i] = q->k[(q->head + i) % q->cap]; ng[i] = q->g[(q->head + i) % q->cap]; }
        free(q->k); free(q->g); q->k = nk; q->g = ng; q->head = 0; q->cap *= 2;
    }
    size_t i = (q->head + q->len) % q->cap; q->k[i] = k; q->g[i] = g; q->len++;
}
static void q_pop(Q *q, u64 *k, u64 *g) { *k = q->k[q->head]; *g = q->g[q->head]; q->head = (q->head + 1) % q->cap; q->len--; }

/* ---------- S3-FIFO ---------- */
typedef struct { u64 cap, sused, mused, nmain, ngen; Map m, ghost; Q small, main, gq; } S3;
typedef struct { u64 *k, *s; size_t n, cap; } Ev;
static void ev_add(Ev *e, u64 k, u64 s) { if (e->n == e->cap) { e->cap = e->cap ? e->cap * 2 : 64; e->k = realloc(e->k, 8 * e->cap); e->s = realloc(e->s, 8 * e->cap); } e->k[e->n] = k; e->s[e->n] = s; e->n++; }

static void s3_init(S3 *c, u64 cap) { memset(c, 0, sizeof *c); c->cap = cap; map_init(&c->m, 1 << 16); map_init(&c->ghost, 1 << 16); q_init(&c->small); q_init(&c->main); q_init(&c->gq); }
static int s3_contains(S3 *c, u64 k) { return map_get(&c->m, k) != NULL; }
static int s3_hit(S3 *c, u64 k) { Val *v = map_get(&c->m, k); if (!v) return 0; if (v->freq < 3) v->freq++; return 1; }
static void s3_remove(S3 *c, u64 k) {
    Val *v = map_get(&c->m, k); if (!v) return;
    if (v->in_main) { c->mused -= v->size; c->nmain--; } else c->sused -= v->size;
    map_del(&c->m, k);
}
static void s3_evict_one(S3 *c, Ev *ev) {
    u64 k, g; Val *v;
    if (c->sused > 0 && (c->sused > c->cap / 10 || c->mused == 0)) {
        for (;;) { q_pop(&c->small, &k, &g); v = map_get(&c->m, k); if (v && v->gen == g && !v->in_main) break; }
        if (v->freq > 0) {
            v->freq = 0; v->in_main = 1; v->gen = ++c->ngen; q_push(&c->main, k, v->gen);
            c->sused -= v->size; c->mused += v->size; c->nmain++;
        } else {
            u64 s = v->size; map_del(&c->m, k); c->sused -= s; ev_add(ev, k, s);
            u64 gg = ++c->ngen; Val gv = {gg, 0, 0, 0}; map_put(&c->ghost, k, gv); q_push(&c->gq, k, gg);
            while (c->ghost.n > c->nmain + 1) {
                u64 kk, g2; q_pop(&c->gq, &kk, &g2);
                Val *x = map_get(&c->ghost, kk); if (x && x->gen == g2) map_del(&c->ghost, kk);
            }
        }
    } else {
        for (;;) { q_pop(&c->main, &k, &g); v = map_get(&c->m, k); if (v && v->gen == g) break; }
        if (v->freq > 0) { v->freq--; v->gen = ++c->ngen; q_push(&c->main, k, v->gen); }
        else { u64 s = v->size; map_del(&c->m, k); c->mused -= s; c->nmain--; ev_add(ev, k, s); }
    }
}
static void s3_insert(S3 *c, u64 k, u64 size, Ev *ev) {
    ev->n = 0;
    if (map_get(&c->m, k)) { s3_hit(c, k); return; }
    while (c->sused + c->mused + size > c->cap && (c->sused > 0 || c->mused > 0)) s3_evict_one(c, ev);
    if (size > c->cap) return;
    u64 g = ++c->ngen;
    if (map_get(&c->ghost, k)) {
        map_del(&c->ghost, k);
        Val v = {g, size, 0, 1}; map_put(&c->m, k, v); q_push(&c->main, k, g); c->mused += size; c->nmain++;
    } else {
        Val v = {g, size, 0, 0}; map_put(&c->m, k, v); q_push(&c->small, k, g); c->sused += size;
    }
}

/* ---------- simulation ---------- */
static u64 nf, *size_, *score, ssd_cap, ssd_used;
static int64_t *last_off; static u64 *runl; static uint8_t *pinned;
static u64 st_ram, st_ssdc, st_ssd, st_hdd, lat, hw, hwb, moves, mb;
static S3 ram, ssdc; static Map dirty; static Ev ev;

static u64 dd(u64 f) { return size_[f] < 4096 ? 4096 : size_[f]; }
static int cmp_dense(const void *a, const void *b) {
    u64 x = *(const u64 *)a, y = *(const u64 *)b;
    unsigned __int128 p = (unsigned __int128)score[x] * dd(y), q = (unsigned __int128)score[y] * dd(x);
    if (p != q) return p > q ? -1 : 1;
    return x < y ? -1 : (x > y);
}
static int cmp_sparse(const void *a, const void *b) {
    u64 x = *(const u64 *)a, y = *(const u64 *)b;
    unsigned __int128 p = (unsigned __int128)score[x] * dd(y), q = (unsigned __int128)score[y] * dd(x);
    if (p != q) return p < q ? -1 : 1;
    return x < y ? -1 : (x > y);
}
static void ram_insert(u64 k, u64 bsz, int d) {
    Val one = {1, 0, 0, 0};
    if (d) map_put(&dirty, k, one);
    s3_insert(&ram, k, bsz, &ev);
    if (d && !s3_contains(&ram, k)) { map_del(&dirty, k); hw++; hwb += bsz; }
    for (size_t i = 0; i < ev.n; i++) if (map_del(&dirty, ev.k[i])) { hw++; hwb += ev.s[i]; }
}
static void repin(void) {
    u64 *cands = malloc(8 * nf), *res = malloc(8 * nf); size_t nc = 0, nr = 0;
    for (u64 f = 0; f < nf; f++) { if (pinned[f]) res[nr++] = f; else if (score[f] > 0) cands[nc++] = f; }
    qsort(cands, nc, 8, cmp_dense); qsort(res, nr, 8, cmp_sparse);
    size_t i = 0;
    for (size_t j = 0; j < nc; j++) {
        u64 f = cands[j];
        if (ssd_used + size_[f] <= ssd_cap) { pinned[f] = 1; ssd_used += size_[f]; moves++; mb += size_[f]; continue; }
        while (ssd_used + size_[f] > ssd_cap && i < nr) {
            u64 r = res[i];
            if ((unsigned __int128)2 * score[r] * dd(f) >= (unsigned __int128)score[f] * dd(r)) break;
            pinned[r] = 0; ssd_used -= size_[r]; moves++; i++;
        }
        if (ssd_used + size_[f] <= ssd_cap) { pinned[f] = 1; ssd_used += size_[f]; moves++; mb += size_[f]; }
    }
    free(cands); free(res);
}

int main(int argc, char **argv) {
    FILE *fh = fopen(argv[1], "rb"); if (!fh) { perror("open"); return 1; }
    u64 h[6]; if (fread(h, 8, 6, fh) != 6) return 1;
    nf = h[0]; u64 na = h[1], epoch = h[5]; ssd_cap = h[4];
    size_ = malloc(8 * nf); if (fread(size_, 8, nf, fh) != nf) return 1;
    uint8_t *data = malloc(9 * na); if (fread(data, 9, na, fh) != na) return 1;
    fclose(fh);
    score = calloc(nf, 8); runl = calloc(nf, 8); pinned = calloc(nf, 1); last_off = malloc(8 * nf);
    for (u64 f = 0; f < nf; f++) last_off[f] = -2;
    s3_init(&ram, h[2]); s3_init(&ssdc, h[3]); map_init(&dirty, 1 << 16);
    Ev scratch = {0};
    for (u64 j = 0; j < na; j++) {
        uint32_t fid, off; memcpy(&fid, data + 9 * j, 4); memcpy(&off, data + 9 * j + 4, 4); int w = data[9 * j + 8];
        u64 k = ((u64)fid << 24) | off;
        u64 bsz = size_[fid] < 4096 ? size_[fid] : 4096;
        if (last_off[fid] == (int64_t)off - 1) runl[fid]++; else runl[fid] = 0;
        last_off[fid] = off;
        if (w) { lat += 5; if (s3_contains(&ssdc, k)) s3_remove(&ssdc, k); ram_insert(k, bsz, 1); }
        else if (s3_hit(&ram, k)) { lat += 5; st_ram++; }
        else if (s3_hit(&ssdc, k)) { lat += 800; st_ssdc++; ram_insert(k, bsz, 0); }
        else {
            if (pinned[fid]) { lat += 1000; st_ssd++; } else { lat += 60000; st_hdd++; }
            score[fid]++;
            if (!pinned[fid] && runl[fid] * 4096 < 4194304) s3_insert(&ssdc, k, bsz, &scratch);
            ram_insert(k, bsz, 0);
        }
        if ((j + 1) % epoch == 0) repin();
    }
    printf("%llu %llu %llu %llu %llu %llu %llu %llu %llu %llu\n", (unsigned long long)na,
           (unsigned long long)st_ram, (unsigned long long)st_ssdc, (unsigned long long)st_ssd, (unsigned long long)st_hdd,
           (unsigned long long)lat, (unsigned long long)hw, (unsigned long long)hwb, (unsigned long long)moves, (unsigned long long)mb);
    return 0;
}
