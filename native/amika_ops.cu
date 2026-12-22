/* AmikaNG CUDA operator kernels (optional acceleration layer).
 * Build example (Windows/Linux with CUDA Toolkit):
 *   nvcc -O3 -shared -Xcompiler -fPIC native/amika_ops.cu -o runtime/native/amika_ops_cuda.so
 * The Python loader uses the CPU/C ABI library first; CUDA is selected when a
 * CUDA-enabled build is supplied via AMIKA_NATIVE_OPS.
 */
#if defined(__CUDACC__) || defined(__CUDA__)
#include <cuda_runtime.h>
#include <cmath>

#ifdef _WIN32
#define AMIKA_OPS_API __declspec(dllexport)
#else
#define AMIKA_OPS_API __attribute__((visibility("default")))
#endif

__global__ void amika_relu_kernel(const float* a, float* out, int n) {
    int i = blockIdx.x * blockDim.x + threadIdx.x;
    if (i < n) out[i] = a[i] > 0.0f ? a[i] : 0.0f;
}

__global__ void amika_matmul_kernel(const float* a, const float* b, float* out,
                                    int m, int k, int n) {
    int i = blockIdx.y * blockDim.y + threadIdx.y;
    int j = blockIdx.x * blockDim.x + threadIdx.x;
    if (i >= m || j >= n) return;
    float acc = 0.0f;
    for (int t = 0; t < k; ++t) acc += a[i * k + t] * b[t * n + j];
    out[i * n + j] = acc;
}

__global__ void amika_softmax_kernel(const float* x, float* out, int rows, int cols) {
    int r = blockIdx.x;
    if (r >= rows) return;
    const float* row = x + r * cols;
    float* dst = out + r * cols;
    float mx = row[0];
    for (int j = 1; j < cols; ++j) mx = fmaxf(mx, row[j]);
    float sum = 0.0f;
    for (int j = 0; j < cols; ++j) sum += expf(row[j] - mx);
    for (int j = 0; j < cols; ++j) dst[j] = expf(row[j] - mx) / sum;
}

extern "C" {
AMIKA_OPS_API void amika_cuda_relu_f32(const float* a, float* out, int n) {
    int threads = 256;
    int blocks = (n + threads - 1) / threads;
    amika_relu_kernel<<<blocks, threads>>>(a, out, n);
    cudaDeviceSynchronize();
}

AMIKA_OPS_API void amika_cuda_matmul_f32(const float* a, const float* b, float* out,
                           int m, int k, int n) {
    dim3 block(16, 16);
    dim3 grid((n + 15) / 16, (m + 15) / 16);
    amika_matmul_kernel<<<grid, block>>>(a, b, out, m, k, n);
    cudaDeviceSynchronize();
}

AMIKA_OPS_API void amika_cuda_softmax_f32(const float* x, float* out, int rows, int cols) {
    amika_softmax_kernel<<<rows, 1>>>(x, out, rows, cols);
    cudaDeviceSynchronize();
}
}
#endif