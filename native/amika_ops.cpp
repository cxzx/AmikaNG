/* AmikaNG self-developed low-level operator ABI (C++17 / CUDA).
 * All tensors are contiguous float32 row-major. The same C ABI is consumed by
 * amika_ng/selfmodel/native_ops.py through ctypes; build with:
 *   g++ -O3 -shared -fPIC native/amika_ops.cpp -o runtime/native/amika_ops.dll
 * CUDA kernels live in native/amika_ops.cu and can be selected at build time
 * with -DAMIKA_USE_CUDA and linked against cudart.
 */
#include <cmath>
#include <cstddef>
#ifdef AMIKA_USE_CUDA
#include <cuda_runtime.h>
#endif

#ifdef _WIN32
#define AMIKA_OPS_API __declspec(dllexport)
#else
#define AMIKA_OPS_API __attribute__((visibility("default")))
#endif

extern "C" {

AMIKA_OPS_API const char* amika_ops_impl_name(void) { return "cpp"; }

AMIKA_OPS_API void amika_matmul_f32(const float* a, const float* b, float* out,
                      int m, int k, int n) {
    for (int i = 0; i < m; ++i) {
        for (int j = 0; j < n; ++j) {
            float acc = 0.0f;
            for (int t = 0; t < k; ++t) acc += a[i * k + t] * b[t * n + j];
            out[i * n + j] = acc;
        }
    }
}

AMIKA_OPS_API void amika_add_f32(const float* a, const float* b, float* out, int n) {
    for (int i = 0; i < n; ++i) out[i] = a[i] + b[i];
}

AMIKA_OPS_API void amika_relu_f32(const float* a, float* out, int n) {
    for (int i = 0; i < n; ++i) out[i] = a[i] > 0.0f ? a[i] : 0.0f;
}

AMIKA_OPS_API void amika_softmax_f32(const float* x, float* out, int rows, int cols) {
    for (int r = 0; r < rows; ++r) {
        const float* row = x + r * cols;
        float* dst = out + r * cols;
        float mx = row[0];
        for (int j = 1; j < cols; ++j) if (row[j] > mx) mx = row[j];
        float sum = 0.0f;
        for (int j = 0; j < cols; ++j) {
            float v = std::exp(row[j] - mx);
            dst[j] = v;
            sum += v;
        }
        float inv = 1.0f / sum;
        for (int j = 0; j < cols; ++j) dst[j] *= inv;
    }
}

AMIKA_OPS_API void amika_layernorm_f32(const float* x, const float* weight, const float* bias,
                         float* out, int rows, int cols, float eps) {
    for (int r = 0; r < rows; ++r) {
        const float* row = x + r * cols;
        float* dst = out + r * cols;
        float mean = 0.0f;
        for (int j = 0; j < cols; ++j) mean += row[j];
        mean /= (float)cols;
        float var = 0.0f;
        for (int j = 0; j < cols; ++j) {
            float d = row[j] - mean;
            var += d * d;
        }
        var /= (float)cols;
        float inv = 1.0f / std::sqrt(var + eps);
        for (int j = 0; j < cols; ++j)
            dst[j] = (row[j] - mean) * inv * (weight ? weight[j] : 1.0f) + (bias ? bias[j] : 0.0f);
    }
}

}  // extern "C"