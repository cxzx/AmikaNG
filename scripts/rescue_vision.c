/* AmikaNG Rescue Vision (C, Python-free): decode PNG/BMP/PPM and produce
 * Amika multimodal condition token compatible with selfmodel/multimodal.py. */
#include "rescue_vision.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <math.h>
#include <zlib.h>

typedef struct {
    int w, h;
    unsigned char *rgb;
} Image;

static uint32_t be32(const unsigned char *p) {
    return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) | ((uint32_t)p[2] << 8) | p[3];
}
static uint32_t le32(const unsigned char *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}
static int32_t le32s(const unsigned char *p) { return (int32_t)le32(p); }
static uint16_t le16(const unsigned char *p) { return (uint16_t)(p[0] | (p[1] << 8)); }

static unsigned char *read_all(const char *path, size_t *out_n) {
    FILE *f = fopen(path, "rb");
    if (!f) return NULL;
    fseek(f, 0, SEEK_END);
    long n = ftell(f);
    fseek(f, 0, SEEK_SET);
    if (n <= 0 || n > 64 * 1024 * 1024) { fclose(f); return NULL; }
    unsigned char *buf = (unsigned char *)malloc((size_t)n);
    if (!buf) { fclose(f); return NULL; }
    if (fread(buf, 1, (size_t)n, f) != (size_t)n) { fclose(f); free(buf); return NULL; }
    fclose(f);
    *out_n = (size_t)n;
    return buf;
}

static unsigned char paeth(unsigned char a, unsigned char b, unsigned char c) {
    int p = (int)a + (int)b - (int)c;
    int pa = abs(p - (int)a), pb = abs(p - (int)b), pc = abs(p - (int)c);
    if (pa <= pb && pa <= pc) return a;
    if (pb <= pc) return b;
    return c;
}

static int decode_png(const unsigned char *buf, size_t n, Image *img) {
    static const unsigned char sig[8] = {137, 80, 78, 71, 13, 10, 26, 10};
    if (n < 33 || memcmp(buf, sig, 8) != 0) return 0;
    uint32_t w = 0, h = 0;
    int bit_depth = 0, color_type = 0, interlace = 0;
    unsigned char *idat = NULL;
    size_t idat_len = 0;
    unsigned char palette[256][3];
    int has_pal = 0;
    memset(palette, 0, sizeof(palette));
    size_t pos = 8;
    while (pos + 12 <= n) {
        uint32_t len = be32(buf + pos);
        const unsigned char *type = buf + pos + 4;
        const unsigned char *data = buf + pos + 8;
        if (pos + 12 + (size_t)len > n) break;
        if (memcmp(type, "IHDR", 4) == 0 && len >= 13) {
            w = be32(data); h = be32(data + 4);
            bit_depth = data[8]; color_type = data[9]; interlace = data[12];
        } else if (memcmp(type, "PLTE", 4) == 0 && len >= 3) {
            int cnt = (int)(len / 3); if (cnt > 256) cnt = 256;
            for (int i = 0; i < cnt; i++) { palette[i][0] = data[i * 3]; palette[i][1] = data[i * 3 + 1]; palette[i][2] = data[i * 3 + 2]; }
            has_pal = 1;
        } else if (memcmp(type, "IDAT", 4) == 0) {
            unsigned char *tmp = (unsigned char *)realloc(idat, idat_len + len);
            if (!tmp) { free(idat); return 0; }
            idat = tmp; memcpy(idat + idat_len, data, len); idat_len += len;
        } else if (memcmp(type, "IEND", 4) == 0) {
            break;
        }
        pos += 12 + len;
    }
    if (!idat || w == 0 || h == 0 || w > 20000 || h > 20000 || bit_depth != 8 || interlace != 0) {
        free(idat); return 0;
    }
    int channels = 0;
    if (color_type == 0) channels = 1;
    else if (color_type == 2) channels = 3;
    else if (color_type == 3) channels = 1;
    else if (color_type == 4) channels = 2;
    else if (color_type == 6) channels = 4;
    else { free(idat); return 0; }
    size_t rowbytes = (size_t)w * (size_t)channels;
    size_t raw_len = (size_t)h * (rowbytes + 1);
    unsigned char *raw = (unsigned char *)malloc(raw_len);
    if (!raw) { free(idat); return 0; }
    z_stream zs; memset(&zs, 0, sizeof(zs));
    if (inflateInit(&zs) != Z_OK) { free(raw); free(idat); return 0; }
    zs.next_in = idat; zs.avail_in = (uInt)idat_len;
    zs.next_out = raw; zs.avail_out = (uInt)raw_len;
    int zret = inflate(&zs, Z_FINISH);
    inflateEnd(&zs); free(idat);
    if (zret != Z_STREAM_END || zs.total_out < raw_len) { free(raw); return 0; }
    /* undo filters */
    size_t bpp = (size_t)channels;
    for (int y = 0; y < (int)h; y++) {
        unsigned char *cur = raw + (size_t)y * (rowbytes + 1);
        unsigned char ftype = cur[0];
        unsigned char *row = cur + 1;
        unsigned char *prev = (y > 0) ? raw + (size_t)(y - 1) * (rowbytes + 1) + 1 : NULL;
        for (size_t i = 0; i < rowbytes; i++) {
            int left = (i >= bpp) ? row[i - bpp] : 0;
            int up = prev ? prev[i] : 0;
            int ul = (prev && i >= bpp) ? prev[i - bpp] : 0;
            if (ftype == 1) row[i] = (unsigned char)(row[i] + left);
            else if (ftype == 2) row[i] = (unsigned char)(row[i] + up);
            else if (ftype == 3) row[i] = (unsigned char)(row[i] + ((left + up) >> 1));
            else if (ftype == 4) row[i] = (unsigned char)(row[i] + paeth((unsigned char)left, (unsigned char)up, (unsigned char)ul));
        }
    }
    unsigned char *rgb = (unsigned char *)malloc((size_t)w * (size_t)h * 3);
    if (!rgb) { free(raw); return 0; }
    for (int y = 0; y < (int)h; y++) {
        unsigned char *row = raw + (size_t)y * (rowbytes + 1) + 1;
        for (int x = 0; x < (int)w; x++) {
            unsigned char r = 0, g = 0, b = 0;
            if (color_type == 0) { r = g = b = row[x]; }
            else if (color_type == 2) { r = row[x * 3]; g = row[x * 3 + 1]; b = row[x * 3 + 2]; }
            else if (color_type == 3) { int idx = row[x]; if (has_pal) { r = palette[idx][0]; g = palette[idx][1]; b = palette[idx][2]; } }
            else if (color_type == 4) { r = g = b = row[x * 2]; }
            else { r = row[x * 4]; g = row[x * 4 + 1]; b = row[x * 4 + 2]; }
            size_t o = ((size_t)y * (size_t)w + (size_t)x) * 3;
            rgb[o] = r; rgb[o + 1] = g; rgb[o + 2] = b;
        }
    }
    free(raw);
    img->w = (int)w; img->h = (int)h; img->rgb = rgb;
    return 1;
}

static int decode_bmp(const unsigned char *buf, size_t n, Image *img) {
    if (n < 54 || buf[0] != 'B' || buf[1] != 'M') return 0;
    uint32_t off = le32(buf + 10);
    uint32_t hs = le32(buf + 14);
    int w = le32s(buf + 18);
    int h = le32s(buf + 22);
    int bpp = le16(buf + 28);
    uint32_t comp = le32(buf + 30);
    if (hs < 40 || w <= 0 || w > 20000 || h == 0 || abs(h) > 20000 || (bpp != 24 && bpp != 32) || comp != 0) return 0;
    int top_down = h < 0; if (h < 0) h = -h;
    size_t row_size = ((size_t)w * (size_t)bpp / 8 + 3) & ~(size_t)3;
    if ((size_t)off + row_size * (size_t)h > n) return 0;
    unsigned char *rgb = (unsigned char *)malloc((size_t)w * (size_t)h * 3);
    if (!rgb) return 0;
    for (int y = 0; y < h; y++) {
        int dst_y = top_down ? y : (h - 1 - y);
        const unsigned char *row = buf + off + (size_t)y * row_size;
        for (int x = 0; x < w; x++) {
            unsigned char b = row[x * (bpp / 8)], g = row[x * (bpp / 8) + 1], r = row[x * (bpp / 8) + 2];
            size_t oo = ((size_t)dst_y * (size_t)w + (size_t)x) * 3;
            rgb[oo] = r; rgb[oo + 1] = g; rgb[oo + 2] = b;
        }
    }
    img->w = w; img->h = h; img->rgb = rgb;
    return 1;
}

static int ppm_token(const unsigned char *buf, size_t n, size_t *pos, int *out) {
    while (*pos < n) {
        unsigned char c = buf[*pos];
        if (c == '#') { while (*pos < n && buf[*pos] != '\n') (*pos)++; }
        else if (c == ' ' || c == '\t' || c == '\r' || c == '\n') (*pos)++;
        else break;
    }
    if (*pos >= n) return 0;
    int v = 0, any = 0;
    while (*pos < n && buf[*pos] >= '0' && buf[*pos] <= '9') {
        v = v * 10 + (buf[*pos] - '0'); (*pos)++; any = 1;
    }
    *out = v;
    return any;
}

static int decode_ppm(const unsigned char *buf, size_t n, Image *img) {
    if (n < 10 || buf[0] != 'P' || (buf[1] != '6' && buf[1] != '5')) return 0;
    int gray = buf[1] == '5';
    size_t pos = 2; int w, h, maxv;
    if (!ppm_token(buf, n, &pos, &w) || !ppm_token(buf, n, &pos, &h) || !ppm_token(buf, n, &pos, &maxv)) return 0;
    if (w <= 0 || h <= 0 || w > 20000 || h > 20000 || maxv <= 0 || maxv > 255) return 0;
    if (pos >= n) return 0;
    pos++; /* one whitespace */
    size_t need = (size_t)w * (size_t)h * (gray ? 1 : 3);
    if (pos + need > n) return 0;
    unsigned char *rgb = (unsigned char *)malloc((size_t)w * (size_t)h * 3);
    if (!rgb) return 0;
    const unsigned char *p = buf + pos;
    for (int i = 0; i < w * h; i++) {
        if (gray) { rgb[i * 3] = rgb[i * 3 + 1] = rgb[i * 3 + 2] = p[i]; }
        else { rgb[i * 3] = p[i * 3]; rgb[i * 3 + 1] = p[i * 3 + 1]; rgb[i * 3 + 2] = p[i * 3 + 2]; }
    }
    img->w = w; img->h = h; img->rgb = rgb;
    return 1;
}

static int load_image(const char *path, Image *img, char *err, size_t err_cap) {
    size_t n = 0;
    unsigned char *buf = read_all(path, &n);
    if (!buf) { snprintf(err, err_cap, "无法读取文件"); return 0; }
    int ok = 0;
    if (n >= 8 && buf[0] == 137 && buf[1] == 'P' && buf[2] == 'N' && buf[3] == 'G') ok = decode_png(buf, n, img);
    else if (n >= 2 && buf[0] == 'B' && buf[1] == 'M') ok = decode_bmp(buf, n, img);
    else if (n >= 2 && buf[0] == 'P' && (buf[1] == '6' || buf[1] == '5')) ok = decode_ppm(buf, n, img);
    free(buf);
    if (!ok) snprintf(err, err_cap, "不支持的图片格式（救援 C 视觉支持 PNG/BMP/PPM）");
    return ok;
}

static const char *COLOR_NAMES[12] = {"白色", "黑色", "灰色", "红色", "橙色", "黄色", "绿色", "青色", "蓝色", "紫色", "粉色", "棕色"};
static const int COLOR_RGB[12][3] = {
    {245,245,245},{20,20,20},{128,128,128},{210,45,45},{235,140,40},{235,210,60},
    {60,160,80},{50,175,185},{50,95,200},{135,70,180},{235,145,175},{130,85,50}
};

static const char *nearest_color(double r, double g, double b) {
    int best = 2; double bd = 1e30;
    for (int i = 0; i < 12; i++) {
        double dr = r - COLOR_RGB[i][0], dg = g - COLOR_RGB[i][1], db = b - COLOR_RGB[i][2];
        double d = dr * dr + dg * dg + db * db;
        if (d < bd) { bd = d; best = i; }
    }
    return COLOR_NAMES[best];
}

static double lum(int r, int g, int b) { return 0.299 * r + 0.587 * g + 0.114 * b; }

int amika_analyze_image(const char *path, char *cond, size_t cond_cap,
                        int *out_w, int *out_h, char *out_kind, size_t kind_cap) {
    Image img; memset(&img, 0, sizeof(img));
    char err[96] = "";
    if (!load_image(path, &img, err, sizeof(err))) {
        snprintf(cond, cond_cap, "[图像:error|err:%s]", err);
        if (out_kind) snprintf(out_kind, kind_cap, "error");
        return 0;
    }
    int w = img.w, h = img.h;
    if (out_w) *out_w = w; if (out_h) *out_h = h;
    int step = (w > 240 || h > 240) ? ((w > h ? w : h) + 239) / 240 : 1;
    int bins[216]; memset(bins, 0, sizeof(bins));
    double br[216], bg[216], bb[216]; memset(br, 0, sizeof(br)); memset(bg, 0, sizeof(bg)); memset(bb, 0, sizeof(bb));
    long sampled = 0;
    for (int y = 0; y < h; y += step) {
        for (int x = 0; x < w; x += step) {
            size_t o = ((size_t)y * w + x) * 3;
            int r = img.rgb[o], g = img.rgb[o + 1], b = img.rgb[o + 2];
            int ri = r * 6 / 256; if (ri > 5) ri = 5;
            int gi = g * 6 / 256; if (gi > 5) gi = 5;
            int bi = b * 6 / 256; if (bi > 5) bi = 5;
            int k = ri * 36 + gi * 6 + bi;
            bins[k]++; br[k] += r; bg[k] += g; bb[k] += b; sampled++;
        }
    }
    int top[216]; for (int i = 0; i < 216; i++) top[i] = i;
    for (int i = 0; i < 216; i++) for (int j = i + 1; j < 216; j++) if (bins[top[j]] > bins[top[i]]) { int t = top[i]; top[i] = top[j]; top[j] = t; }
    /* dominant background color from top bin */
    double bg_r = 255, bg_g = 255, bg_b = 255;
    if (bins[top[0]] > 0) { bg_r = br[top[0]] / bins[top[0]]; bg_g = bg[top[0]] / bins[top[0]]; bg_b = bb[top[0]] / bins[top[0]]; }
    double bg_l = lum((int)bg_r, (int)bg_g, (int)bg_b);
    long near_bg = 0, ink_total = 0;
    for (int y = 0; y < h; y += step) {
        for (int x = 0; x < w; x += step) {
            size_t o = ((size_t)y * w + x) * 3;
            double dr = img.rgb[o] - bg_r, dg = img.rgb[o + 1] - bg_g, db = img.rgb[o + 2] - bg_b;
            double d = sqrt(dr * dr + dg * dg + db * db);
            if (d < 40) near_bg++;
            if (d > 60) ink_total++;
        }
    }
    double bg_ratio = sampled ? (double)near_bg / sampled : 1.0;
    double ink_ratio = sampled ? (double)ink_total / sampled : 0.0;
    /* row projection for text line bands */
    int lines = 0, band_rows = 0, cur_band = 0;
    int h_sampled = 0;
    for (int y = 0; y < h; y += step) {
        int row_ink = 0;
        for (int x = 0; x < w; x += step) {
            size_t o = ((size_t)y * w + x) * 3;
            double dr = img.rgb[o] - bg_r, dg = img.rgb[o + 1] - bg_g, db = img.rgb[o + 2] - bg_b;
            if (sqrt(dr * dr + dg * dg + db * db) > 60) row_ink++;
        }
        h_sampled++;
        if (row_ink >= (w / step) / 100 + 1) {
            if (!cur_band) { lines++; cur_band = 1; }
            band_rows++;
        } else cur_band = 0;
    }
    int avg_band = lines > 0 ? band_rows / lines : 0;
    int band_h = avg_band * step;
    /* color diversity / saturation */
    int unique = 0; for (int i = 0; i < 216; i++) if (bins[i] > 0) unique++;
    double colorfulness = 0; long csamp = 0;
    for (int y = 0; y < h; y += step) for (int x = 0; x < w; x += step) {
        size_t o = ((size_t)y * w + x) * 3;
        int mx = img.rgb[o], mn = img.rgb[o];
        if (img.rgb[o+1] > mx) mx = img.rgb[o+1]; if (img.rgb[o+1] < mn) mn = img.rgb[o+1];
        if (img.rgb[o+2] > mx) mx = img.rgb[o+2]; if (img.rgb[o+2] < mn) mn = img.rgb[o+2];
        colorfulness += mx - mn; csamp++;
    }
    double sat = csamp ? colorfulness / csamp : 0;
    const char *kind = "drawing"; double conf = 0.62;
    if (bg_ratio > 0.985 || ink_total == 0) {
        kind = "blank"; conf = 0.98;
    } else if (bg_l > 150 && ink_ratio < 0.30 && lines >= 1 &&
               (lines >= 2 || band_h <= h / 4) && unique < 80) {
        kind = "text"; conf = 0.72 + (lines >= 2 ? 0.12 : 0) + (unique < 40 ? 0.06 : 0);
        if (conf > 0.96) conf = 0.96;
    } else if (unique > 55 || sat > 55) {
        kind = "photo"; conf = 0.60 + (unique > 100 ? 0.12 : 0) + (sat > 80 ? 0.10 : 0);
        if (conf > 0.92) conf = 0.92;
    } else {
        kind = "drawing"; conf = 0.64 + (lines <= 4 ? 0.08 : 0);
    }
    if (strcmp(kind, "text") != 0) lines = (strcmp(kind, "blank") == 0) ? 0 : lines;
    /* top 3 color names */
    char colors[160] = "无"; size_t co = 0; int added = 0;
    for (int i = 0; i < 216 && added < 3; i++) {
        int k = top[i]; if (bins[k] <= 0) break;
        double r = br[k] / bins[k], g = bg[k] / bins[k], b = bb[k] / bins[k];
        const char *name = nearest_color(r, g, b);
        int dup = 0; const char *scan = colors;
        while ((scan = strstr(scan, name)) != NULL) { dup = 1; break; }
        if (dup) continue;
        if (added > 0 && co + 1 < sizeof(colors)) { colors[co++] = ','; colors[co] = 0; }
        size_t nl = strlen(name);
        if (co + nl + 1 < sizeof(colors)) { memcpy(colors + co, name, nl); co += nl; colors[co] = 0; }
        added++;
    }
    if (out_kind) snprintf(out_kind, kind_cap, "%s", kind);
    snprintf(cond, cond_cap, "[图像:%s|%dx%d|行:%d|文:无|色:%s|信:%.2f|OCR:无]",
             kind, w, h, lines, colors, conf);
    free(img.rgb);
    return 1;
}