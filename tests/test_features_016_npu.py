"""0.20.0：Amika 自研全平台 NPU 支持层（npu.py）——探测、手机 NPU、运行时、自研 INT8 NPU-IR 与 CLI 测试。"""
from __future__ import annotations

import contextlib
import io
import json
import sys
import unittest
from unittest import mock

from amika_ng import cli as cli_mod
from amika_ng import npu as npu_mod
from amika_ng import platforms as pl


def _run_cli(argv):
    out, err = io.StringIO(), io.StringIO()
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli_mod.main(argv)
    except SystemExit as exc:
        code = int(exc.code or 0)
    return code, out.getvalue(), err.getvalue()


def _platform(os_key, arch="arm64"):
    sp = {"windows": "win32", "macos": "darwin", "linux": "linux", "android": "linux"}.get(os_key, "linux")
    env = {"PREFIX": "/data/data/com.termux/files/usr"} if os_key == "android" else {}
    machine = {"x86_64": "x86_64", "arm64": "aarch64", "x86": "i686"}.get(arch, arch)
    return pl.detect_platform(env=env, machine=machine, sys_platform=sp, os_release={})


ANDROID = _platform("android", "arm64")
MAC = _platform("macos", "arm64")
LINUX = _platform("linux", "arm64")
WIN = _platform("windows", "x86_64")


class NpuCatalogTests(unittest.TestCase):
    def test_catalog_covers_all_major_vendors(self):
        ids = {v["id"] for v in npu_mod.VENDORS}
        for need in ("intel", "amd", "qualcomm", "apple", "huawei", "mediatek", "samsung", "google", "unisoc",
                     "rockchip", "horizon", "cambricon", "biren", "enflame", "hailo", "arm", "imagination",
                     "verisilicon", "nxp", "stmicro", "nvidia", "generic"):
            self.assertIn(need, ids, need)
        self.assertGreaterEqual(len(npu_mod.VENDORS), 21)

    def test_phone_vendors_are_marked_mobile(self):
        for vid in ("qualcomm", "mediatek", "samsung", "google", "huawei", "apple", "unisoc"):
            self.assertTrue(npu_mod.VENDOR_BY_ID[vid]["mobile"], vid)
            self.assertTrue(npu_mod.VENDOR_BY_ID[vid]["runtimes"], vid)

    def test_every_vendor_runtime_is_registered(self):
        for v in npu_mod.VENDORS:
            for rt in v["runtimes"]:
                self.assertIn(rt, npu_mod.RUNTIMES, f"{v['id']} -> {rt}")
            self.assertTrue(v.get("note"))

    def test_runtime_matrix_rows(self):
        rows = npu_mod.runtime_matrix()
        self.assertEqual(len(rows), len(npu_mod.VENDORS))
        self.assertTrue(all(r["runtimes"] for r in rows))
        self.assertIn("purepy", npu_mod.RUNTIMES)
        self.assertTrue(npu_mod.RUNTIMES["purepy"].get("always"))

    def test_runtime_listing_has_builtin_and_many_native(self):
        rows = npu_mod.list_runtimes()
        by = {r["runtime"]: r for r in rows}
        self.assertTrue(by["purepy"]["available"])
        self.assertEqual(by["purepy"]["kind"], "builtin")
        self.assertGreaterEqual(len(rows), 20)
        self.assertFalse(by["no_such_runtime"]["available"] if "no_such_runtime" in by else False)
        self.assertFalse(npu_mod.runtime_status("definitely-not-a-runtime")["available"])
        self.assertTrue(npu_mod.runtime_status("onnxruntime")["runtime"] == "onnxruntime")


class NpuTextMatchTests(unittest.TestCase):
    def test_phone_socs(self):
        cases = {
            "Qualcomm Snapdragon 8 Gen 3": "qualcomm",
            "SM8650": "qualcomm",
            "MediaTek Dimensity 9300": "mediatek",
            "MT6989": "mediatek",
            "Samsung Exynos 2400": "samsung",
            "Google Tensor G3": "google",
            "HUAWEI Kirin 9000S": "huawei",
            "UNISOC T820": "unisoc",
            "Apple M3 Pro": "apple",
            "Apple A17 Pro": "apple",
        }
        for text, vid in cases.items():
            self.assertEqual(npu_mod.match_vendor_text(text), vid, text)

    def test_pc_and_edge_names(self):
        cases = {
            "Intel(R) AI Boost": "intel",
            "AMD Ryzen AI 9 HX 370": "amd",
            "Rockchip RK3588": "rockchip",
            "Hailo-8": "hailo",
            "Ascend 910B": "huawei",
            "NVIDIA Jetson Orin": "nvidia",
            "Ethos-U55": "arm",
            "Mystery Device": None,
        }
        for text, vid in cases.items():
            self.assertEqual(npu_mod.match_vendor_text(text), vid, text)


class NpuAndroidDetectionTests(unittest.TestCase):
    def test_snapdragon(self):
        props = {"ro.soc.manufacturer": "Qualcomm", "ro.soc.model": "SM8650", "ro.board.platform": "kalama"}
        items = npu_mod.detect_npus({}, ANDROID, android_props=props, pnp_names=[], dt_compatible="", pci_devices=[], accel=[], dev_nodes=[])
        vendors = [i["vendor"] for i in items]
        self.assertIn("qualcomm", vendors)
        self.assertIn("generic", vendors)  # NNAPI 通用入口
        q = next(i for i in items if i["vendor"] == "qualcomm")
        self.assertTrue(q["mobile"])
        self.assertIn("qnn", q["runtimes"])
        self.assertIn("nnapi", q["runtimes"])
        self.assertEqual(q["platform"], "android")
        self.assertEqual(q["props"]["ro.soc.model"], "SM8650")

    def test_mediatek_samsung_google_huawei_unisoc(self):
        cases = [
            ({"ro.soc.manufacturer": "MediaTek", "ro.soc.model": "MT6989"}, "mediatek"),
            ({"ro.soc.manufacturer": "Samsung", "ro.soc.model": "Exynos 2400"}, "samsung"),
            ({"ro.product.manufacturer": "Google", "ro.soc.model": "Tensor G3"}, "google"),
            ({"ro.soc.manufacturer": "HUAWEI", "ro.soc.model": "Kirin 9000S"}, "huawei"),
            ({"ro.soc.manufacturer": "UNISOC", "ro.soc.model": "T820"}, "unisoc"),
        ]
        for props, vid in cases:
            items = npu_mod.detect_npus({}, ANDROID, android_props=props)
            self.assertIn(vid, [i["vendor"] for i in items], props)
            hit = next(i for i in items if i["vendor"] == vid)
            self.assertTrue(hit["mobile"], vid)
            self.assertEqual(hit["source"], "android-props", vid)

    def test_unknown_android_still_has_nnapi_entry(self):
        items = npu_mod.detect_npus({}, ANDROID, android_props={"ro.product.model": "MysteryPhone"})
        self.assertEqual([i["vendor"] for i in items], ["generic"])
        self.assertEqual(items[0]["runtimes"][0], "nnapi")
        self.assertIn("purepy", items[0]["runtimes"])  # 没有厂商运行时的设备始终有自研 purepy 兜底
        self.assertIn(items[0]["effective_runtime"], ("nnapi", "onnxruntime", "purepy"))

    def test_android_plan_uses_nnapi_when_available(self):
        props = {"ro.soc.manufacturer": "Qualcomm", "ro.soc.model": "SM8650"}
        items = npu_mod.detect_npus({}, ANDROID, android_props=props)

        def fake_status(rt):
            return {"runtime": rt, "available": rt in ("nnapi", "purepy"), "kind": "native" if rt == "nnapi" else "builtin",
                    "detail": "fake"}

        with mock.patch.object(npu_mod, "runtime_status", side_effect=fake_status):
            plan = npu_mod.plan_npu_inference({}, items)
        self.assertEqual(plan["runtime"], "nnapi")
        self.assertEqual(plan["mode"], "native")
        self.assertTrue(plan["native_ready"])
        self.assertTrue(plan["mobile"])
        self.assertEqual(plan["vendor"], "qualcomm")


class NpuAppleLinuxWindowsDetectionTests(unittest.TestCase):
    def test_apple_silicon_ane(self):
        items = npu_mod.detect_npus({}, MAC, cpu_brand="Apple M3 Pro")
        self.assertEqual([i["vendor"] for i in items], ["apple"])
        apple = items[0]
        self.assertTrue(apple["mobile"])
        self.assertEqual(apple["runtime"], "coreml")
        self.assertEqual(apple["platform"], "macos")

    def test_linux_device_tree_rockchip(self):
        items = npu_mod.detect_npus({}, LINUX, dt_compatible="rockchip,rk3588\0rockchip,rk3588-evb\0",
                                    pci_devices=[], accel=[], dev_nodes=[])
        self.assertIn("rockchip", [i["vendor"] for i in items])
        rk = next(i for i in items if i["vendor"] == "rockchip")
        self.assertEqual(rk["source"], "device-tree")
        self.assertFalse(rk["mobile"])
        self.assertIn("rknn", rk["runtimes"])

    def test_linux_pci_accelerator_intel_and_nvidia_skip(self):
        pci = [
            {"vendor": "0x8086", "device": "0x7d1d", "class": "0x120000", "slot": "0000:00:0b.0"},
            {"vendor": "0x10de", "device": "0x2684", "class": "0x030000", "slot": "0000:01:00.0"},
        ]
        items = npu_mod.detect_npus({}, LINUX, dt_compatible="", pci_devices=pci, accel=[], dev_nodes=[])
        vendors = [i["vendor"] for i in items]
        self.assertIn("intel", vendors)
        self.assertNotIn("nvidia", vendors)  # 普通独显不冒充 NPU

    def test_linux_accel_and_dev_nodes(self):
        items = npu_mod.detect_npus({}, LINUX, dt_compatible="", pci_devices=[], accel=["accel0"],
                                    dev_nodes=["/dev/davinci0", "/dev/rknpu"])
        vendors = [i["vendor"] for i in items]
        self.assertIn("generic", vendors)
        self.assertIn("huawei", vendors)
        self.assertIn("rockchip", vendors)

    def test_windows_pnp_names(self):
        items = npu_mod.detect_npus({}, WIN, pnp_names=["Qualcomm Hexagon NPU", "Intel(R) AI Boost", "Unknown AI Accelerator"])
        vendors = [i["vendor"] for i in items]
        self.assertIn("qualcomm", vendors)
        self.assertIn("intel", vendors)
        self.assertIn("generic", vendors)
        q = next(i for i in items if i["vendor"] == "qualcomm")
        self.assertTrue(q["mobile"])
        i = next(i for i in items if i["vendor"] == "intel")
        self.assertIn("openvino", i["runtimes"])

    def test_env_override(self):
        env = {"AMIKA_NG_NPU_NAME": "MediaTek APU 890", "AMIKA_NG_NPU_VENDOR": "mediatek"}
        items = npu_mod.detect_npus(env, WIN, pnp_names=[])
        self.assertTrue(any(i["vendor"] == "mediatek" and i["source"] == "env" for i in items))

    def test_env_override_infers_vendor(self):
        items = npu_mod.detect_npus({"AMIKA_NG_NPU_NAME": "Hailo-8L"}, WIN, pnp_names=[])
        self.assertEqual(items[0]["vendor"], "hailo")


class NpuIRTests(unittest.TestCase):
    def test_quantize_symmetric_roundtrip(self):
        vals = [-1.0, -0.5, 0.0, 0.25, 1.0, 0.75]
        q, scale = npu_mod.quantize_symmetric(vals)
        self.assertTrue(all(isinstance(v, int) and -128 <= v <= 127 for v in q))
        self.assertTrue(all(abs(qv * scale - v) <= max(0.02, abs(v) * 0.02) + 0.01 for qv, v in zip(q, vals)))
        self.assertEqual(scale, 1.0 / 127.0)

    def test_quantize_zero_vector(self):
        q, scale = npu_mod.quantize_symmetric([0.0, 0.0])
        self.assertEqual(q, [0, 0])
        self.assertEqual(scale, 1.0)
        self.assertEqual(npu_mod.quantize_symmetric([]), ([], 1.0))

    def test_matmul_int8_exact(self):
        a = [[1, 2], [3, 4]]
        b = [[5, 6], [7, 8]]
        self.assertEqual(npu_mod.matmul_int8(a, b), [[19, 22], [43, 50]])
        self.assertEqual(npu_mod.matmul_int8([], []), [])

    def test_matmul_dimension_mismatch(self):
        with self.assertRaises(npu_mod.NpuError):
            npu_mod.matmul_int8([[1, 2, 3]], [[1, 2]])

    def test_linear_int8_accuracy(self):
        x = [[0.8, -0.4, 0.2], [-0.1, 0.6, 0.9]]
        w = [[0.5, -0.2], [0.3, 0.7], [-0.6, 0.4]]
        b = [0.05, -0.1]
        res = npu_mod.linear_int8(x, w, b)
        self.assertEqual(res["shape"], [2, 2])
        self.assertEqual(res["runtime"], "purepy-int8")
        ref = []
        for row in x:
            ref.append([sum(row[k] * w[k][j] for k in range(3)) + b[j] for j in range(2)])
        for i in range(2):
            for j in range(2):
                self.assertAlmostEqual(res["output"][i][j], ref[i][j], delta=0.05)

    def test_linear_int8_relu(self):
        res = npu_mod.linear_int8([[1.0, 0.0]], [[1.0, -1.0], [0.5, 0.5]], [0.0, 0.0], relu=True)
        self.assertGreaterEqual(res["output"][0][0], 0.0)
        self.assertEqual(res["output"][0][1], 0.0)

    def test_linear_int8_bad_shapes(self):
        with self.assertRaises(npu_mod.NpuError):
            npu_mod.linear_int8([[1.0, 2.0]], [[1.0], [2.0], [3.0]])
        with self.assertRaises(npu_mod.NpuError):
            npu_mod.linear_int8([], [])

    def test_run_ir_linear_relu_softmax(self):
        graph = [{"op": "linear", "x": "x", "weight": "W", "bias": "b", "out": "h", "relu": True},
                 {"op": "softmax", "x": "h", "out": "p"}]
        inputs = {"x": [[0.8, -0.4, 0.2]], "W": [[0.5, -0.2], [0.3, 0.7], [-0.6, 0.4]], "b": [0.05, -0.1]}
        res = npu_mod.run_ir(graph, inputs)
        self.assertEqual(res["runtime"], "purepy-int8")
        p = res["result"][0]
        self.assertAlmostEqual(sum(p), 1.0, places=5)
        self.assertTrue(all(0.0 <= v <= 1.0 for v in p))
        self.assertEqual(res["shapes"]["p"], [1, 2])

    def test_run_ir_add_and_bad_op(self):
        res = npu_mod.run_ir([{"op": "add", "a": "a", "b": "b", "out": "c"}], {"a": [1.0, 2.0], "b": [0.5, -1.0]})
        self.assertEqual(res["result"], [1.5, 1.0])
        with self.assertRaises(npu_mod.NpuError):
            npu_mod.run_ir([{"op": "conv9d", "x": "a", "out": "c"}], {"a": [1.0]})
        with self.assertRaises(npu_mod.NpuError):
            npu_mod.run_ir([{"op": "relu", "x": "missing", "out": "c"}], {})

    def test_benchmark_purepy(self):
        res = npu_mod.benchmark_purepy(size=8, rounds=1)
        self.assertEqual(res["runtime"], "purepy-int8")
        self.assertEqual(res["size"], 8)
        self.assertGreater(res["gops"], 0.0)
        self.assertIn("checksum", res)
        text = npu_mod.format_bench(res)
        self.assertIn("INT8", text)


class NpuPlanTests(unittest.TestCase):
    def test_no_npu_falls_back_to_purepy_and_is_honest(self):
        plan = npu_mod.plan_npu_inference({}, [])
        self.assertEqual(plan["runtime"], "purepy")
        self.assertEqual(plan["mode"], "emulated")
        self.assertFalse(plan["native_ready"])
        self.assertIsNone(plan["device"])
        self.assertIn("未探测到 NPU", plan["note"])

    def test_no_npu_and_purepy_disabled(self):
        plan = npu_mod.plan_npu_inference({"npu": {"allow_pure_python": False}}, [])
        self.assertIsNone(plan["runtime"])
        self.assertEqual(plan["mode"], "none")

    def test_native_device_selected(self):
        syn = [{"vendor": "intel", "vendor_label": "Intel NPU", "name": "Intel AI Boost", "source": "pnp",
                "runtime": "openvino", "runtimes": ["openvino", "onnxruntime"], "mobile": False,
                "native_ready": True, "effective_runtime": "openvino", "platform": "windows"}]

        def fake_status(rt):
            return {"runtime": rt, "available": rt in ("openvino", "purepy"), "kind": "native", "detail": "fake"}

        with mock.patch.object(npu_mod, "runtime_status", side_effect=fake_status):
            plan = npu_mod.plan_npu_inference({}, syn)
        self.assertEqual(plan["runtime"], "openvino")
        self.assertEqual(plan["onnxruntime_provider"], "OpenVINOExecutionProvider")
        self.assertEqual(plan["provider_options"], {"device_type": "NPU"})
        self.assertTrue(plan["native_ready"])

    def test_emulated_when_vendor_runtime_missing(self):
        syn = [{"vendor": "mediatek", "vendor_label": "MTK", "name": "MediaTek APU", "source": "android-props",
                "runtime": "neuropilot", "runtimes": ["neuropilot", "nnapi"], "mobile": True,
                "native_ready": False, "effective_runtime": "purepy", "platform": "android"}]
        with mock.patch.object(npu_mod, "runtime_status", side_effect=lambda rt: {"runtime": rt, "available": rt == "purepy", "kind": "builtin", "detail": ""}):
            plan = npu_mod.plan_npu_inference({}, syn)
        self.assertEqual(plan["runtime"], "purepy")
        self.assertEqual(plan["mode"], "emulated")
        self.assertTrue(plan["mobile"])
        self.assertEqual(plan["vendor"], "mediatek")

    def test_best_npu_prefers_native_and_specific(self):
        a = {"vendor": "generic", "name": "Generic", "native_ready": False}
        b = {"vendor": "qualcomm", "name": "Q", "native_ready": False}
        c = {"vendor": "intel", "name": "I", "native_ready": True}
        self.assertEqual(npu_mod.best_npu([a, b])["vendor"], "qualcomm")
        self.assertEqual(npu_mod.best_npu([a, b, c])["vendor"], "intel")
        self.assertIsNone(npu_mod.best_npu([]))

    def test_ort_options(self):
        self.assertEqual(npu_mod._ort_options("qnn", {})["htp_graph_finalization_optimization_mode"], "3")
        self.assertEqual(npu_mod._ort_options("cann", {}), {"device": "npu:0"})
        self.assertIn("config_file", npu_mod._ort_options("ryzenai", {}))


class NpuCLITests(unittest.TestCase):
    def test_matrix_text(self):
        code, out, err = _run_cli(["npu", "matrix"])
        self.assertEqual(code, 0, err)
        for kw in ("qualcomm", "mediatek", "samsung", "google", "apple", "huawei", "RKNPU".lower()):
            self.assertIn(kw, out.lower())
        self.assertIn("NN".upper(), out.upper())

    def test_matrix_json(self):
        code, out, _ = _run_cli(["npu", "matrix", "--json"])
        self.assertEqual(code, 0)
        rows = json.loads(out)
        self.assertGreaterEqual(len(rows), 21)
        self.assertTrue(any(r["vendor"] == "apple" and r["mobile"] for r in rows))

    def test_detect_json(self):
        code, out, _ = _run_cli(["npu", "detect", "--json"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertIn("npus", data)
        self.assertEqual(data["count"], len(data["npus"]))

    def test_detect_text(self):
        code, out, _ = _run_cli(["npu", "detect"])
        self.assertEqual(code, 0)
        self.assertIn("NPU", out)
        self.assertIn("purepy", out)

    def test_runtimes_json_has_purepy(self):
        code, out, _ = _run_cli(["npu", "runtimes", "--json"])
        self.assertEqual(code, 0)
        rows = json.loads(out)
        by = {r["runtime"]: r for r in rows}
        self.assertTrue(by["purepy"]["available"])

    def test_run_and_run_json(self):
        code, out, _ = _run_cli(["npu", "run"])
        self.assertEqual(code, 0)
        self.assertIn("purepy-int8", out)
        code, out, _ = _run_cli(["npu", "run", "--json"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["runtime"], "purepy-int8")
        self.assertAlmostEqual(sum(data["prob"][0]), 1.0, places=5)

    def test_bench_json(self):
        code, out, _ = _run_cli(["npu", "bench", "--size", "8", "--rounds", "1", "--json"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["size"], 8)
        self.assertGreater(data["gops"], 0)

    def test_plan_json_no_npu(self):
        code, out, _ = _run_cli(["npu", "plan", "--json"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertIn(data["mode"], ("emulated", "native", "none"))
        self.assertIn("runtime", data)
        self.assertIn("note", data)

    def test_platform_matrix_mentions_npu(self):
        code, out, _ = _run_cli(["platform", "matrix"])
        self.assertEqual(code, 0)
        self.assertIn("NPU", out)


if __name__ == "__main__":
    unittest.main()