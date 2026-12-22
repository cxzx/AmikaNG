# AmikaNG 0.21.0 · Android 支持说明

## 官方支持方式：Termux（零 root，ARM64 / ARMv7 / x86_64 模拟器均可）

1. 从 **F-Droid** 安装 Termux（https://f-droid.org/packages/com.termux/ ；Play 商店新版 Termux 已停止维护，不推荐）。
2. 把 `AmikaNG-0.21.0-universal.tar.gz` 传到手机并解压（或用 `curl` 下载）：
   ```bash
   pkg install -y bash
   bash packaging/android/install-termux.sh
   ```
   脚本会自动 `pkg install -y python`（如缺失）、优先安装同包的 `amika_ng-0.21.0-py3-none-any.whl`，没有 pip 时直接离线复制源码到 `$PREFIX/share/amika-ng` 并生成 `amika-ng` 启动器。
3. 授权存储（可选，用于上传/保存文件到 `/sdcard`）：`termux-setup-storage`
4. 使用：
   ```bash
   amika-ng ui --console     # 终端对话（/软件 /生成 /生意 /账本 /技能 /平台）
   amika-ng platform         # 查看设备/发行版/包管理器/ARM 状态
   ```
   AmikaNG 的 `storage.py` 已适配 Android：磁盘探测会额外识别 `/storage/emulated/0`、`/sdcard`、`$EXTERNAL_STORAGE`、`/data`，空间不足时自动切换保存目录。

## 为什么不是直接装一个 APK？

原生 APK 需要 Android SDK + Gradle + 签名密钥在 Android 环境下打包（网页无法凭空生成合法签名的 APK）。本版本已做到：
- 纯 Python 通用轮子 `amika_ng-0.21.0-py3-none-any.whl`（任意 CPU 架构通用）；
- Termux 一键安装/卸载脚本；
- 全部核心功能（对话内核、自研办公生成、商业顾问、本地软件探测、DSH 技能镜像、磁盘探测）在 Android/Termux 下可用，仅「图形 Tk 窗口 / Windows 3D 桌宠 / Windows 专用安装器」不适用。

后续如需独立 APK，可在有 Android SDK 的机器上把 Termux 方案封装为 WebView/Chaquopy 壳，本脚本与纯 Python 包可直接复用。
