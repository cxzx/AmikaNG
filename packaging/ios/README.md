# AmikaNG 0.21.0 · iOS / iPadOS 支持说明

iOS 是封闭沙盒系统：**没有 apt/dnf/brew，没有 Termux，也不能直接安装 `.deb`/`.rpm`/`.whl` 到系统**。
AmikaNG 用三条在 App Store 规则内可行的路径支持 iPhone / iPad（全部不需要越狱）：

| 方式 | 是否需要电脑 | 是否需要开发者账号 | 能做什么 |
|---|---|---|---|
| **1. 移动端 Web/PWA（推荐）** | 需要一台运行 AmikaNG 的电脑（Windows/Linux/macOS 均可） | 否 | Safari 打开 →「添加到主屏幕」成桌面 App；对话、全部本地指令、相册/文件/任意格式上传 |
| **2. a-Shell 本机离线运行** | 否（首次需把 `universal.tar.gz` 放进「文件」） | 否 | 在 iPhone/iPad 本机跑纯 Python 核心：CLI 对话、内容生成、商业测算、NPU 探测/规划、自研 INT8 微内核；也能本机起 `amika-ng web` 给 Safari 用 |
| **3. 原生 `.ipa`（可选，上架 App Store）** | 需要 macOS + Xcode | 需要 Apple Developer Program（$99/年） | 原生 App 外壳、可调用 Core ML / Apple Neural Engine；可提交 App Store 或 TestFlight |

## 方式 1：Web / PWA（推荐，零安装）

在电脑上（Windows / Linux / macOS 任意一个）执行：

```bash
amika-ng web --lan
# 或指定端口/口令：
amika-ng web --lan --port 8765 --token mypass
```

终端会打印本机与局域网地址（如 `http://192.168.1.20:8765/?token=abc123`）。

1. iPhone / iPad 连同一个 Wi-Fi，用 **Safari** 打开该地址；
2. 点 Safari 底部「分享」→「**添加到主屏幕**」→ 桌面出现 **AmikaNG** 图标；
3. 从主屏幕打开即全屏 PWA：龙女头像、气泡对话、快捷指令（`/平台 /npu /软件 /生成 /生意 /技能`）；
4. 点左下角 **＋** 可从「照片图库 / 拍照 / 选取文件」上传：图片、PDF、Office、压缩包等任意格式，直接进入 AmikaNG 附件库（磁盘空间不足时自动换盘，复用 `storage.py`）。

安全提示：`--lan` 未指定 `--token` 时会自动生成随机口令；服务只应在本机/可信局域网使用，不要直接映射到公网。
也可以用 `amika-ng web`（默认仅监听 `127.0.0.1`）配合反向代理 / HTTPS 使用。iOS Safari 的 Service Worker 需要 HTTPS 或 localhost；局域网 http 下「添加到主屏幕」仍然可用，只是离线外壳缓存不生效。

## 方式 2：a-Shell 本机离线运行（无需电脑）

1. App Store 搜索安装免费的 **a-Shell**（内置 Python 3）；
2. 把 `AmikaNG-0.21.0-universal.tar.gz` 或 `amika_ng-0.21.0-py3-none-any.whl` 保存到「文件」App（例如「我的 iPhone」或 iCloud Drive）；
3. 在 a-Shell 中执行：

```sh
cd ~/Documents            # 或 iCloud 对应目录
tar xzf AmikaNG-0.21.0-universal.tar.gz
cd AmikaNG-0.21.0
sh packaging/ios/install-ios.sh
~/bin/amika-ng --version
```

脚本行为：
- 若同目录/上级有 `amika_ng-0.21.0-py3-none-any.whl` 且 pip 可用：`pip install --user --no-deps --no-build-isolation` 安装纯 Python 轮子；
- 否则把 `amika_ng/` 源码复制到 `~/Documents/amika-ng-src`，生成启动器 `~/bin/amika-ng`（自动设置 `PYTHONPATH` 与 `AMIKA_IOS=1`），完全离线可用；
- `sh packaging/ios/install-ios.sh --uninstall` 一键卸载；`--prefix <dir>` 可改安装目录。

在 a-Shell 中使用：

```sh
~/bin/amika-ng platform          # 识别为 ios-arm64 / iPhone/iPad
~/bin/amika-ng ui --console      # 终端对话
~/bin/amika-ng npu               # 探测 Apple Neural Engine 并给出 Core ML 规划
~/bin/amika-ng npu run           # 自研 NPU-IR 示例（purepy INT8，本机可跑）
~/bin/amika-ng web --host 127.0.0.1 --port 8765
# 然后用 Safari 打开 http://127.0.0.1:8765 并「添加到主屏幕」
~/bin/amika-ng make docx "写一份实习总结模板"   # 生成文件到当前目录/附件库，可在「文件」中分享
```

## 方式 3：原生 `.ipa` / App Store（需要 macOS + Xcode + Apple 开发者账号）

```bash
bash packaging/ios/build_ios.sh
# 或在 macOS 上指定 Team ID 归档：
bash packaging/ios/build_ios.sh --team-id XXXXXXXXXX
```

脚本会：
1. 把 `amika_ng` 源码与 `packaging/ios/briefcase.toml.example`（BeeWare Briefcase 配置）放入 `build/ios-briefcase`；
2. 调用 `briefcase create iOS` / `briefcase build iOS`（需 `python3 -m pip install briefcase`）生成 Xcode 工程；
3. 有 Team ID 时执行 `xcodebuild archive`，并打印导出 `.ipa` 与上传 App Store Connect / Transporter 的步骤。

上架提醒：
- Bundle ID（模板为 `com.amikang`）需在 Apple Developer 账号注册，签名证书与描述文件需在 Xcode 配置；
- App Store 审核要求隐私清单（Privacy Manifest）与用途说明（相册/文件权限文案已在 `briefcase.toml.example` 的 `info` 给出）；
- 本仓库不包含已签名的 `.ipa`（签名只能在你的 macOS + 开发者账号下完成）。

## NPU / Apple Neural Engine 说明

- `npu.py` 已把 Apple 加入 iOS 探测：识别为 `apple` 厂商、`platform=ios`，运行时清单包含 `coreml`（ONNX Runtime EP：`CoreMLExecutionProvider`，`provider_options={"ModelFormat":"NeuralNetwork","MLComputeUnits":"ALL"}`）；
- **如实说明**：`CoreML.framework` 在 iOS 上是系统自带，但 a-Shell / PWA 里的 Python 进程不能直接调用 Core ML；`runtime_status("coreml")` 在 iOS 上仅当原生 Xcode 宿主显式设置 `AMIKA_IOS_NATIVE=1` 或存在 `coremltools`/`coremlcompiler` 时才报告可用，否则自动回退到 Amika 自研 `purepy` INT8 微内核（CPU 通用执行，可在 a-Shell 中实际运行）；
- 若要做真正的 ANE 硬件加速，需用方式 3 的 Xcode 原生工程链接 Core ML 调用模型（可复用 `plan_npu_inference()` 输出的规划）。

## 已验证 / 未验证（诚实边界）

| 项目 | 状态 |
|---|---|
| 平台识别 `ios-arm64`、iPhone/iPad 机型名归一化、能力矩阵 iOS 列、安装指南 iOS 分支 | ✅ 单元测试（注入模拟 iOS 平台） |
| 移动端 Web/PWA（首页、manifest、Service Worker、图标、对话、上传、口令鉴权） | ✅ 自动化测试真实 HTTP 请求（Windows/Linux） |
| `install-ios.sh` 在模拟 iOS/a-Shell 的 `$HOME` 下安装/运行/卸载 | ✅ 在 Linux 上以 `--force` + 模拟 HOME 验证 |
| `build_ios.sh` 语法与交互提示 | ✅ `bash -n`；**未**在真 Mac/Xcode 上生成并签名 `.ipa` |
| 在真实 iPhone/iPad 的 Safari「添加到主屏幕」 | ⚠️ 遵循标准 PWA 元数据，但未在真机实测 |
| Apple Neural Engine 真机硬件加速 | ⚠️ 需 Xcode 原生宿主调用 Core ML，未在真机验证 |