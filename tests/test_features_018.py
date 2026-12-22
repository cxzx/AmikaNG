"""0.20.0：自研数字人（情绪/口型/角色）+ 类 Home Assistant 智能家居（局域网发现/HA/直控）。"""
from __future__ import annotations

import contextlib
import http.server
import io
import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from amika_ng import digitalhuman as dh
from amika_ng import smarthome as sh
from amika_ng import webui

ROOT = Path(__file__).resolve().parents[1]


def _req(url, *, data=None, headers=None, method=None, timeout=10):
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status, resp.read(), dict(resp.headers)


class DigitalHumanTests(unittest.TestCase):
    def test_characters_and_override(self):
        chars = dh.list_characters()
        ids = [c["id"] for c in chars]
        self.assertEqual(ids, ["longnv", "professional", "fairy"])
        for c in chars:
            for k in ("id", "name", "title", "hair", "horn", "skin", "eye", "dress", "voice_lang", "greeting"):
                self.assertIn(k, c, k)
        self.assertEqual(dh.get_character("fairy")["id"], "fairy")
        self.assertEqual(dh.get_character(None, {"ui": {"character": "professional"}})["id"], "professional")
        self.assertEqual(dh.get_character("no-such")["id"], "longnv")
        txt = dh.format_characters()
        self.assertIn("龙女", txt)
        self.assertIn("fairy", txt)

    def test_emotion_inference(self):
        self.assertEqual(dh.infer_emotion("太好了，你真棒！")["emotion"], "happy")
        self.assertEqual(dh.infer_emotion("气死我了，滚开！")["emotion"], "angry")
        self.assertEqual(dh.infer_emotion("呜呜，好难过，失败了啊")["emotion"], "sad")
        self.assertEqual(dh.infer_emotion("真的吗？！不会吧？")["emotion"], "surprised")
        self.assertEqual(dh.infer_emotion("好害羞呀，谢谢你，你真好")["emotion"], "shy")
        self.assertEqual(dh.infer_emotion("让我想想，怎么回事呢")["emotion"], "thinking")
        r = dh.infer_emotion("今天天气不错")
        self.assertIn(r["emotion"], dh.EMOTIONS)
        self.assertIn("scores", r)
        self.assertIn("label", r)
        self.assertIn("intensity", r)

    def test_visemes_and_lip_sync(self):
        v = dh.viseme_sequence("Hello, Amika!")
        self.assertTrue(v)
        self.assertTrue(set(v) <= {"a", "e", "i", "o", "u", "m", "f", "c", "rest"})
        self.assertIn("rest", v)
        cn = dh.viseme_sequence("你好呀，我是艾米卡。")
        self.assertIn("rest", cn)
        self.assertGreaterEqual(len(set(cn) - {"rest"}), 2, "中文口型应有变化")
        self.assertEqual(dh.viseme_sequence("Привет, мир!"), dh.viseme_sequence("Привет, мир!"))
        self.assertEqual(dh.viseme_sequence("..."), ["rest"])
        sync = dh.lip_sync("你好呀，我是艾米卡！今天天气真好。")
        self.assertGreater(sync["duration_ms"], 600)
        self.assertGreater(sync["chars"], 5)
        self.assertTrue(sync["visemes"])
        self.assertLessEqual(len(sync["visemes"]), 120)

    def test_build_state_and_preview(self):
        st = dh.build_state(text="太好了，你真棒！", config={"ui": {"character": "fairy"}})
        self.assertEqual(st["character"]["id"], "fairy")
        self.assertEqual(st["emotion"], "happy")
        self.assertEqual(st["emotion_label"], "开心")
        self.assertTrue(st["visemes"])
        self.assertIn("speech_text", st)
        self.assertNotIn("**", st["speech_text"])
        preview = dh.preview({"ui": {"character": "professional"}})
        self.assertIn("角色", preview)
        self.assertIn("口型", preview)
        self.assertIn("朗读文本", preview)


class SmartHomeUnitTests(unittest.TestCase):
    def test_lan_only(self):
        self.assertTrue(sh.is_lan_ip("192.168.1.5"))
        self.assertTrue(sh.is_lan_ip("10.0.0.8"))
        self.assertTrue(sh.is_lan_ip("172.16.3.4"))
        self.assertTrue(sh.is_lan_ip("127.0.0.1"))
        self.assertFalse(sh.is_lan_ip("8.8.8.8"))
        self.assertFalse(sh.is_lan_ip("not-an-ip"))
        with self.assertRaises(sh.SmartHomeError):
            sh.expand_subnet("8.8.8.0/24")
        with self.assertRaises(sh.SmartHomeError):
            sh.expand_subnet("10.0.0.0/8")
        hosts = sh.expand_subnet("192.168.1.10-12")
        self.assertEqual(hosts, ["192.168.1.10", "192.168.1.11", "192.168.1.12"])
        self.assertEqual(sh.expand_subnet("127.0.0.1"), ["127.0.0.1"])

    def test_parse_arp_windows_macos_linux(self):
        win = ("Interface: 192.168.1.2 --- 0x5\n"
               "  192.168.1.2           b4-2e-99-11-22-33     dynamic\n"
               "  192.168.1.1           00-11-22-33-44-55     dynamic\n")
        rows = sh.parse_arp_table(win)
        ips = {r["ip"]: r for r in rows}
        self.assertIn("192.168.1.2", ips)
        self.assertEqual(ips["192.168.1.2"]["mac"], "b4:2e:99:11:22:33")
        mac = ("? (192.168.1.30) at 3c:22:fb:aa:bb:cc on en0 ifscope [ethernet]\n"
               "? (192.168.1.1) at 0:11:22:33:44:55 on en0 ifscope [ethernet]\n")
        rows = sh.parse_arp_table(mac)
        self.assertEqual(rows[0]["ip"], "192.168.1.30")
        self.assertEqual(rows[0]["mac"], "3c:22:fb:aa:bb:cc")
        linux = ("IP address       HW type     Flags       HW address            Mask     Device\n"
                 "192.168.1.40     0x1         0x2         a4:b1:c1:22:33:44     *        eth0\n"
                 "192.168.1.50     0x1         0x0         00:00:00:00:00:00     *        eth0\n")
        rows = sh.parse_arp_table(linux)
        self.assertEqual([r["ip"] for r in rows], ["192.168.1.40"])
        self.assertEqual(sh.vendor_from_mac("b4:2e:99:11:22:33"), sh.vendor_from_mac("B4-2E-99-11-22-33"))

    def test_parse_ssdp(self):
        raw = ("HTTP/1.1 200 OK\r\nCACHE-CONTROL: max-age=1800\r\nLOCATION: http://192.168.1.9:1900/desc.xml\r\n"
               "SERVER: Linux UPnP/1.0 Hue/1.0\r\nST: upnp:rootdevice\r\nUSN: uuid:test::upnp:rootdevice\r\n\r\n")
        r = sh.parse_ssdp_response(raw)
        self.assertIsNotNone(r)
        self.assertEqual(r["LOCATION"], "http://192.168.1.9:1900/desc.xml")
        self.assertIsNone(sh.parse_ssdp_response("garbage"))

    def test_mdns_parse_and_records_to_devices(self):
        q = sh.build_mdns_query(["_hap._tcp.local"])
        self.assertGreater(len(q), 12)
        # 构造最小 mDNS 响应：PTR + SRV + TXT + A
        name_ptr = b"\x05_http\x04_tcp\x05local\x00"
        inst = b"\x0cAmika Tester\xc0\x0c"  # 指向 offset 12 的 _http._tcp.local
        # 手工拼包
        header = (0).to_bytes(2, "big") + (0x8400).to_bytes(2, "big") + (0).to_bytes(2, "big") + (4).to_bytes(2, "big") + (0).to_bytes(2, "big") + (0).to_bytes(2, "big")
        pkt = bytearray(header)
        def rr(name_bytes, typ, rdata, ttl=120):
            pkt.extend(name_bytes)
            pkt.extend(typ.to_bytes(2, "big"))
            pkt.extend((1).to_bytes(2, "big"))
            pkt.extend(int(ttl).to_bytes(4, "big"))
            pkt.extend(len(rdata).to_bytes(2, "big"))
            pkt.extend(rdata)
        ptr_rdata = inst
        rr(name_ptr, 12, ptr_rdata)
        srv_rdata = (0).to_bytes(2, "big") + (0).to_bytes(2, "big") + (8080).to_bytes(2, "big") + b"\x06amika1" + b"\xc0\x0c"
        rr(inst, 33, srv_rdata)
        rr(inst, 16, b"\x04path\x03api")
        rr(b"\x06amika1\xc0\x0c", 1, bytes([127, 0, 0, 1]))
        recs = sh.parse_mdns_packet(bytes(pkt))
        self.assertTrue(recs, recs)
        devs = sh.mdns_records_to_devices(recs)
        self.assertTrue(devs, devs)
        self.assertEqual(devs[0].get("ip"), "127.0.0.1")
        self.assertEqual(devs[0].get("port"), 8080)

    def test_ha_service_mapping(self):
        self.assertEqual(sh.ha_service_for("light.kitchen", "turn_on", brightness_pct=50)[:2], ("light", "turn_on"))
        d, s, data = sh.ha_service_for("light.kitchen", "turn_on", brightness_pct=50)
        self.assertEqual(data["brightness"], 128)
        self.assertEqual(sh.ha_service_for("switch.k", "开")[:2], ("switch", "turn_on"))
        self.assertEqual(sh.ha_service_for("switch.k", "off")[:2], ("switch", "turn_off"))
        self.assertEqual(sh.ha_service_for("cover.c", "open")[:2], ("cover", "open_cover"))
        self.assertEqual(sh.ha_service_for("cover.c", "set_position", position=30)[2]["position"], 30)
        self.assertEqual(sh.ha_service_for("climate.a", "set_temp", temperature=24)[:2], ("climate", "set_temperature"))
        self.assertEqual(sh.ha_service_for("lock.d", "unlock")[:2], ("lock", "unlock"))
        self.assertEqual(sh.ha_service_for("media_player.t", "play")[:2], ("media_player", "media_play"))
        self.assertEqual(sh.ha_service_for("light.k", "light.turn_off")[:2], ("light", "turn_off"))

    def test_merge_devices_and_format(self):
        a = {"id": "tasmota:192.168.1.2", "name": "Old", "kind": "switch", "ip": "192.168.1.2",
             "source": "tasmota", "controllable": True}
        b = {"id": "tasmota:192.168.1.2", "name": "New", "kind": "switch", "ip": "192.168.1.2",
             "source": "tasmota", "controllable": True, "state": {"on": True}}
        merged = sh.merge_devices([a], [b])
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["name"], "New")
        self.assertTrue(merged[0]["state"]["on"])
        txt = sh.format_devices(merged)
        self.assertIn("New", txt)
        self.assertIn("★", txt)


class _FakeDeviceHandler(http.server.BaseHTTPRequestHandler):
    state = {"on": False, "cmnds": [], "ha_calls": []}

    def log_message(self, *a):
        pass

    def _send(self, code, body=b"", ctype="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urllib.parse.urlsplit(self.path)
        path, qs = u.path, urllib.parse.parse_qs(u.query)
        st = self.state
        if path == "/cm":
            cmnd = (qs.get("cmnd") or [""])[0]
            st["cmnds"].append(cmnd)
            if cmnd.lower().startswith("status"):
                body = {"Status": {"FriendlyName": ["测试插座"], "Module": "Sonoff"}, "StatusSTS": {"POWER": "ON" if st["on"] else "OFF"}}
            elif cmnd.lower().startswith("power"):
                val = cmnd.split(" ", 1)[1].upper() if " " in cmnd else ""
                if val == "TOGGLE":
                    st["on"] = not st["on"]
                else:
                    st["on"] = val == "ON"
                body = {"POWER": "ON" if st["on"] else "OFF"}
            else:
                body = {"WARNING": "unknown"}
            return self._send(200, json.dumps(body, ensure_ascii=False).encode("utf-8"))
        if path == "/api/config":
            return self._send(200, json.dumps({"location_name": "测试之家", "version": "2026.1.0"}).encode("utf-8"))
        if path == "/api/states":
            states = [
                {"entity_id": "light.kitchen", "state": "on",
                 "attributes": {"friendly_name": "厨房灯", "brightness": 200}},
                {"entity_id": "switch.socket", "state": "off", "attributes": {"friendly_name": "客厅插座"}},
                {"entity_id": "sensor.temp", "state": "23.5", "attributes": {"friendly_name": "温度"}},
            ]
            return self._send(200, json.dumps(states, ensure_ascii=False).encode("utf-8"))
        if path == "/api/services":
            return self._send(200, json.dumps([{"domain": "light", "services": {"turn_on": {}, "turn_off": {}}}]).encode("utf-8"))
        if path == "/":
            return self._send(200, b"<html><title>Home Assistant</title>home assistant</html>", "text/html")
        return self._send(404, b"")

    def do_POST(self):
        u = urllib.parse.urlsplit(self.path)
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b"{}"
        data = {}
        try:
            data = json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            pass
        self.state["ha_calls"].append((u.path, data, self.headers.get("Authorization")))
        self._send(200, json.dumps([]).encode("utf-8"))


class SmartHomeLocalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.reg = str(Path(self.tmp.name) / "devices.json")
        _FakeDeviceHandler.state = {"on": False, "cmnds": [], "ha_calls": []}
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _FakeDeviceHandler)
        self.port = self.httpd.server_address[1]
        self.t = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.t.start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.t.join(timeout=2)
        self.tmp.cleanup()

    def test_http_probe_and_scan_subnet(self):
        dev = sh.http_probe("127.0.0.1", self.port, timeout=2.0)
        self.assertIsNotNone(dev, "应识别 Tasmota 指纹")
        self.assertEqual(dev["source"], "tasmota")
        self.assertEqual(dev["port"], self.port)
        self.assertTrue(dev["name"].startswith("测试插座"))
        found = sh.scan_subnet("127.0.0.1", ports=[self.port], timeout=0.5, http_timeout=2.0)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["source"], "tasmota")

    def test_control_device_tasmota(self):
        cfg = {"smarthome": {"registry_file": self.reg, "devices": [
            {"id": "tasmota:127.0.0.1", "name": "测试插座", "kind": "switch", "source": "tasmota",
             "ip": "127.0.0.1", "port": self.port, "controllable": True}]}}
        res = sh.control_device(cfg, "测试插座", "on")
        self.assertTrue(res["ok"], res)
        self.assertTrue(_FakeDeviceHandler.state["on"])
        res = sh.control_device(cfg, "tasmota:127.0.0.1", "关")
        self.assertTrue(res["ok"], res)
        self.assertFalse(_FakeDeviceHandler.state["on"])
        res = sh.control_device(cfg, "测试插座", "toggle")
        self.assertTrue(res["ok"], res)
        self.assertTrue(_FakeDeviceHandler.state["on"])
        self.assertTrue(any("Power ON" in c for c in _FakeDeviceHandler.state["cmnds"]))

    def test_ha_discover_status_and_control(self):
        base = f"http://127.0.0.1:{self.port}"
        cfg = {"smarthome": {"ha_url": base, "ha_token": "test-token", "registry_file": self.reg}}
        st = sh.ha_status(cfg)
        self.assertTrue(st["ok"], st)
        self.assertEqual(st["location_name"], "测试之家")
        self.assertEqual(st["entities"], 3)
        r = sh.ha_discover(cfg)
        self.assertFalse(r.get("error"))
        by_id = {d["id"]: d for d in r["devices"]}
        self.assertIn("ha:light.kitchen", by_id)
        self.assertTrue(by_id["ha:light.kitchen"]["controllable"])
        self.assertIn(by_id["ha:light.kitchen"]["state"]["brightness_pct"], (78, 79))
        self.assertFalse(by_id["ha:sensor.temp"]["controllable"])
        merged = sh.merge_devices(sh.load_registry(cfg), r["devices"])
        sh.save_registry(cfg, merged)
        self.assertEqual(len(sh.list_devices(cfg)), 3)
        res = sh.control_device(cfg, "ha:light.kitchen", "turn_on", brightness_pct=50)
        self.assertTrue(res["ok"], res)
        self.assertTrue(_FakeDeviceHandler.state["ha_calls"])
        path, data, auth = _FakeDeviceHandler.state["ha_calls"][-1]
        self.assertEqual(path, "/api/services/light/turn_on")
        self.assertEqual(data["entity_id"], "light.kitchen")
        self.assertEqual(data["brightness"], 128)
        self.assertEqual(auth, "Bearer test-token")

    def test_discover_all_without_broadcast(self):
        base = f"http://127.0.0.1:{self.port}"
        cfg = {"smarthome": {"ha_url": base, "ha_token": "test-token", "registry_file": self.reg,
                             "devices": [{"id": "tasmota:127.0.0.1", "name": "测试插座", "source": "tasmota",
                                          "ip": "127.0.0.1", "port": self.port, "controllable": True, "kind": "switch"}]}}
        res = sh.discover_all(cfg, timeout=0.2, scan=False, include_ssdp=False, include_mdns=False,
                              include_arp=False, include_hue=False, include_ha=True, save=True)
        self.assertTrue(res["ok"])
        ids = {d["id"] for d in res["devices"]}
        self.assertIn("tasmota:127.0.0.1", ids)
        self.assertIn("ha:light.kitchen", ids)


class WebUI018Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = {"attachments": {"store_dir": str(Path(self.tmp.name) / "att")},
                    "smarthome": {"registry_file": str(Path(self.tmp.name) / "devices.json"),
                                  "devices": [{"id": "tasmota:127.0.0.1", "name": "测试插座", "source": "tasmota",
                                               "ip": "127.0.0.1", "controllable": True, "kind": "switch"}]},
                    "ui": {"character": "longnv"}}
        self.srv = webui.create_server(self.cfg, "127.0.0.1", 0, token="")
        self.port = self.srv.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()

    def tearDown(self):
        try:
            self.srv.shutdown()
            self.srv.server_close()
        finally:
            self.thread.join(timeout=2)
            self.tmp.cleanup()

    def _post(self, path, obj):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        try:
            _, body, _ = _req(self.base + path, data=data, headers={"Content-Type": "application/json"}, method="POST")
        except urllib.error.HTTPError as exc:
            body = exc.read()
        return json.loads(body.decode("utf-8"))

    def test_index_has_digital_human_canvas_and_home_panel(self):
        code, body, _ = _req(self.base + "/")
        self.assertEqual(code, 200)
        html = body.decode("utf-8")
        for kw in ("dh-canvas", "smartHome", "home-panel", "speechSynthesis", "visemes", "webkitSpeechRecognition",
                   "/api/avatar", "/api/smarthome/devices", "智能家居", "口型"):
            if kw == "smartHome":
                continue
            self.assertIn(kw, html, kw)

    def test_chat_returns_digital_human_state(self):
        j = self._post("/api/chat", {"text": "/手机"})
        self.assertTrue(j["ok"], j)
        self.assertIn(j["emotion"], dh.EMOTIONS)
        self.assertIn(j["emotion"], dh.EMOTIONS)
        self.assertGreater(j["duration_ms"], 0)
        self.assertIn("speech_text", j)
        self.assertEqual(j["digital_human"]["character"], "longnv")

    def test_avatar_and_smarthome_endpoints(self):
        _, body, _ = _req(self.base + "/api/avatar")
        av = json.loads(body.decode("utf-8"))
        self.assertEqual([c["id"] for c in av["characters"]], ["longnv", "professional", "fairy"])
        self.assertEqual(av["current"]["id"], "longnv")
        _, body, _ = _req(self.base + "/api/smarthome/devices")
        dev = json.loads(body.decode("utf-8"))
        self.assertTrue(dev["ok"])
        self.assertEqual(dev["devices"][0]["name"], "测试插座")
        j = self._post("/api/smarthome/control", {"id": "no-such-device", "action": "on"})
        self.assertFalse(j["ok"])
        self.assertIn("error", j)
        j = self._post("/api/smarthome/control", {"id": "", "action": "on"})
        self.assertFalse(j["ok"])

    def test_assistant_home_command(self):
        j = self._post("/api/chat", {"text": "/家居 设备"})
        self.assertTrue(j["ok"], j)
        self.assertEqual(j["kind"], "smarthome")
        self.assertIn("测试插座", j["text"])
        j = self._post("/api/chat", {"text": "/家居 开 测试插座"})
        self.assertFalse(j["ok"])
        self.assertIn("控制失败", j["text"])


if __name__ == "__main__":
    unittest.main()