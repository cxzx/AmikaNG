"""原生算子打包进安装程序的回归。"""
from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DLL = ROOT / "runtime" / "native" / "amika_ops.dll"


class NativeInstallerIntegrationTests(unittest.TestCase):
    def test_build_script_packages_native_runtime(self):
        build = (ROOT / "installer" / "build_installer.ps1").read_text(encoding="utf-8")
        self.assertIn("runtime\\native", build)
        self.assertIn("native\\bin", build)
        self.assertIn("amika_ops.cpp", build)
        installer = (ROOT / "installer" / "amika_installer.py").read_text(encoding="utf-8")
        self.assertIn("AmikaNG-Native.cmd", installer)
        self.assertIn("AMIKA_ENABLE_NATIVE_OPS", installer)

    def test_compiled_native_ops_match_numpy_when_present(self):
        if not DLL.is_file():
            self.skipTest("runtime/native/amika_ops.dll 尚未编译")
        code = (
            "import numpy as np\n"
            "from amika_ng.selfmodel import native_ops as n\n"
            "info = n.backend_info()\n"
            "assert info['backend'] == 'native', info\n"
            "a = np.array([[1,2],[3,4]], dtype=np.float32)\n"
            "b = np.array([[5,6],[7,8]], dtype=np.float32)\n"
            "np.testing.assert_allclose(n.matmul(a,b), a @ b, rtol=1e-5)\n"
            "np.testing.assert_allclose(n.relu(np.array([-1,2],dtype=np.float32)), [0,2])\n"
            "sm = n.softmax(np.array([[1,2,3]], dtype=np.float32))\n"
            "np.testing.assert_allclose(sm.sum(axis=1), [1.0], rtol=1e-5)\n"
            "ln = n.layernorm(np.array([[1,2,3,4]], dtype=np.float32))\n"
            "assert abs(float(ln.mean())) < 1e-4\n"
            "print(info['implementation'], info['library'])\n"
        )
        env = dict(os.environ)
        env["AMIKA_NATIVE_OPS"] = str(DLL)
        env["AMIKA_ENABLE_NATIVE_OPS"] = "1"
        out = subprocess.check_output([sys.executable, "-c", code], cwd=str(ROOT), env=env, text=True)
        self.assertIn("cpp", out.lower())


if __name__ == "__main__":
    unittest.main()