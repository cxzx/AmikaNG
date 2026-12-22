# AmikaNG → Windows 11 自带 Microsoft Store 安装说明（0.21.0）

Windows 11 的「Microsoft Store」只接受两种应用：**MSIX/APPX 打包应用**（含 Desktop Bridge 打包的 Win32 应用）和少数托管应用。
AmikaNG 是 Python 桌面应用，因此采用 **MSIX（Full Trust 打包 Win32）** 方案，本目录提供全部打包材料：

| 文件 | 作用 |
|---|---|
| `AppxManifest.xml` | MSIX 清单模板（`__VERSION4__`、`__ARCH__` 由脚本替换；声明 `runFullTrust` 与 Windows 11 目标设备族） |
| `make_assets.py` | 纯 Python 生成商店要求的所有 PNG 图标/磁贴（Square44/71/150/310、Wide310x150、StoreLogo、SplashScreen） |
| `build_msix.ps1` | 一键：组装布局 → `makeappx pack` → 可选 `signtool` 签名 → 生成 `.appinstaller` |
| `../winget/` | WinGet 清单模板（`winget install AmikaNG` 用，可选） |

## 一、生成 MSIX 包（本机可做）

前提：已构建出 Windows 应用目录（里面有 `AmikaNG.exe`）。然后：

```powershell
pwsh -NoProfile -File packaging\windows\msix\build_msix.ps1 -AppDir "<含 AmikaNG.exe 的目录>" -Version 0.21.0 -Arch x64
```

- 有 Windows SDK（`makeappx.exe`）时会直接产出 `dist\AmikaNG-0.21.0-x64.msix`。
- 没有 SDK 时会生成完整的 `build\msix\layout\`（清单 + 图标 + app 文件）与 `.appinstaller`，装好 SDK 后执行：
  `makeappx pack /d build\msix\layout /p dist\AmikaNG-0.21.0-x64.msix /o`
- Windows 11 ARM64 设备：用 ARM64 版本的 AmikaNG 目录再跑 `-Arch arm64`。
- 上架商店的包**不需要**自己签名（Partner Center 会重签）；侧载测试才需要 `-Sign -CertPath cert.pfx -CertPassword pwd`。

## 二、真正上架到 Windows 11 自带商店（需要你的微软账号）

1. 打开 [Partner Center](https://partner.microsoft.com/dashboard) → 注册 **Microsoft Partner Center 开发者账号**（个人开发者一次性费用约 ¥116 / $19，学生或企业可走对应通道；组织账号需实名/税号）。
2. 新建应用：`Apps and games` → `New product` → `MSIX or PWA app` → **Reserve product name**（如 `AmikaNG`）。
3. 填写商店资料：描述、分类（Productivity / Utilities）、至少 1 张 300×300 图标（`make_assets.py` 已生成 `StoreListing-300x300.png`）、截图（可用 Windows 端运行截图）、隐私政策链接、支持联系方式、年龄分级问卷。
4. 上传 `AmikaNG-0.21.0-x64.msix`（可同时上传 arm64 包），等待认证（通常 1–3 个工作日）。
5. 通过后，任何 Windows 11 用户即可在自带的 **Microsoft Store** 搜索 `AmikaNG` 安装，也可用商店徽章网页版链接分发。

## 三、不上架也能用「侧载 / 应用安装程序」体验

1. **开发者模式侧载**：设置 → 系统 → 开发者选项 → 打开「开发人员模式」；
   然后 PowerShell：`Add-AppxPackage -Path .\AmikaNG-0.21.0-x64.msix`（未签名包需开启开发者模式或先信任自签证书）。
2. **App Installer 网页安装**：把 `.msix` 与 `.appinstaller` 上传到任意 HTTPS 空间，修改 `.appinstaller` 里的 `https://example.com/amika/` 为真实地址，用户双击 `.appinstaller` 即自动安装/更新（第一次需在「设置 → 应用 → 高级应用设置」允许任意来源或安装受信任证书）。
3. **自签名步骤**（仅测试）：
   ```powershell
   New-SelfSignedCertificate -Type CodeSigningCert -Subject "CN=AmikaNG" -CertStoreLocation Cert:\CurrentUser\My
   $cert = Get-ChildItem Cert:\CurrentUser\My | Where-Object { $_.Subject -eq "CN=AmikaNG" } | Select-Object -First 1
   Export-PfxCertificate -Cert $cert -FilePath .\amika.pfx -Password (ConvertTo-SecureString "123456" -AsPlainText -Force)
   # 把证书导入「受信任人」与「受信任根证书颁发机构」后，用 build_msix.ps1 -Sign -CertPath .\amika.pfx -CertPassword 123456
   ```
   ⚠ 清单中 `Publisher="CN=AmikaNG"` 必须与签名证书主题完全一致（用正式证书时把 `AppxManifest.xml` 里的 Publisher 改成你证书的发布者名称）。

## 边界说明（诚实告知）

- 微软不允许脚本/程序「自动上架」商店：必须由开发者本人用微软账号在 Partner Center 提交并等待认证。本版本能交付的是**符合商店规范的 MSIX 包、清单、全套图标和可重复构建脚本**。
- 若本机既没有 Windows SDK 也没有 `AmikaNG.exe` 应用目录，脚本会给出明确提示而不能凭空产出 `.msix`；此时仍可用 0.21.0 的安装程序 `AmikaNG-Setup-0.21.0.exe` 安装，再对其安装目录执行 `build_msix.ps1`。
- 原生 Android APK（非 Termux）需要 Android SDK/Gradle 另行构建；0.21.0 的 Android 支持通过 Termux 安装脚本 + 通用纯 Python wheel 实现。