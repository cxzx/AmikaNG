#ifndef AMIKA_RESCUE_VISION_H
#define AMIKA_RESCUE_VISION_H

#include <stddef.h>

/* Analyze an image file and build an Amika multimodal condition token.
 * Supports PNG (8-bit non-interlaced), BMP (24/32-bit uncompressed), PPM/PGM (P6/P5).
 * Returns 1 on success and writes "[图像:kind|WxH|行:N|文:无|色:...|信:0.xx|OCR:无]",
 * or on failure writes "[图像:error|err:...]" and returns 0. */
int amika_analyze_image(const char *path, char *cond, size_t cond_cap,
                        int *out_w, int *out_h, char *out_kind, size_t kind_cap);

#endif