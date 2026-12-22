"""0.20.0：跨平台支持（platforms.py）+ 跨平台界面（crossui.py）+ 磁盘/软件 POSIX 适配 + 打包产物自检。"""
from __future__ import annotations

import contextlib
import io
import json
import os
import platform as pyplatform
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

from amika_ng import cli as cli_mod
from amika_ng import crossui
from amika_ng import localapps as la
from amika_ng import platforms as pl
from amika_ng import storage

ROOT = Path(__file__).resolve().parents[1]
IS_WIN = os.name == "nt"


def _run_cli(argv, stdin_text=None):
    out, err = io.StringIO(), io.StringIO()
    old_stdin = sys.stdin
    try:
        if stdin_text is not None:
            sys.stdin = io.StringIO(stdin_text)
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = cli_mod.main(argv)
        except SystemExit as exc:
            code = int(exc.code or 0)
    finally:
        sys.stdin = old_stdin
    return code, out.getvalue(), err.getvalue()


class ArchTests(unittest.TestCase):
    def test_x86_64_aliases(self):
        for m in ("x86_64", "AMD64", "x64"):
            r = pl.normalize_arch(m)
            self.assertEqual(r["arch"], "x86_64")
            self.assertEqual(r["bits"], 64)
            self.assertTrue(r["is_x86"])
            self.assertFalse(r["is_arm"])

    def test_arm64_aliases(self):
        for m in ("aarch64", "arm64"):
            r = pl.normalize_arch(m)
            self.assertEqual(r["arch"], "arm64")
            self.assertTrue(r["is_arm"])
            self.assertEqual(r["bits"], 64)

    def test_armv7(self):
        for m in ("armv7l", "armv7", "armv6l"):
            r = pl.normalize_arch(m)
            self.assertEqual(r["arch"], "armv7")
            self.assertEqual(r["bits"], 32)
            self.assertTrue(r["is_arm"])

    def test_riscv_and_loongarch(self):
        self.assertEqual(pl.normalize_arch("riscv64")["arch"], "riscv64")
        self.assertEqual(pl.normalize_arch("loongarch64")["arch"], "loongarch64")
        self.assertEqual(pl.normalize_arch("s390x")["arch"], "s390x")
        self.assertEqual(pl.normalize_arch("ppc64le")["arch"], "ppc64le")

    def test_x86_32_and_unknown(self):
        self.assertEqual(pl.normalize_arch("i686")["arch"], "x86")
        r = pl.normalize_arch("mips")
        self.assertEqual(r["arch"], "unknown")
        self.assertEqual(r["bits"], 0)

    def test_current_machine_matches_platform(self):
        r = pl.normalize_arch()
        self.assertEqual(r["raw"], (pyplatform.machine() or "").strip().lower())
        self.assertNotEqual(r["arch"], "unknown")


class DistroTests(unittest.TestCase):
    def test_ubuntu(self):
        d = pl.detect_linux_distro({"ID": "ubuntu", "VERSION_ID": "22.04", "PRETTY_NAME": "Ubuntu 22.04 LTS"})
        self.assertEqual(d["package_manager"], "apt")
        self.assertEqual(d["package_format"], "deb")
        self.assertTrue(d["is_debian"])
        self.assertIn("apt", d["install_cmd"])
        self.assertEqual(d["version"], "22.04")

    def test_mint_via_id_like(self):
        d = pl.detect_linux_distro({"ID": "linuxmint", "ID_LIKE": "ubuntu debian", "NAME": "Linux Mint"})
        self.assertTrue(d["is_debian"])
        self.assertEqual(d["package_format"], "deb")

    def test_fedora_family(self):
        for did in ("fedora", "rhel", "centos", "rocky", "almalinux"):
            d = pl.detect_linux_distro({"ID": did})
            self.assertEqual(d["package_manager"], "dnf", did)
            self.assertEqual(d["package_format"], "rpm", did)
            self.assertTrue(d["is_rpm"], did)

    def test_opensuse_uses_zypper(self):
        d = pl.detect_linux_distro({"ID": "opensuse-leap", "ID_LIKE": "suse opensuse"})
        self.assertEqual(d["package_manager"], "zypper")
        self.assertEqual(d["package_format"], "rpm")

    def test_arch_family(self):
        d = pl.detect_linux_distro({"ID": "arch"})
        self.assertEqual(d["package_manager"], "pacman")
        self.assertTrue(d["is_arch"])
        self.assertEqual(d["package_format"], "pkg.tar.zst")
        m = pl.detect_linux_distro({"ID": "manjaro"})
        self.assertTrue(m["is_arch"])

    def test_alpine_family(self):
        d = pl.detect_linux_distro({"ID": "alpine"})
        self.assertEqual(d["package_manager"], "apk")
        self.assertTrue(d["is_alpine"])

    def test_other_package_managers(self):
        for did, pm in (("void", "xbps"), ("solus", "eopkg"), ("gentoo", "emerge"), ("nixos", "nix")):
            self.assertEqual(pl.detect_linux_distro({"ID": did})["package_manager"], pm, did)

    def test_unknown_distro_falls_back_to_tarball(self):
        d = pl.detect_linux_distro({"ID": "mycustomos", "PRETTY_NAME": "My Custom OS"})
        self.assertEqual(d["package_manager"], "unknown")
        self.assertEqual(d["package_format"], "tar.gz")
        self.assertEqual(d["name"], "My Custom OS")


class DetectPlatformTests(unittest.TestCase):
    def test_windows_x64(self):
        p = pl.detect_platform(env={}, machine="AMD64", sys_platform="win32")
        self.assertEqual(p["os"], "windows")
        self.assertEqual(p["arch"], "x86_64")
        self.assertEqual(p["package_format"], "exe")
        self.assertTrue(p["has_display"])
        self.assertEqual(pl.platform_tag(p), "windows-x86_64")

    def test_windows_arm64(self):
        p = pl.detect_platform(env={}, machine="ARM64", sys_platform="win32")
        self.assertEqual(p["os"], "windows")
        self.assertEqual(p["arch"], "arm64")
        self.assertTrue(p["is_arm"])

    def test_macos_apple_silicon(self):
        p = pl.detect_platform(env={}, machine="arm64", sys_platform="darwin")
        self.assertEqual(p["os"], "macos")
        self.assertEqual(p["arch"], "arm64")
        self.assertEqual(p["package_format"], "app")
        self.assertTrue(p["has_display"])
        self.assertEqual(pl.platform_tag(p), "macos-arm64")

    def test_macos_intel(self):
        p = pl.detect_platform(env={}, machine="x86_64", sys_platform="darwin")
        self.assertEqual(p["os"], "macos")
        self.assertEqual(p["arch"], "x86_64")
        self.assertEqual(pl.platform_tag(p), "macos-x86_64")

    def test_linux_ubuntu_arm64(self):
        p = pl.detect_platform(env={"DISPLAY": ":0"}, machine="aarch64", sys_platform="linux",
                               os_release={"ID": "ubuntu", "PRETTY_NAME": "Ubuntu 24.04 LTS", "VERSION_ID": "24.04"})
        self.assertEqual(p["os"], "linux")
        self.assertEqual(p["distro_id"], "ubuntu")
        self.assertEqual(p["package_format"], "deb")
        self.assertEqual(p["arch"], "arm64")
        self.assertTrue(p["is_arm"])
        self.assertEqual(pl.platform_tag(p), "linux-arm64")

    def test_linux_no_display_headless(self):
        p = pl.detect_platform(env={"SSH_CONNECTION": "1 2 3 4"}, machine="x86_64", sys_platform="linux",
                               os_release={"ID": "debian"})
        self.assertFalse(p["has_display"])
        self.assertEqual(p["package_manager"], "apt")

    def test_android_termux(self):
        env = {"PREFIX": "/data/data/com.termux/files/usr", "TERMUX_VERSION": "0.118"}
        p = pl.detect_platform(env=env, machine="aarch64", sys_platform="linux", os_release={})
        self.assertEqual(p["os"], "android")
        self.assertTrue(p["termux"])
        self.assertEqual(p["package_manager"], "pkg")
        self.assertEqual(p["distro_id"], "termux")
        self.assertEqual(p["arch"], "arm64")

    def test_android_non_termux(self):
        p = pl.detect_platform(env={}, machine="armv7l", sys_platform="linux", os_release={})
        # 没有 ANDROID_ROOT/ANDROID_DATA 时视为普通 Linux；注入 ANDROID_ROOT 才识别为 Android
        self.assertEqual(p["os"], "linux")
        p2 = pl.detect_platform(env={"ANDROID_ROOT": "/system", "ANDROID_DATA": "/data"}, machine="armv7l",
                                sys_platform="linux", os_release={})
        self.assertEqual(p2["os"], "android")
        self.assertFalse(p2["termux"])
        self.assertEqual(p2["arch"], "armv7")

    def test_current_platform_runs(self):
        p = pl.detect_platform()
        self.assertIn(p["os"], ("windows", "macos", "linux", "android", "other"))
        self.assertTrue(p["python"])


class MatrixTests(unittest.TestCase):
    def test_features_cover_core_capabilities(self):
        keys = {r["key"] for r in pl.platform_matrix(pl.detect_platform(env={}, machine="x86_64", sys_platform="win32"))}
        for k in ("core", "localapps", "maker", "business", "plugin_hub", "storage", "attachments", "gui"):
            self.assertIn(k, keys)

    def test_windows_and_linux_gui_status(self):
        rows = {r["key"]: r for r in pl.platform_matrix()}
        self.assertEqual(rows["gui"]["windows"], "full")
        self.assertEqual(rows["gui"]["macos"], "tk")
        self.assertEqual(rows["gui"]["linux"], "tk")
        self.assertEqual(rows["gui"]["android"], "cli")
        self.assertEqual(rows["desktop_pet"]["macos"], "none")
        self.assertEqual(rows["desktop_pet"]["linux"], "none")
        self.assertEqual(rows["core"]["android"], "full")

    def test_supports_true_and_false(self):
        p = pl.detect_platform(env={}, machine="x86_64", sys_platform="win32")
        self.assertTrue(pl.supports("core", p))
        self.assertTrue(pl.supports("business", p))
        self.assertTrue(pl.supports("desktop_pet", p))
        self.assertFalse(pl.supports("no_such_feature", p))
        mac = pl.detect_platform(env={}, machine="arm64", sys_platform="darwin")
        self.assertFalse(pl.supports("desktop_pet", mac))
        self.assertTrue(pl.supports("gui", mac))

    def test_format_outputs(self):
        p = pl.detect_platform(env={"DISPLAY": ":0"}, machine="aarch64", sys_platform="linux",
                               os_release={"ID": "ubuntu", "PRETTY_NAME": "Ubuntu 24.04", "VERSION_ID": "24.04"})
        text = pl.format_platform(p)
        self.assertIn("Ubuntu 24.04", text)
        self.assertIn("ARM64", text)
        self.assertIn("apt", text)
        mtext = pl.format_matrix(pl.platform_matrix(p))
        self.assertIn("能力", mtext)
        self.assertIn("ARM", mtext)
        g = pl.install_guide(p)
        self.assertIn(".deb", g)
        self.assertIn("universal.tar.gz", g)
        self.assertIn("amika_ng-0.20.0-py3-none-any.whl", g)
        self.assertIn("PKGBUILD", g)
        self.assertIn("Termux", g)
        self.assertIn("MSIX", g)

    def test_guides_per_platform(self):
        cases = [
            (pl.detect_platform(env={}, machine="x86_64", sys_platform="darwin"), "macOS"),
            (pl.detect_platform(env={"PREFIX": "/data/data/com.termux/files/usr"}, machine="aarch64",
                                sys_platform="linux", os_release={}), "Termux"),
            (pl.detect_platform(env={}, machine="AMD64", sys_platform="win32"), "Windows"),
            (pl.detect_platform(env={}, machine="x86_64", sys_platform="linux", os_release={"ID": "fedora"}), "rpm"),
        ]
        for p, needle in cases:
            g = pl.install_guide(p)
            self.assertIn(needle, g, p["os"])
        self.assertTrue(pl.format_guide(cases[0][0]))
        s = pl.summary()
        self.assertIn("platform", s)
        self.assertEqual(len(s["matrix"]), len(pl.FEATURES))


class StoragePosixTests(unittest.TestCase):
    @unittest.skipIf(IS_WIN, "POSIX 分支在 Linux/macOS 上验证")
    def test_roots_include_slash_and_probe_nonempty(self):
        roots = storage._drive_roots()
        self.assertTrue(roots)
        self.assertEqual(roots[0], "/")
        disks = storage.probe_disks()
        self.assertTrue(len(disks) >= 1)
        self.assertIn("root", disks[0])
        self.assertIn("free", disks[0])
        self.assertIn("total", disks[0])
        self.assertIn("free_gb", disks[0])

    @unittest.skipIf(IS_WIN, "POSIX 分支在 Linux/macOS 上验证")
    def test_root_of_longest_mount(self):
        roots = storage._drive_roots()
        cur = os.getcwd()
        r = storage._root_of(cur)
        self.assertTrue(any(cur == x or cur.startswith(x.rstrip("/") + "/") or x == "/" for x in [r]))
        self.assertTrue(cur.startswith(r.rstrip("/")) or r == "/")

    def test_same_drive_handles_root(self):
        self.assertTrue(storage._same_drive("/", "/"))
        self.assertTrue(storage._same_drive("C:\\", "C:/"))
        if not IS_WIN:
            self.assertFalse(storage._same_drive("/tmp/user", "/"))

    @unittest.skipIf(IS_WIN, "POSIX 分支在 Linux/macOS 上验证")
    def test_posix_mounts_linux(self):
        if sys.platform.startswith("linux") and os.path.exists("/proc/mounts"):
            m = storage._posix_mounts()
            self.assertTrue(m)
            self.assertIn("/", m)


class LocalAppsPosixTests(unittest.TestCase):
    @unittest.skipIf(IS_WIN, "POSIX 目录在 Linux/macOS 上验证")
    def test_posix_catalog_has_22_and_pkgs(self):
        entries = [e for e in la.SOFTWARE_CATALOG if e.get("pkgs")]
        self.assertGreaterEqual(len(entries), 20)
        by_id = {e["id"]: e for e in entries}
        for i in ("gimp", "inkscape", "blender", "libreoffice", "ffmpeg", "git", "vim"):
            self.assertIn(i, by_id)
            self.assertTrue(by_id[i]["pkgs"])

    @unittest.skipIf(IS_WIN, "POSIX 目录在 Linux/macOS 上验证")
    def test_install_dry_run_posix_uses_pkg_manager(self):
        if not any(shutil.which(pm) for pm in ("apt-get", "dnf", "pacman", "zypper", "apk", "pkg")):
            self.skipTest("no known package manager in PATH")
        res = la.install_app("gimp", dry_run=True)
        self.assertTrue(res.get("dry_run"), res)
        cmd = " ".join(str(x) for x in (res.get("cmd") or []))
        self.assertTrue(cmd, res)
        self.assertTrue(any(pm in cmd for pm in ("apt-get", "dnf", "pacman", "zypper", "apk", "brew", "xbps", "eopkg")), cmd)

    @unittest.skipIf(IS_WIN, "POSIX 目录在 Linux/macOS 上验证")
    def test_open_target_missing_path_reports_result(self):
        r = la.open_target("/definitely/not/exist/amika-016.txt")
        self.assertIn("ok", r)
        self.assertFalse(r.get("ok"))

    def test_privileged_callable(self):
        out = la._privileged(["true"])
        self.assertIsInstance(out, list)
        self.assertEqual(out[-1], "true")


class CrossUITests(unittest.TestCase):
    def test_companion_callbacks(self):
        seen = []
        c = crossui._Companion(say_cb=lambda t: seen.append(("say", t)), state_cb=lambda s: seen.append(("state", s)),
                               action_cb=lambda a: seen.append(("action", a)))
        c.set_state("thinking")
        c.do_action("wave", 1.0)
        c.say("你好")
        c.set_level(3)
        self.assertEqual(seen, [("state", "thinking"), ("action", "wave"), ("say", "你好")])

    def test_companion_without_callbacks_safe(self):
        c = crossui._Companion()
        c.set_state("idle"); c.do_action("x"); c.say("y"); c.set_level(1)

    def test_offline_reply_lists_local_commands(self):
        text = crossui._offline_reply("你好", {})
        for kw in ("/软件", "/生成", "/生意", "/账本", "/技能", "/平台"):
            self.assertIn(kw, text)

    def test_helpers_exist(self):
        self.assertTrue(callable(crossui.run_gui))
        self.assertTrue(callable(crossui.run_console))
        self.assertIn("accent", crossui.PALETTE)

    def test_console_repl_exit_and_platform(self):
        old_py_ver = pl.__dict__.get("_FORCE")
        out = io.StringIO()
        old_stdin = sys.stdin
        try:
            sys.stdin = io.StringIO("/平台\n/exit\n")
            with contextlib.redirect_stdout(out):
                code = crossui.run_console({})
        finally:
            sys.stdin = old_stdin
        self.assertEqual(code, 0)
        txt = out.getvalue()
        self.assertIn("AmikaNG 跨平台信息", txt)
        from amika_ng import __version__
        self.assertIn(__version__, txt)


class CLIPlatformTests(unittest.TestCase):
    def test_platform_info_text(self):
        code, out, err = _run_cli(["platform"])
        self.assertEqual(code, 0, err)
        self.assertIn("AmikaNG 跨平台信息", out)
        self.assertIn("产物标签", out)

    def test_platform_info_json(self):
        code, out, err = _run_cli(["platform", "--json"])
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertIn("os", data)
        self.assertIn("arch", data)
        self.assertIn("package_manager", data)
        s = pl.summary()
        self.assertIn("platform", s)
        self.assertIn("matrix", s)
        self.assertIn("tag", s)

    def test_platform_matrix_and_guide(self):
        code, out, _ = _run_cli(["platform", "matrix"])
        self.assertEqual(code, 0)
        self.assertIn("ARM", out)
        code, out2, _ = _run_cli(["platform", "guide"])
        self.assertEqual(code, 0)
        self.assertIn("全部安装产物", out2)

    def test_storage_probe_cli(self):
        code, out, _ = _run_cli(["storage", "probe"])
        self.assertEqual(code, 0)
        self.assertTrue(out.strip())

    def test_version_is_016(self):
        from amika_ng import __version__
        self.assertRegex(__version__, r"^\d+\.\d+\.\d+$")
        code, out, _ = _run_cli(["--version"])
        self.assertEqual(code, 0)
        self.assertIn(__version__, out)


@unittest.skipIf(IS_WIN, "Linux 主机上校验 shell 脚本语法")
class PackagingFilesTests(unittest.TestCase):
    def test_all_packaging_files_present(self):
        rels = [
            "pyproject.toml",
            "packaging/linux/install.sh", "packaging/linux/build_deb.sh", "packaging/linux/build_rpm.sh",
            "packaging/linux/build_tarball.sh", "packaging/linux/amika-ng.desktop", "packaging/linux/amika-ng.svg",
            "packaging/linux/amika-ng-wrapper", "packaging/linux/amika-ng.spec.in", "packaging/linux/PKGBUILD",
            "packaging/linux/APKBUILD",
            "packaging/macos/install-macos.sh", "packaging/macos/build_pkg.sh",
            "packaging/android/install-termux.sh", "packaging/android/README.md",
            "packaging/windows/msix/AppxManifest.xml", "packaging/windows/msix/build_msix.ps1",
            "packaging/windows/msix/make_assets.py", "packaging/windows/msix/store-submission.md",
            "packaging/windows/winget/AmikaNG.AmikaNG.yaml",
        ]
        for r in rels:
            self.assertTrue((ROOT / r).is_file(), r)

    def test_shell_scripts_syntax_and_executable(self):
        scripts = [
            "packaging/linux/install.sh", "packaging/linux/build_deb.sh", "packaging/linux/build_rpm.sh",
            "packaging/linux/build_tarball.sh", "packaging/linux/amika-ng-wrapper",
            "packaging/macos/install-macos.sh", "packaging/macos/build_pkg.sh",
            "packaging/android/install-termux.sh",
        ]
        bash = shutil.which("bash")
        for r in scripts:
            p = ROOT / r
            self.assertTrue(os.access(p, os.X_OK), f"{r} should be executable")
            if bash:
                res = subprocess.run([bash, "-n", str(p)], capture_output=True, text=True)
                self.assertEqual(res.returncode, 0, f"{r}: {res.stderr}")

    def test_desktop_entry_and_templates(self):
        desktop = (ROOT / "packaging/linux/amika-ng.desktop").read_text(encoding="utf-8")
        self.assertIn("Type=Application", desktop)
        self.assertIn("Exec=@BIN@ ui", desktop)
        manifest = (ROOT / "packaging/windows/msix/AppxManifest.xml").read_text(encoding="utf-8")
        self.assertIn("__VERSION4__", manifest)
        self.assertIn("runFullTrust", manifest)
        self.assertIn("Windows.Desktop", manifest)
        spec = (ROOT / "packaging/linux/amika-ng.spec.in").read_text(encoding="utf-8")
        self.assertIn("@VERSION@", spec)
        self.assertIn("BuildArch:      noarch", spec)
        pkgbuild = (ROOT / "packaging/linux/PKGBUILD").read_text(encoding="utf-8")
        self.assertIn("arch=('any')", pkgbuild)
        self.assertIn("pkgver=0.20.0", pkgbuild)
        apk = (ROOT / "packaging/linux/APKBUILD").read_text(encoding="utf-8")
        self.assertIn('arch="noarch"', apk)
        self.assertIn("pkgver=0.20.0", apk)

    def test_pyproject_metadata(self):
        text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        from amika_ng import __version__
        self.assertIn(f'version = "{__version__}"', text)
        self.assertIn('amika-ng = "amika_ng.cli:main"', text)
        self.assertIn('requires-python = ">=3.9"', text)
        self.assertIn("dependencies = []", text)

    def test_manifest_generation_with_assets(self):
        """纯 Python 图标生成器应能生成合法 PNG（带 PNG 签名）。"""
        script = ROOT / "packaging/windows/msix/make_assets.py"
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            res = subprocess.run([sys.executable, str(script), td], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)
            for name in ("StoreLogo.png", "Square44x44Logo.png", "Wide310x150Logo.png", "SplashScreen.png"):
                data = (Path(td) / name).read_bytes()
                self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n", name)
                self.assertGreater(len(data), 200)


if __name__ == "__main__":
    unittest.main()