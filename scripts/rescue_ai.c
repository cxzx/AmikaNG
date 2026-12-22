/* AmikaNG Rescue AI runtime: Python-free static C inference for the
 * self-developed Amika tiny Transformer (AMKLM01 / AMKTOK1).
 * Runs inside the Linux 7.4.0-rc7 rescue initramfs with busybox + glibc.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <math.h>
#include "rescue_vision.h"

#define MAX_IMAGES 3

#define MAX_TOKENS 4096
#define MAX_PIECE 4096

typedef struct {
    int vocab, d, layers, heads, ff, max_seq, dh;
    float rope_base, eps;
    const float *wte;
    const float *ln1[8], *wq[8], *wk[8], *wv[8], *wo[8], *ln2[8], *w1[8], *w2[8];
    const float *lnf;
    float *x, *xm, *h, *q, *k, *v, *ai, *h2, *a, *u, *xf, *logits, *tmp;
    float *K, *V; /* layers * heads * max_seq * dh */
} Model;

typedef struct {
    int n_merges;
    uint16_t *ma, *mb;
} Tokenizer;

static void die(const char *msg) {
    fprintf(stderr, "amika-ai: %s\n", msg);
    exit(2);
}

static unsigned char *read_file(const char *path, size_t *out_len) {
    FILE *f = fopen(path, "rb");
    if (!f) { fprintf(stderr, "amika-ai: cannot open %s\n", path); return NULL; }
    fseek(f, 0, SEEK_END);
    long n = ftell(f);
    fseek(f, 0, SEEK_SET);
    if (n < 0) { fclose(f); return NULL; }
    unsigned char *buf = (unsigned char *)malloc((size_t)n + 1);
    if (!buf) { fclose(f); die("out of memory"); }
    if (n > 0 && fread(buf, 1, (size_t)n, f) != (size_t)n) { fclose(f); free(buf); return NULL; }
    buf[n] = 0;
    fclose(f);
    *out_len = (size_t)n;
    return buf;
}

static void load_model(Model *m, const char *path) {
    size_t n = 0;
    unsigned char *buf = read_file(path, &n);
    if (!buf) die("model file missing");
    if (n < 16 || memcmp(buf, "AMKLM01\0", 8) != 0) die("bad model magic");
    int32_t hdr[6]; float fh[2];
    memcpy(hdr, buf + 8, sizeof(hdr));
    memcpy(fh, buf + 8 + sizeof(hdr), sizeof(fh));
    m->vocab = hdr[0]; m->d = hdr[1]; m->layers = hdr[2]; m->heads = hdr[3];
    m->ff = hdr[4]; m->max_seq = hdr[5]; m->rope_base = fh[0]; m->eps = fh[1];
    if (m->vocab <= 0 || m->d <= 0 || m->layers <= 0 || m->layers > 8 ||
        m->heads <= 0 || m->d % m->heads || m->ff <= 0 || m->max_seq <= 0)
        die("bad model header");
    m->dh = m->d / m->heads;
    const float *p = (const float *)(buf + 8 + sizeof(hdr) + sizeof(fh));
    m->wte = p; p += (size_t)m->vocab * m->d;
    for (int l = 0; l < m->layers; l++) {
        m->ln1[l] = p; p += m->d;
        m->wq[l] = p; p += (size_t)m->d * m->d;
        m->wk[l] = p; p += (size_t)m->d * m->d;
        m->wv[l] = p; p += (size_t)m->d * m->d;
        m->wo[l] = p; p += (size_t)m->d * m->d;
        m->ln2[l] = p; p += m->d;
        m->w1[l] = p; p += (size_t)m->d * m->ff;
        m->w2[l] = p; p += (size_t)m->ff * m->d;
    }
    m->lnf = p; p += m->d;
    size_t need = (size_t)((const unsigned char *)p - buf);
    if (n < need) die("truncated model file");
    m->x = (float *)calloc((size_t)m->d, sizeof(float));
    m->xm = (float *)calloc((size_t)m->d, sizeof(float));
    m->h = (float *)calloc((size_t)m->d, sizeof(float));
    m->q = (float *)calloc((size_t)m->d, sizeof(float));
    m->k = (float *)calloc((size_t)m->d, sizeof(float));
    m->v = (float *)calloc((size_t)m->d, sizeof(float));
    m->ai = (float *)calloc((size_t)m->d, sizeof(float));
    m->h2 = (float *)calloc((size_t)m->d, sizeof(float));
    m->a = (float *)calloc((size_t)m->ff, sizeof(float));
    m->u = (float *)calloc((size_t)m->ff, sizeof(float));
    m->xf = (float *)calloc((size_t)m->d, sizeof(float));
    m->tmp = (float *)calloc((size_t)m->ff > (size_t)m->d ? (size_t)m->ff : (size_t)m->d, sizeof(float));
    m->logits = (float *)calloc((size_t)m->vocab, sizeof(float));
    size_t cache = (size_t)m->layers * m->heads * m->max_seq * m->dh;
    m->K = (float *)calloc(cache, sizeof(float));
    m->V = (float *)calloc(cache, sizeof(float));
    if (!m->x || !m->K || !m->V || !m->logits) die("out of memory");
    /* keep buf: model weight pointers point into it */
    (void)buf;
}

static void load_tokenizer(Tokenizer *t, const char *path) {
    size_t n = 0;
    unsigned char *buf = read_file(path, &n);
    if (!buf) die("tokenizer file missing");
    if (n < 12 || memcmp(buf, "AMKTOK1\0", 8) != 0) die("bad tokenizer magic");
    uint32_t nm;
    memcpy(&nm, buf + 8, 4);
    if (nm > 4000 || n < 12 + (size_t)nm * 4) die("bad tokenizer size");
    t->n_merges = (int)nm;
    t->ma = (uint16_t *)malloc((size_t)nm * sizeof(uint16_t));
    t->mb = (uint16_t *)malloc((size_t)nm * sizeof(uint16_t));
    for (uint32_t i = 0; i < nm; i++) {
        memcpy(&t->ma[i], buf + 12 + i * 4, 2);
        memcpy(&t->mb[i], buf + 12 + i * 4 + 2, 2);
    }
    free(buf);
}

static int find_rank(const Tokenizer *t, int a, int b) {
    for (int i = 0; i < t->n_merges; i++)
        if (t->ma[i] == a && t->mb[i] == b) return i;
    return -1;
}

/* BPE-encode one UTF-8 chunk (bytes -> ids 4..259, merged by rank) */
static int encode_piece(const Tokenizer *t, const unsigned char *bytes, int len, int *out) {
    if (len > MAX_PIECE) len = MAX_PIECE;
    int seq[MAX_PIECE];
    int n = len;
    for (int i = 0; i < n; i++) seq[i] = 4 + bytes[i];
    while (n >= 2) {
        int best_rank = 0x7fffffff, ba = -1, bb = -1;
        for (int i = 0; i + 1 < n; i++) {
            int r = find_rank(t, seq[i], seq[i + 1]);
            if (r >= 0 && r < best_rank) { best_rank = r; ba = seq[i]; bb = seq[i + 1]; }
        }
        if (ba < 0) break;
        int tmp[MAX_PIECE], j = 0;
        for (int i = 0; i < n; ) {
            if (i + 1 < n && seq[i] == ba && seq[i + 1] == bb) {
                tmp[j++] = 260 + best_rank; i += 2;
            } else tmp[j++] = seq[i++];
        }
        n = j;
        memcpy(seq, tmp, (size_t)n * sizeof(int));
    }
    for (int i = 0; i < n; i++) out[i] = seq[i];
    return n;
}

/* Approximate Python regex [A-Za-z]+|\d+|\s+|. over UTF-8 bytes */
static int encode_text(const Tokenizer *t, const char *s, int *out, int cap) {
    const unsigned char *p = (const unsigned char *)s;
    int n = 0;
    while (*p && n < cap) {
        const unsigned char *start = p;
        unsigned char c = *p;
        if ((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z')) {
            while ((*p >= 'A' && *p <= 'Z') || (*p >= 'a' && *p <= 'z')) p++;
        } else if (c >= '0' && c <= '9') {
            while (*p >= '0' && *p <= '9') p++;
        } else if (c == ' ' || c == '\t' || c == '\n' || c == '\r' || c == '\v' || c == '\f') {
            while (*p == ' ' || *p == '\t' || *p == '\n' || *p == '\r' || *p == '\v' || *p == '\f') p++;
        } else {
            int clen = 1;
            if ((c & 0xE0) == 0xC0) clen = 2;
            else if ((c & 0xF0) == 0xE0) clen = 3;
            else if ((c & 0xF8) == 0xF0) clen = 4;
            for (int k = 0; k < clen && *p; k++) p++;
        }
        int piece_len = (int)(p - start);
        int tmp[MAX_PIECE];
        int got = encode_piece(t, start, piece_len, tmp);
        for (int i = 0; i < got && n < cap; i++) out[n++] = tmp[i];
    }
    return n;
}

static void emit_token(const Tokenizer *t, int id, FILE *out) {
    if (id < 4) return; /* special tokens are skipped on decode */
    if (id < 260) { unsigned char b = (unsigned char)(id - 4); fwrite(&b, 1, 1, out); return; }
    int idx = id - 260;
    if (idx < 0 || idx >= t->n_merges) return;
    emit_token(t, t->ma[idx], out);
    emit_token(t, t->mb[idx], out);
}

static void rmsnorm(const float *x, const float *g, float *out, int d, float eps) {
    double ms = 0.0;
    for (int i = 0; i < d; i++) ms += (double)x[i] * x[i];
    float inv = (float)(1.0 / sqrt(ms / d + eps));
    for (int i = 0; i < d; i++) out[i] = x[i] * inv * g[i];
}

static void matvec(const float *in, const float *W, float *out, int rows, int cols) {
    for (int j = 0; j < cols; j++) {
        double s = 0.0;
        for (int i = 0; i < rows; i++) s += (double)in[i] * W[(size_t)i * cols + j];
        out[j] = (float)s;
    }
}

static void gelu_inplace(float *a, int n) {
    const double c = 0.7978845608028654;
    for (int i = 0; i < n; i++) {
        double x = a[i];
        a[i] = (float)(0.5 * x * (1.0 + tanh(c * (x + 0.044715 * x * x * x))));
    }
}

static void apply_rope(float *vec, int heads, int dh, int pos, float base) {
    int half = dh / 2;
    for (int h = 0; h < heads; h++) {
        float *v = vec + (size_t)h * dh;
        for (int j = 0; j < half; j++) {
            double inv = 1.0 / pow((double)base, (double)(2 * j) / (double)dh);
            double ang = (double)pos * inv;
            float c = (float)cos(ang), s = (float)sin(ang);
            float x1 = v[j], x2 = v[j + half];
            v[j] = x1 * c - x2 * s;
            v[j + half] = x1 * s + x2 * c;
        }
    }
}

/* Forward one token at position pos using KV cache; returns argmax next token */
static int forward_token(Model *m, int tok, int pos) {
    int d = m->d, H = m->heads, dh = m->dh, ff = m->ff;
    if (tok < 0 || tok >= m->vocab || pos < 0 || pos >= m->max_seq) return 0;
    memcpy(m->x, m->wte + (size_t)tok * d, (size_t)d * sizeof(float));
    float scale = 1.0f / sqrtf((float)dh);
    for (int l = 0; l < m->layers; l++) {
        rmsnorm(m->x, m->ln1[l], m->h, d, m->eps);
        matvec(m->h, m->wq[l], m->q, d, d);
        matvec(m->h, m->wk[l], m->k, d, d);
        matvec(m->h, m->wv[l], m->v, d, d);
        apply_rope(m->q, H, dh, pos, m->rope_base);
        apply_rope(m->k, H, dh, pos, m->rope_base);
        size_t lh_stride = (size_t)m->max_seq * dh;
        for (int hh = 0; hh < H; hh++) {
            size_t cbase = ((size_t)l * H + hh) * lh_stride + (size_t)pos * dh;
            memcpy(m->K + cbase, m->k + (size_t)hh * dh, (size_t)dh * sizeof(float));
            memcpy(m->V + cbase, m->v + (size_t)hh * dh, (size_t)dh * sizeof(float));
            float scores[256];
            int T = pos + 1;
            if (T > 256) T = 256;
            float mx = -1e30f;
            for (int t = 0; t < T; t++) {
                const float *kk = m->K + ((size_t)l * H + hh) * lh_stride + (size_t)t * dh;
                double s = 0.0;
                for (int j = 0; j < dh; j++) s += (double)m->q[(size_t)hh * dh + j] * kk[j];
                scores[t] = (float)s * scale;
                if (scores[t] > mx) mx = scores[t];
            }
            double sum = 0.0;
            for (int t = 0; t < T; t++) { scores[t] = expf(scores[t] - mx); sum += scores[t]; }
            for (int j = 0; j < dh; j++) {
                double acc = 0.0;
                for (int t = 0; t < T; t++) {
                    const float *vv = m->V + ((size_t)l * H + hh) * lh_stride + (size_t)t * dh;
                    acc += (double)(scores[t] / sum) * vv[j];
                }
                m->ai[(size_t)hh * dh + j] = (float)acc;
            }
        }
        matvec(m->ai, m->wo[l], m->tmp, d, d);
        for (int i = 0; i < d; i++) m->xm[i] = m->x[i] + m->tmp[i];
        rmsnorm(m->xm, m->ln2[l], m->h2, d, m->eps);
        matvec(m->h2, m->w1[l], m->a, d, ff);
        gelu_inplace(m->a, ff);
        matvec(m->a, m->w2[l], m->tmp, ff, d);
        for (int i = 0; i < d; i++) m->x[i] = m->xm[i] + m->tmp[i];
    }
    rmsnorm(m->x, m->lnf, m->xf, d, m->eps);
    int best = 0;
    double best_val = -1e300;
    for (int v = 0; v < m->vocab; v++) {
        const float *row = m->wte + (size_t)v * d;
        double s = 0.0;
        for (int i = 0; i < d; i++) s += (double)m->xf[i] * row[i];
        m->logits[v] = (float)s;
        if (s > best_val) { best_val = s; best = v; }
    }
    return best;
}

static char *generate(Model *m, const Tokenizer *t, const char *user, int max_new,
                      size_t *out_len) {
    int prompt[MAX_TOKENS];
    int pn = 0;
    prompt[pn++] = 1; /* <|user|> */
    int cap = m->max_seq - 1;
    if (cap < 8) cap = 8;
    if (cap > MAX_TOKENS - 8) cap = MAX_TOKENS - 8;
    pn += encode_text(t, user, prompt + pn, cap - pn - 2);
    prompt[pn++] = 0; /* <|end|> */
    prompt[pn++] = 2; /* <|assistant|> */
    /* keep last max_seq-1 prompt tokens (same as Python) */
    int start = 0;
    if (pn > m->max_seq - 1) { start = pn - (m->max_seq - 1); }
    int plen = pn - start;
    memset(m->K, 0, (size_t)m->layers * m->heads * m->max_seq * m->dh * sizeof(float));
    memset(m->V, 0, (size_t)m->layers * m->heads * m->max_seq * m->dh * sizeof(float));
    int cur = 0;
    for (int i = 0; i < plen; i++) cur = forward_token(m, prompt[start + i], i);
    int pos = plen;
    /* collect generated bytes into memory stream */
    size_t capout = (size_t)max_new * 16 + 256;
    char *buf = (char *)calloc(capout, 1);
    size_t used = 0;
    FILE *mem = fmemopen(buf, capout - 1, "w");
    if (!mem) die("fmemopen failed");
    for (int step = 0; step < max_new; step++) {
        int tok = cur;
        if (tok == 0) break; /* <|end|> */
        emit_token(t, tok, mem);
        if (pos >= m->max_seq - 1) break;
        cur = forward_token(m, tok, pos);
        pos++;
    }
    fflush(mem);
    used = ftell(mem);
    fclose(mem);
    buf[used] = 0;
    *out_len = used;
    return buf;
}

static char *fuse_prompt_text(const char *user, char conds[][512], int nconds,
                              size_t *out_len) {
    size_t cap = (size_t)nconds * 512 + strlen(user ? user : "") + 64;
    char *out = (char *)calloc(cap, 1);
    if (!out) die("out of memory");
    size_t used = 0;
    for (int i = 0; i < nconds; i++) {
        size_t l = strlen(conds[i]);
        if (used + l + 2 < cap) { memcpy(out + used, conds[i], l); used += l; out[used++] = ' '; }
    }
    const char *txt = (user && *user) ? user : "请识别这张图片";
    int n = snprintf(out + used, cap - used, "用户:%s", txt);
    if (n > 0) used += (size_t)n;
    out[cap - 1] = 0;
    if (out_len) *out_len = used;
    return out;
}

static void load_images(const char **paths, int n, char conds[][512], int *nconds) {
    for (int i = 0; i < n && i < MAX_IMAGES; i++) {
        int w = 0, h = 0; char kind[32] = "";
        int ok = amika_analyze_image(paths[i], conds[*nconds], 512, &w, &h, kind, sizeof(kind));
        printf("[Amika 多模态] %s -> %s\n", paths[i], conds[*nconds]);
        (*nconds)++;
        if (!ok) fprintf(stderr, "amika-ai: 图片分析失败: %s\n", paths[i]);
    }
}

static void usage(void) {
    printf("Amika Models (self-developed tiny Transformer + multimodal image condition)\n"
           "Usage: amika-ai [--model PATH] [--tokenizer PATH] [--image PATH ...]\n"
           "               [--max-new N] [--prompt TEXT]\n"
           "  without --prompt: interactive rescue Q&A (/image PATH, /clear-image, /quit)\n"
           "Default model: /opt/amika/amika_lm.bin  tokenizer: /opt/amika/amika_tok.bin\n");
}

int main(int argc, char **argv) {
    const char *model_path = "/opt/amika/amika_lm.bin";
    const char *tok_path = "/opt/amika/amika_tok.bin";
    const char *prompt = NULL;
    const char *image_paths[MAX_IMAGES]; int n_image_paths = 0;
    int max_new = 96;
    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "--model") && i + 1 < argc) model_path = argv[++i];
        else if (!strcmp(argv[i], "--tokenizer") && i + 1 < argc) tok_path = argv[++i];
        else if (!strcmp(argv[i], "--prompt") && i + 1 < argc) prompt = argv[++i];
        else if (!strcmp(argv[i], "--image") && i + 1 < argc) {
            if (n_image_paths < MAX_IMAGES) image_paths[n_image_paths++] = argv[++i];
            else i++;
        }
        else if (!strcmp(argv[i], "--max-new") && i + 1 < argc) max_new = atoi(argv[++i]);
        else if (!strcmp(argv[i], "--help") || !strcmp(argv[i], "-h")) { usage(); return 0; }
        else { usage(); return 2; }
    }
    if (max_new < 1) max_new = 1;
    if (max_new > 200) max_new = 200;
    Model m; memset(&m, 0, sizeof(m));
    Tokenizer tk; memset(&tk, 0, sizeof(tk));
    load_model(&m, model_path);
    load_tokenizer(&tk, tok_path);
    char conds[MAX_IMAGES][512]; memset(conds, 0, sizeof(conds)); int nconds = 0;
    if (n_image_paths > 0) load_images(image_paths, n_image_paths, conds, &nconds);
    if (prompt) {
        size_t fl = 0, n = 0;
        char *fused = (nconds > 0) ? fuse_prompt_text(prompt, conds, nconds, &fl) : NULL;
        char *ans = generate(&m, &tk, fused ? fused : prompt, max_new, &n);
        fwrite(ans, 1, n, stdout);
        fputc('\n', stdout);
        free(ans); free(fused);
        return 0;
    }
    long nparams = (long)m.vocab * m.d + m.d + (long)m.layers * (2L * m.d + 4L * m.d * m.d + 2L * m.d * m.ff);
    printf("Amika 模型已加载（东方青龙 · 小龙女离线救援 AI，%ld 参数，%d 层 Transformer）\n", nparams, m.layers);
    printf("模型：Amika 自研多模态模型（amika_lm.bin + amika_tok.bin）· 离线 CPU 推理\n");
    printf("支持文本问答与图片条件：输入 /image <图片路径> 加载图片（PNG/BMP/PPM），/clear-image 清除图片，/quit 退出。\n");
    char line[2048];
    while (1) {
        printf("你> "); fflush(stdout);
        if (!fgets(line, sizeof(line), stdin)) break;
        size_t l = strlen(line);
        while (l && (line[l - 1] == '\n' || line[l - 1] == '\r')) line[--l] = 0;
        if (!strcmp(line, "/quit") || !strcmp(line, "quit") || !strcmp(line, "exit")) break;
        if (!strncmp(line, "/image ", 7)) {
            const char *ip = line + 7;
            while (*ip == ' ') ip++;
            if (*ip) { nconds = 0; const char *one = ip; load_images(&one, 1, conds, &nconds); }
            else printf("用法：/image <图片路径>\n");
            continue;
        }
        if (!strcmp(line, "/clear-image")) { nconds = 0; printf("已清除图片条件。\n"); continue; }
        if (l == 0) continue;
        size_t fl = 0, n = 0;
        char *fused = (nconds > 0) ? fuse_prompt_text(line, conds, nconds, &fl) : NULL;
        char *ans = generate(&m, &tk, fused ? fused : line, max_new, &n);
        printf("Amika> %s\n", ans);
        free(ans); free(fused);
    }
    return 0;
}