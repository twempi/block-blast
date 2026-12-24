// C port of blockblast.py's best(): same search, same scores, same tie-breaks (blockblast.py checks it against
// the Python version). Top-level moves run on threads; results are merged in the Python order.
#include <pthread.h>
#include <stdint.h>
#include <string.h>

typedef uint64_t u64;
typedef long long ll;
#define MAXP 8
#define MAXPL 64

typedef struct { int k; ll sc; int breaks; signed char plan[MAXP][3]; } Res;  // plan step: piece index, r0, c0

static int n_pieces, window, keep, n_danger, danger[8][3];
static u64 shape[MAXP];
static int ph[MAXP], pw[MAXP], dup[MAXP][MAXP];
static u64 LINES[16], COLS[10];

static int fits(u64 b, int h, int w) {
    u64 e = ~b, x = e, y;
    for (int i = 1; i < w; i++) x &= e >> i;
    x &= COLS[w];
    y = x;
    for (int j = 1; j < h; j++) y &= x >> 8 * j;
    return y != 0;
}

static ll value(u64 b) {
    ll v = -__builtin_popcountll(b) - __builtin_popcountll((b ^ b >> 1) & 0x7F7F7F7F7F7F7F7FULL)
           - __builtin_popcountll((b ^ b >> 8) & 0xFFFFFFFFFFFFFFULL);
    for (int i = 0; i < n_danger; i++)
        if (!fits(b, danger[i][0], danger[i][1])) v -= danger[i][2];
    return v;
}

static u64 drop(u64 board, u64 m, int *n) {
    u64 b = board | m, clear = 0;
    *n = 0;
    for (int i = 0; i < 16; i++)
        if ((LINES[i] & m) && (b & LINES[i]) == LINES[i]) { clear |= LINES[i]; (*n)++; }
    return b & ~clear;
}

static void step(int streak, int since, int n, int *s2, int *t2) {
    if (n) { *s2 = streak + 1; *t2 = 0; }
    else { *s2 = since < window - 1 ? streak : 0; *t2 = since + 1 < window ? since + 1 : window; }
}

static ll alive(int streak, int since) { return (ll)keep * streak * (window - since); }
static ll bonus(int n, int streak) { return 10LL * n * (n + streak) + (keep * window - 10 + 1) * (n > 1 ? n - 1 : 0); }

static int better(const Res *a, const Res *b) {
    if (a->k != b->k) return a->k > b->k;
    if (a->breaks != b->breaks) return a->breaks < b->breaks;
    return a->sc > b->sc;
}

static Res best(u64 b, unsigned left, int streak, int since);

// one move: piece i at (r0, c0), then the best of the rest
static Res move(u64 b, unsigned left, int streak, int since, int i, int r0, int c0) {
    int n, s2, t2;
    u64 nb = drop(b, shape[i] << (8 * r0 + c0), &n);
    step(streak, since, n, &s2, &t2);
    Res r = best(nb, left & ~(1u << i), s2, t2), out;
    out.k = r.k + 1;
    out.breaks = r.breaks + (streak && !s2);
    out.sc = r.sc + bonus(n, streak);
    out.plan[0][0] = i; out.plan[0][1] = r0; out.plan[0][2] = c0;
    memcpy(out.plan[1], r.plan[0], sizeof(r.plan[0]) * r.k);
    return out;
}

static int skip(unsigned left, int i) {  // identical shape earlier in `left`: order doesn't matter
    for (int j = 0; j < i; j++)
        if ((left >> j & 1) && dup[i][j]) return 1;
    return 0;
}

static Res best(u64 b, unsigned left, int streak, int since) {
    Res out = {0, value(b) + alive(streak, since)};
    if (__builtin_popcount(left) == 1) {  // last piece: score boards directly
        int i = __builtin_ctz(left), n, s2, t2;
        for (int r0 = 0; r0 <= 8 - ph[i]; r0++)
            for (int c0 = 0; c0 <= 8 - pw[i]; c0++) {
                u64 m = shape[i] << (8 * r0 + c0);
                if (b & m) continue;
                u64 nb = drop(b, m, &n);
                step(streak, since, n, &s2, &t2);
                ll sc = value(nb) + alive(s2, t2) + bonus(n, streak);
                Res cand = {1, sc, streak && !s2, {{i, r0, c0}}};
                if (better(&cand, &out)) out = cand;
            }
        return out;
    }
    for (int i = 0; i < n_pieces; i++) {
        if (!(left >> i & 1) || skip(left, i)) continue;
        for (int r0 = 0; r0 <= 8 - ph[i]; r0++)
            for (int c0 = 0; c0 <= 8 - pw[i]; c0++) {
                if (b & shape[i] << (8 * r0 + c0)) continue;
                Res c = move(b, left, streak, since, i, r0, c0);
                if (better(&c, &out)) out = c;
            }
    }
    return out;
}

// ---- threaded top level ----
typedef struct { int i, r0, c0; Res r; } Job;
static Job jobs[MAXP * MAXPL];
static int n_jobs, next_job;
static u64 root_b;
static int root_streak, root_since;
static unsigned root_left;
static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;

static void *worker(void *arg) {
    (void)arg;
    for (;;) {
        pthread_mutex_lock(&lock);
        int j = next_job++;
        pthread_mutex_unlock(&lock);
        if (j >= n_jobs) return 0;
        jobs[j].r = move(root_b, root_left, root_streak, root_since, jobs[j].i, jobs[j].r0, jobs[j].c0);
    }
}

// shapes: each piece's mask at the origin; hw: (h, w) per piece; dng: (h, w, penalty) triples.
// out: placed count; *score; plan as (piece, r0, c0) triples.
int solve(int np, const u64 *shapes, const int *hw, u64 board, int streak, int since, int win, int kp,
          int nd, const int *dng, int threads, ll *score, int *plan) {
    n_pieces = np; window = win; keep = kp; n_danger = nd;
    for (int i = 0; i < 8; i++) LINES[i] = 0xFFULL << 8 * i, LINES[8 + i] = 0x0101010101010101ULL << i;
    for (int w = 0; w < 10; w++) COLS[w] = 0x0101010101010101ULL * ((((u64)1 << (9 - w)) - 1) & 0xFF);
    for (int i = 0; i < nd; i++) memcpy(danger[i], dng + 3 * i, sizeof(danger[i]));
    for (int i = 0; i < np; i++) { shape[i] = shapes[i]; ph[i] = hw[2 * i]; pw[i] = hw[2 * i + 1]; }
    for (int i = 0; i < np; i++)
        for (int j = 0; j < np; j++) dup[i][j] = shape[i] == shape[j];
    unsigned left = (1u << np) - 1;
    Res out = {0, value(board) + alive(streak, since)};
    if (np <= 2) out = best(board, left, streak, since);  // cheaper than starting threads
    else {
        n_jobs = next_job = 0;
        root_b = board; root_left = left; root_streak = streak; root_since = since;
        for (int i = 0; i < np; i++) {
            if (skip(left, i)) continue;
            for (int r0 = 0; r0 <= 8 - ph[i]; r0++)
                for (int c0 = 0; c0 <= 8 - pw[i]; c0++)
                    if (!(board & shape[i] << (8 * r0 + c0))) jobs[n_jobs++] = (Job){i, r0, c0};
        }
        pthread_t t[64];
        if (threads > 64) threads = 64;
        if (threads > n_jobs) threads = n_jobs;
        int started = 0;
        while (started + 1 < threads && pthread_create(&t[started], 0, worker, 0) == 0) started++;
        worker(0);
        for (int k = 0; k < started; k++) pthread_join(t[k], 0);
        for (int j = 0; j < n_jobs; j++) {  // same order as the serial loop, so ties break the same way
            Res c = jobs[j].r;
            if (better(&c, &out)) out = c;
        }
    }
    *score = out.sc;
    for (int s = 0; s < 3 * out.k; s++) plan[s] = out.plan[s / 3][s % 3];
    return out.k;
}