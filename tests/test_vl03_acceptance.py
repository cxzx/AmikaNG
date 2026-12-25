"""VL-03 验收脚本单测：注入 fake runner，不依赖真实宿主机。"""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import vl03_firstboot_acceptance as vl  # noqa: E402


class VL03AcceptanceTests(unittest.TestCase):
    def test_a1_pass(self):
        with mock.patch.object(vl, "run_remote", return_value="7.0.14-30-pve\n"):
            self.assertTrue(vl.check_a1_kernel("fake").passed)

    def test_a1_fail_wrong_kernel(self):
        with mock.patch.object(vl, "run_remote", return_value="6.8.0-1-amd64"):
            self.assertFalse(vl.check_a1_kernel("fake").passed)

    def test_a2_detects_inet(self):
        out = "2: vmbr0: <BROADCAST,MULTICAST,UP> mtu 1500\n    inet 192.168.1.5/24 brd 192.168.1.255 scope global vmbr0"
        with mock.patch.object(vl, "run_remote", return_value=out):
            self.assertTrue(vl.check_a2_vmbr0("fake").passed)

    def test_a3_requires_all_three_active(self):
        good = "".join(f"{s}=active\n" for s in vl.PVE_SERVICES)
        with mock.patch.object(vl, "run_remote", return_value=good):
            self.assertTrue(vl.check_a3_services("fake").passed)
        bad = good.replace("pveproxy=active", "pveproxy=failed")
        with mock.patch.object(vl, "run_remote", return_value=bad):
            self.assertFalse(vl.check_a3_services("fake").passed)

    def test_a4_base_done_marker(self):
        with mock.patch.object(vl, "run_remote",
                               return_value="base.done\nnet.done\nBASE_DONE=yes"):
            self.assertTrue(vl.check_a4_steps("fake").passed)
        with mock.patch.object(vl, "run_remote",
                               return_value="net.done\nBASE_DONE=no"):
            self.assertFalse(vl.check_a4_steps("fake").passed)

    def test_a5_http_200(self):
        with mock.patch.object(vl, "run_remote", return_value="200"):
            self.assertTrue(vl.check_a5_pveproxy("fake").passed)
        with mock.patch.object(vl, "run_remote", return_value="000"):
            self.assertFalse(vl.check_a5_pveproxy("fake").passed)


if __name__ == "__main__":
    unittest.main()
