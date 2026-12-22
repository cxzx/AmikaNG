# AmikaNG 0.41.0 原生分层

1. **研发层（可选）**：`amika_ng/selfmodel/hybrid.py` 探测 PyTorch / TensorFlow / JAX；未安装时使用 `torch_compat` / `jax_compat` 纯 NumPy 兼容层，主核不依赖任何外部框架。
2. **主核层（自研，默认且唯一主路径）**：`amika_ng/selfmodel/*` 使用 NumPy/ndarray 实现模型、训练、多模态、感官、记忆、统计与工具箱；统一原语入口 `selfmodel/ndcore.py`（MatMul/BatchMatMul/激活/Softmax/LayerNorm/RMSNorm/注意力/余弦相似度/TopK）全部为纯 NumPy ndarray。
3. **底层算子层（自研 C++/CUDA）**：
   - `native/amika_ops.cpp`：C++17 CPU 算子（MatMul / Add / ReLU / Softmax / LayerNorm），C ABI `float32 row-major`。
   - `native/amika_ops.cu`：CUDA 内核（MatMul / ReLU / Softmax）。
   - `amika_ng/selfmodel/native_ops.py`：ctypes 可选加速桥；**默认始终使用纯 NumPy/ndarray**，仅当显式设置 `AMIKA_ENABLE_NATIVE_OPS=1` 或 `AMIKA_NATIVE_OPS=<库路径>` 时才加载原生库。
   - `native/ops_rs`：同 ABI 的 Rust cdylib 兼容实现，已编译为 `runtime/native/amika_ops_rs.dll`（导出 `rust_cdylib`，可用 `AMIKA_NATIVE_OPS=<路径>` 指定）；
   - 构建示例（Windows 可用 `zig c++ -O3 -shared -target x86_64-windows-gnu native/amika_ops.cpp -o runtime/native/amika_ops.dll`；安装程序会自动尝试 Zig/g++/clang++/cl 并保留已编译 DLL）：
     `g++ -O3 -shared -fPIC native/amika_ops.cpp -o runtime/native/amika_ops.dll`
     `nvcc -O3 -shared -Xcompiler -fPIC native/amika_ops.cu -o runtime/native/amika_ops_cuda.so`
     通过 `AMIKA_NATIVE_OPS=<path>` 指定加载。
4. **安装程序集成**：`installer/build_installer.ps1` 会把 `runtime/native/*.dll` 与 `native/bin/*.exe|*.dll` 打进 `runtime.zip`，安装到 `<安装目录>\runtime\native`；`AmikaNG-Native.cmd` 启动器显式开启原生算子，普通 `AmikaNG.cmd` 继续使用 NumPy 主核默认路径。
5. **工程服务层**：
   - Rust：`native/amika_native.rs`（CLI、发现、投屏、防火墙）与 `native/amika_service.rs`（本地网关反向代理 + `/native/health`）。
   - Go：`native/amika_service.go`（与 Rust 服务等价的 stdlib 实现）。
   - 已编译：`runtime/native/amika-service-rs.exe`（Rust）与 `runtime/native/amika-service-go.exe`（Go），均通过 `/native/health` 实测。
   - 构建：`rustc -O --target x86_64-pc-windows-gnu native/amika_service.rs -o runtime/native/amika-service-rs.exe`（Linux/macOS 用本机默认 target 即可）；`go build -trimpath -ldflags="-s -w" -o runtime/native/amika-service-go.exe native/amika_service.go`。
