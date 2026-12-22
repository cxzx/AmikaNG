"""Windows 后台进程 / 系统服务（自研 SCM 服务 + 当前用户登录自启动）测试。"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from amika_ng import service


class LauncherTests(unittest.TestCase):
    def test_generated_launchers_compile_and_reference_entrypoints(self):
        svc_src = service.service_launcher_source()
        bg_src = service.background_launcher_source()
        compile(svc_src, "AmikaNG-Service.py", "exec")
        compile(bg_src, "AmikaNG-Background.pyw", "exec")
        self.assertIn("from amika_ng.service import run_service", svc_src)
        self.assertIn("run_service()", svc_src)
        self.assertIn("from amika_ng.cli import main", bg_src)
        self.assertIn("main([\"run\"])", bg_src)
        self.assertIn("os.chdir", svc_src)
        self.assertIn("AMIKA_NG_CONFIG", bg_src)

    def test_write_launchers_creates_both_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            res = service.write_launchers(tmp)
            self.assertTrue(Path(res["service_launcher"]).is_file())
            self.assertTrue(Path(res["background_launcher"]).is_file())
            self.assertEqual(Path(res["service_launcher"]).name, "AmikaNG-Service.py")
            self.assertEqual(Path(res["background_launcher"]).name, "AmikaNG-Background.pyw")

    def test_service_bin_path_quotes_python_and_launcher(self):
        with tempfile.TemporaryDirectory() as tmp:
            bp = service.service_bin_path(r"C:\Program Files\Python\python.exe", tmp)
            self.assertEqual(bp, f'"C:\\Program Files\\Python\\python.exe" "{Path(tmp) / "AmikaNG-Service.py"}"')


class StatusFormatTests(unittest.TestCase):
    def test_format_status_states(self):
        txt = service.format_status({"installed": True, "state_label": "RUNNING", "start_type": "2   AUTO_START"},
                                    autostart={"registered": True, "command": '"pythonw.exe" "x.pyw"'})
        self.assertIn("Windows 服务 AmikaNG: RUNNING", txt)
        self.assertIn("当前用户登录自启动", txt)
        txt2 = service.format_status({"installed": False}, autostart={"registered": False, "command": ""})
        self.assertIn("未注册", txt2)

    def test_state_constants(self):
        self.assertEqual(service.STATE_LABELS[service.SERVICE_RUNNING], "RUNNING")
        self.assertEqual(service.STATE_LABELS[service.SERVICE_STOPPED], "STOPPED")


@unittest.skipUnless(os.name == "nt", "Windows only")
class WindowsManagementTests(unittest.TestCase):
    def test_install_service_uses_sc_exe_with_autostart(self):
        calls = []

        def fake_run(cmd, timeout=60.0):
            calls.append(cmd)
            if cmd[:2] == ["sc.exe", "query"]:
                return 1, "FAILED 1060"
            return 0, "OK"

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(service, "_run", side_effect=fake_run):
            res = service.install_service(sys.executable, tmp, start=False)
            self.assertTrue((Path(tmp) / "AmikaNG-Service.py").is_file())
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["action"], "create")
        create = next(c for c in calls if c[:2] == ["sc.exe", "create"])
        self.assertIn("binPath=", create)
        self.assertIn(service.SERVICE_NAME, create)
        self.assertIn("auto", create)
        self.assertTrue(any(c[:2] == ["sc.exe", "failure"] for c in calls))
        self.assertTrue(any(c[:2] == ["sc.exe", "description"] for c in calls))

    def test_install_service_updates_existing(self):
        calls = []

        def fake_run(cmd, timeout=60.0):
            calls.append(cmd)
            if cmd[:2] == ["sc.exe", "query"]:
                return 0, "STATE              : 1  STOPPED\n"
            return 0, "OK"

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(service, "_run", side_effect=fake_run):
            res = service.install_service(sys.executable, tmp, start=False)
        self.assertTrue(res["ok"])
        self.assertEqual(res["action"], "update")
        self.assertTrue(any(c[:2] == ["sc.exe", "config"] for c in calls))
        self.assertFalse(any(c[:2] == ["sc.exe", "create"] for c in calls))

    def test_install_service_without_admin_returns_error(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(service, "_run", return_value=(5, "CreateService FAILED 5: 拒绝访问")):
            res = service.install_service(sys.executable, tmp, start=False)
        self.assertFalse(res["ok"])
        self.assertIn("5", str(res.get("error")))

    def test_user_autostart_register_and_unregister(self):
        # 先清理，确保幂等；测试后再次清理，不污染用户注册表
        service.unregister_user_autostart()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                res = service.register_user_autostart(sys.executable, tmp)
                self.assertTrue(res["ok"], res)
                self.assertIn("AmikaNG-Background.pyw", res["command"])
                self.assertIn("pythonw", res["command"].lower()) if Path(sys.executable).with_name("pythonw.exe").is_file() else None
                self.assertTrue((Path(tmp) / "AmikaNG-Background.pyw").is_file())
                info = service.user_autostart_registered()
                self.assertTrue(info["registered"])
                self.assertEqual(info["command"], res["command"])
        finally:
            service.unregister_user_autostart()
        self.assertFalse(service.user_autostart_registered()["registered"])

    def test_install_autostart_falls_back_to_user_when_not_admin(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(service, "is_admin", return_value=False), \
                mock.patch.object(service, "register_user_autostart",
                                  return_value={"ok": True, "command": "x"}) as reg:
            res = service.install_autostart(sys.executable, tmp, log=lambda _m: None)
            self.assertEqual(res["mode"], "user_autostart")
            self.assertTrue(reg.called)
        try:
            service.unregister_user_autostart()
        except Exception:
            pass

    def test_install_autostart_prefers_service_when_admin(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(service, "is_admin", return_value=True), \
                mock.patch.object(service, "install_service",
                                  return_value={"ok": True, "bin_path": "bp", "started": True}) as inst, \
                mock.patch.object(service, "register_user_autostart") as reg:
            res = service.install_autostart(sys.executable, tmp, log=lambda _m: None)
            self.assertEqual(res["mode"], "service")
            self.assertTrue(inst.called)
            self.assertFalse(reg.called)


if __name__ == "__main__":
    unittest.main()