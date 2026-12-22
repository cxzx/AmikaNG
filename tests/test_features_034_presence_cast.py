"""0.34.0 随叫随到身体投屏测试：唤醒词、有线/无线网卡、身体帧、DLNA SOAP、收回。"""
from __future__ import annotations

import http.server
import json
import threading
import unittest
import urllib.request
from unittest import mock

from amika_ng import presence_cast as pc


class TestPresenceCast(unittest.TestCase):
    def test_voice_intents(self):
        self.assertEqual(pc.parse_voice_intent("阿米卡过来"), "summon")
        self.assertEqual(pc.parse_voice_intent("Amika 来一下"), "summon")
        self.assertEqual(pc.parse_voice_intent("龙女现身"), "summon")
        self.assertEqual(pc.parse_voice_intent("回去"), "dismiss")
        self.assertEqual(pc.parse_voice_intent("关掉投屏"), "dismiss")
        self.assertIsNone(pc.parse_voice_intent("今天天气怎么样"))

    def test_interfaces_support_wired_and_wireless(self):
        ifaces = pc.list_network_interfaces()
        self.assertTrue(ifaces)
        self.assertTrue(all(not i["ip"].startswith("127.") for i in ifaces))
        kinds = {i["kind"] for i in ifaces}
        self.assertTrue(kinds <= {"wired", "wireless", "unknown", "virtual"})
        self.assertTrue(isinstance(pc.primary_local_ip(), str))

    def test_body_png_fallback(self):
        r = pc.AvatarRenderer(160, 200, "low")
        data = r.render_png(t=1.0)
        self.assertTrue(data.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertGreater(len(data), 500)

    def test_server_health_and_body_png(self):
        srv = pc.BodyCastServer(host="127.0.0.1", port=0,
                                renderer=pc.AvatarRenderer(160, 200, "low"))
        # port=0 时系统分配端口；BodyCastServer.start 后把真实端口取回
        res = srv.start()
        port = srv._httpd.server_address[1]
        try:
            health = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5).read())
            self.assertTrue(health["ok"])
            self.assertEqual(health["service"], "amika-presence-cast")
            png = urllib.request.urlopen(f"http://127.0.0.1:{port}/body.png", timeout=5).read()
            self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        finally:
            srv.stop()
        self.assertTrue(res.get("ok"))

    def test_dlna_soap_cast_and_stop(self):
        calls = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                return

            def do_POST(self):
                n = int(self.headers.get("Content-Length", 0))
                body = self.rfile.read(n).decode("utf-8", "replace")
                calls.append((self.headers.get("SOAPACTION", ""), body))
                self.send_response(200)
                self.send_header("Content-Type", "text/xml")
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"ok")

        httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        th = threading.Thread(target=httpd.serve_forever, daemon=True)
        th.start()
        port = httpd.server_address[1]
        target = {"protocol": "dlna", "ip": "127.0.0.1",
                  "control_url": f"http://127.0.0.1:{port}/AVTransport/control",
                  "avtransport_type": "urn:schemas-upnp-org:service:AVTransport:1"}
        try:
            res = pc.dlna_cast(target, "http://192.168.1.2:8877/body.png", "image/png", "Amika")
            self.assertTrue(res["ok"])
            actions = [c[0] for c in calls]
            self.assertTrue(any("SetAVTransportURI" in a for a in actions))
            self.assertTrue(any("#Play" in a for a in actions))
            self.assertIn("http://192.168.1.2:8877/body.png", "\n".join(c[1] for c in calls))
            stop = pc.dlna_stop(target)
            self.assertTrue(stop["ok"])
            self.assertTrue(any("#Stop" in a for a in [c[0] for c in calls]))
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_summon_with_injected_target_and_dismiss(self):
        srv = pc.BodyCastServer(host="127.0.0.1", port=0, renderer=pc.AvatarRenderer(120, 160, "low"))
        svc = pc.PresenceCastService(server=srv)
        fake = {"protocol": "dlna", "name": "客厅有线电视", "ip": "127.0.0.1", "link": "wired",
                "control_url": "http://127.0.0.1:1/x", "avtransport_type": "urn:schemas-upnp-org:service:AVTransport:1"}
        with mock.patch.object(pc, "discover_casting_targets", return_value=[fake]), \
                mock.patch.object(pc, "dlna_cast", return_value={"ok": True, "protocol": "dlna"}):
            res = svc.summon(auto_video=False)
        self.assertTrue(res["ok"])
        self.assertEqual(res["target"]["name"], "客厅有线电视")
        self.assertTrue(res["session"]["active"])
        with mock.patch.object(pc, "dlna_stop", return_value={"ok": True, "protocol": "dlna"}):
            out = svc.handle_utterance("回去")
        self.assertEqual(out["intent"], "dismiss")
        self.assertFalse(out["session"]["active"])

    def test_capabilities_include_cast(self):
        from amika_ng.selfmodel.capabilities import CAPABILITY_SPECS
        names = {s["name"] for s in CAPABILITY_SPECS}
        for n in ("cast.status", "cast.discover", "cast.summon", "cast.dismiss", "cast.voice"):
            self.assertIn(n, names)
        self.assertGreaterEqual(len(names), 134)


if __name__ == "__main__":
    unittest.main()