"""Microsoft Copilot 自研直连引擎（copilot_direct）单元测试。

覆盖：消息压平、令牌解析/刷新、设备码登录流程、SignalR 协议解析、WebSocket 握手与收发、
后端 chat / stream_chat / 令牌过期自动续期重试、状态与退出登录、路由与设置表单集成。
"""
import base64
import json
import os
import socket
import struct
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from amika_ng.backends import copilot_direct as cd
from amika_ng.backends import copilot_edge as ce
from amika_ng.backends.base import BackendError, BackendUnavailable
from amika_ng.backends.copilot_direct import (
    CopilotAuthRequired,
    CopilotDirectBackend,
    DirectWebSocket,
    TurnParser,
    WsClosed,
    WsError,
    build_chat_url,
    chat_frame,
    encode_record,
    flatten_messages,
    parse_token_response,
)


def make_jwt(payload: dict) -> str:
    head = base64.urlsafe_b64encode(json.dumps({"alg": "none", "typ": "JWT"}).encode()).rstrip(b"=").decode()
    body = base64.urlsafe_b64encode(json.dumps(payload).encode()).rstrip(b"=").decode()
    return f"{head}.{body}.sig"


def save_valid_token(root, **overrides) -> dict:
    now = time.time()
    token = {
        "access_token": "tok-1",
        "refresh_token": "ref-1",
        "oid": "oid-12345678",
        "account": "user@outlook.com",
        "client_id": cd.CLIENT_ID,
        "expires_at": now + 3600,
        "saved_at": now,
    }
    token.update(overrides)
    cd.save_token(root, token)
    return token


class FakeWebSocket:
    """测试用 WebSocket：记录发出的文本帧，按队列返回服务端帧。"""

    def __init__(self, frames=None):
        self.frames = list(frames or [])
        self.sent: list[str] = []
        self.closed = False
        self.url = ""

    def send_text(self, text: str) -> None:
        self.sent.append(text)

    def recv_text(self, timeout=None):
        if not self.frames:
            raise WsClosed("closed")
        item = self.frames.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item

    def close(self) -> None:
        self.closed = True


def make_ws_factory(steps):
    """steps 里的元素：FakeWebSocket 实例 → 返回它；Exception/类 → 抛出。"""
    it = iter(list(steps))
    calls = []

    def factory(url):
        calls.append(url)
        step = next(it)
        if isinstance(step, BaseException):
            raise step
        if isinstance(step, type) and issubclass(step, BaseException):
            raise step(f"status 401")
        step.url = url
        return step

    factory.calls = calls
    return factory


class FlattenTests(unittest.TestCase):
    def test_single_user_passthrough(self):
        self.assertEqual(flatten_messages([{"role": "user", "content": "你好"}]), "你好")

    def test_system_prefixed(self):
        out = flatten_messages([{"role": "system", "content": "只答中文"}, {"role": "user", "content": "hi"}])
        self.assertIn("只答中文", out)
        self.assertIn("hi", out)

    def test_multi_turn_transcript(self):
        out = flatten_messages([
            {"role": "user", "content": "第一问"},
            {"role": "assistant", "content": "第一答"},
            {"role": "user", "content": "第二问"},
        ])
        self.assertIn("【对话历史】", out)
        self.assertIn("助手：第一答", out)
        self.assertIn("【当前用户消息】", out)
        self.assertIn("第二问", out)

    def test_list_content_and_truncate(self):
        msg = [{"role": "user", "content": [{"type": "text", "text": "a" * 50}, {"type": "text", "text": "b" * 50}]}]
        out = flatten_messages(msg, max_chars=10)
        self.assertIn("内容过长已截断", out)


def b64url_json(obj: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(obj).encode()).rstrip(b"=").decode()


class TokenTests(unittest.TestCase):
    def test_parse_token_response_with_id_token(self):
        body = {
            "access_token": "at-1",
            "refresh_token": "rt-1",
            "expires_in": 3600,
            "id_token": make_jwt({"oid": "oid-abc", "preferred_username": "me@outlook.com"}),
        }
        tok = parse_token_response(body)
        self.assertEqual(tok["access_token"], "at-1")
        self.assertEqual(tok["refresh_token"], "rt-1")
        self.assertEqual(tok["oid"], "oid-abc")
        self.assertEqual(tok["account"], "me@outlook.com")
        self.assertAlmostEqual(tok["expires_at"], time.time() + 3600, delta=5)
        self.assertIsNone(parse_token_response({"error": "x"}))

    def test_parse_token_response_with_client_info(self):
        body = {
            "access_token": make_jwt({"preferred_username": "ci@outlook.com"}),
            "refresh_token": "rt",
            "client_info": b64url_json({"uid": "oid-from-ci", "utid": "tid"}),
        }
        tok = parse_token_response(body)
        self.assertEqual(tok["oid"], "oid-from-ci")
        tok2 = parse_token_response({"access_token": "opaque.access.sig"}, fallback_account="fb@outlook.com")
        self.assertEqual(tok2["account"], "fb@outlook.com")

    def test_save_load_and_valid_token_short_circuit(self):
        with tempfile.TemporaryDirectory() as tmp:
            save_valid_token(tmp)
            tok = cd.load_token(tmp)
            self.assertEqual(tok["oid"], "oid-12345678")
            with mock.patch.object(cd, "_http_post_form") as http:
                got = cd.ensure_access_token(tmp, {"providers": [{"name": "copilot"}]})
                self.assertEqual(got["access_token"], "tok-1")
                http.assert_not_called()

    def test_expired_token_refreshes_and_persists(self):
        with tempfile.TemporaryDirectory() as tmp:
            save_valid_token(tmp, expires_at=time.time() - 10)
            resp = {"access_token": "at-new", "refresh_token": "rt-new", "expires_in": 3600,
                    "id_token": make_jwt({"oid": "oid-12345678", "preferred_username": "user@outlook.com"})}
            with mock.patch.object(cd, "_http_post_form", return_value=(200, resp)) as http:
                got = cd.ensure_access_token(tmp, {"providers": [{"name": "copilot"}]})
                http.assert_called_once()
                url, data = http.call_args[0]
                self.assertEqual(url, cd.TOKEN_URL)
                self.assertEqual(data["grant_type"], "refresh_token")
                self.assertEqual(data["refresh_token"], "ref-1")
                self.assertEqual(data["client_id"], cd.CLIENT_ID)
            self.assertEqual(got["access_token"], "at-new")
            self.assertEqual(cd.load_token(tmp)["access_token"], "at-new")
            self.assertEqual(cd.load_token(tmp)["refresh_token"], "rt-new")

    def test_refresh_failure_raises_auth_required(self):
        with tempfile.TemporaryDirectory() as tmp:
            save_valid_token(tmp, expires_at=time.time() - 10)
            with mock.patch.object(cd, "_http_post_form", return_value=(400, {"error": "invalid_grant"})):
                with self.assertRaises(CopilotAuthRequired) as ctx:
                    cd.ensure_access_token(tmp, None)
            self.assertIn("登录此微软帐号", str(ctx.exception))

    def test_no_token_raises_auth_required(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(BackendUnavailable):
                cd.ensure_access_token(tmp, None)


class DeviceLoginTests(unittest.TestCase):
    DEVICE_RESP = {
        "device_code": "dc-1", "user_code": "ABCD-EFGH", "verification_uri": "https://www.microsoft.com/link",
        "expires_in": 900, "interval": 5, "message": "go to link",
    }

    def test_start_device_login_writes_pending(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(cd, "_http_post_form", return_value=(200, self.DEVICE_RESP)) as http:
                res = cd.start_device_login(tmp, None, account="a@outlook.com")
                http.assert_called_once_with(cd.DEVICECODE_URL, {"client_id": cd.CLIENT_ID, "scope": cd.CHAT_SCOPE})
            self.assertTrue(res["ok"])
            self.assertEqual(res["user_code"], "ABCD-EFGH")
            self.assertEqual(res["verification_uri"], "https://www.microsoft.com/link")
            self.assertEqual(res["state"], "signing_in")
            self.assertGreaterEqual(res["interval"], 5)
            st = cd.copilot_status(tmp, None)
            self.assertTrue(st["pending_login"])
            self.assertEqual(st["state"], "signing_in")
            self.assertIn("ABCD-EFGH", st["state_label"])
            self.assertFalse(st["logged_in"])

    def test_start_device_login_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(cd, "_http_post_form", return_value=(401, {"error_description": "bad client"})):
                res = cd.start_device_login(tmp, None)
            self.assertFalse(res["ok"])
            self.assertIn("bad client", res["error"])

    def test_poll_pending_then_ready(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(cd, "_http_post_form", return_value=(200, self.DEVICE_RESP)):
                cd.start_device_login(tmp, None, account="a@outlook.com")
            with mock.patch.object(cd, "_http_post_form", return_value=(400, {"error": "authorization_pending"})):
                out = cd.poll_device_login(tmp, None)
            self.assertEqual(out["state"], "signing_in")
            self.assertTrue(out["ok"])
            token_body = {"access_token": "at", "refresh_token": "rt", "expires_in": 3600,
                          "id_token": make_jwt({"oid": "oid-9", "preferred_username": "a@outlook.com"})}
            with mock.patch.object(cd, "_http_post_form", return_value=(200, token_body)) as http:
                out = cd.poll_device_login(tmp, None)
                _, data = http.call_args[0]
                self.assertEqual(data["grant_type"], "urn:ietf:params:oauth:grant-type:device_code")
                self.assertEqual(data["device_code"], "dc-1")
            self.assertEqual(out["state"], "ready")
            self.assertEqual(out["account"], "a@outlook.com")
            tok = cd.load_token(tmp)
            self.assertEqual((tok["access_token"], tok["oid"], tok["client_id"]), ("at", "oid-9", cd.CLIENT_ID))
            self.assertFalse((cd._device_path(cd.Path(tmp))).exists())
            st = cd.copilot_status(tmp, None)
            self.assertTrue(st["logged_in"])
            self.assertEqual(st["state"], "ready")
            self.assertTrue(st["has_refresh_token"])

    def test_poll_expired_and_declined(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(cd, "_http_post_form", return_value=(200, self.DEVICE_RESP)):
                cd.start_device_login(tmp, None)
            with mock.patch.object(cd, "_http_post_form", return_value=(400, {"error": "expired_token"})):
                out = cd.poll_device_login(tmp, None)
            self.assertFalse(out["ok"])
            self.assertEqual(out["state"], "expired")
            with mock.patch.object(cd, "_http_post_form", return_value=(200, self.DEVICE_RESP)):
                cd.start_device_login(tmp, None)
            with mock.patch.object(cd, "_http_post_form", return_value=(400, {"error": "authorization_declined"})):
                out = cd.poll_device_login(tmp, None)
            self.assertEqual(out["state"], "declined")

    def test_open_login_window_wait_ready(self):
        with tempfile.TemporaryDirectory() as tmp:
            token_body = {"access_token": "at", "refresh_token": "rt", "expires_in": 3600,
                          "id_token": make_jwt({"oid": "oid-9", "preferred_username": "a@outlook.com"})}
            seq = [(200, self.DEVICE_RESP), (400, {"error": "authorization_pending"}), (200, token_body)]

            def fake_post(url, data, **kw):
                return seq.pop(0)

            with mock.patch.object(cd, "_http_post_form", side_effect=fake_post), \
                    mock.patch.object(cd.time, "sleep"):
                res = cd.open_login_window(tmp, None, wait_ready_s=20)
            self.assertEqual(res["state"], "ready")
            self.assertIsNone(res.get("error"))


class TurnParserTests(unittest.TestCase):
    def test_deltas_and_snapshot_no_duplicate(self):
        p = TurnParser()
        d1 = p.feed({"type": 1, "target": "update", "arguments": [{"writeAtCursor": "你"}]})
        d2 = p.feed({"type": 1, "target": "update", "arguments": [{"writeAtCursor": "好"}]})
        self.assertEqual(d1 + d2, ["你", "好"])
        snap = {"author": "bot", "text": "你好，世界", "messageType": "Chat"}
        d3 = p.feed({"type": 1, "target": "update", "arguments": [{"messages": [snap]}]})
        self.assertEqual(d3, ["，世界"])
        # 重复快照不再输出
        self.assertEqual(p.feed({"type": 1, "target": "update", "arguments": [{"messages": [snap]}]}), [])
        self.assertEqual(p.text, "你好，世界")

    def test_early_progress_ignored(self):
        p = TurnParser()
        snap = {"author": "bot", "text": "Hang on a sec…", "messageType": "Chat", "contentOrigin": "EarlyProgress"}
        self.assertEqual(p.feed({"type": 1, "target": "update", "arguments": [{"messages": [snap]}]}), [])
        self.assertEqual(p.text, "")

    def test_first_update_opening_text_then_snapshot(self):
        p = TurnParser()
        snap = {"author": "bot", "text": "开头", "messageType": "Chat"}
        chunks = p.feed({"type": 1, "target": "update", "arguments": [{"messages": [snap]}]})
        self.assertEqual(chunks, ["开头"])
        chunks = p.feed({"type": 2, "item": {"conversationId": "conv-1", "result": {"value": "Success"},
                                             "messages": [snap, {"author": "user", "text": "问题"}]}})
        self.assertEqual(chunks, [])
        self.assertEqual(p.conversation_id, "conv-1")
        self.assertIsNone(p.error)

    def test_type2_error_and_type3_done(self):
        p = TurnParser()
        p.feed({"type": 2, "item": {"result": {"value": "Unauthorized", "message": "token expired"}}})
        self.assertEqual(p.error, "token expired")
        p2 = TurnParser()
        p2.feed({"type": 3, "invocationId": "0"})
        self.assertTrue(p2.done)
        p3 = TurnParser()
        p3.feed({"type": 3, "error": "boom"})
        self.assertEqual((p3.error, p3.done), ("boom", True))
        p4 = TurnParser()
        p4.feed({"type": 7, "error": "server closed"})
        self.assertEqual((p4.error, p4.done), ("server closed", True))


class FrameTests(unittest.TestCase):
    def test_chat_frame_structure(self):
        frame = chat_frame("你好", "req-1", "sess-1", True)
        self.assertEqual(frame["type"], 4)
        self.assertEqual(frame["target"], "chat")
        self.assertEqual(frame["invocationId"], "0")
        arg = frame["arguments"][0]
        self.assertEqual(arg["message"]["text"], "你好")
        self.assertEqual(arg["message"]["messageType"], "Chat")
        self.assertEqual(arg["sessionId"], "sess-1")
        self.assertEqual(arg["requestId"], "req-1")
        self.assertTrue(arg["isStartOfSession"])
        self.assertEqual(arg["clientInfo"]["clientPlatform"], "copilotcom-web")
        self.assertGreater(len(arg["optionsSets"]), 10)

    def test_encode_record_and_url(self):
        self.assertTrue(encode_record({"a": 1}).endswith("\x1e"))
        url = build_chat_url("tok+1/2", "oid-9", "conv-1", "req-1", "sess-1")
        self.assertTrue(url.startswith("wss://substrate.office.com/m365Copilot/Chathub/oid-9@84df9e7f-"))
        self.assertIn("ConversationId=conv-1", url)
        self.assertIn("access_token=tok", url)
        self.assertIn("scenario=OfficeWebFreeConsumerCopilot", url)


class WebSocketTests(unittest.TestCase):
    """用本地回环服务器验证 DirectWebSocket 的握手、掩码文本帧、服务端 ping 应答、分片大帧与 401 报错。"""

    def test_handshake_echo_ping_and_long_frames(self):
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        port = server.getsockname()[1]
        received = {}

        def send_frame(conn, opcode, payload):
            header = bytearray([0x80 | opcode])
            n = len(payload)
            if n < 126:
                header.append(n)
            elif n <= 0xFFFF:
                header.append(126)
                header.extend(struct.pack(">H", n))
            else:
                header.append(127)
                header.extend(struct.pack(">Q", n))
            conn.sendall(bytes(header) + payload)

        def read_frame(conn):
            hdr = conn.recv(2)
            b1 = hdr[1]
            ln = b1 & 0x7F
            if ln == 126:
                ln = struct.unpack(">H", conn.recv(2))[0]
            elif ln == 127:
                ln = struct.unpack(">Q", conn.recv(8))[0]
            mask = conn.recv(4) if b1 & 0x80 else None
            data = b""
            while len(data) < ln:
                data += conn.recv(ln - len(data))
            if mask:
                data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
            return opcode_of(hdr[0]), b1 & 0x80, data

        def opcode_of(first):
            return first & 0x0F

        def serve():
            conn, _ = server.accept()
            req = b""
            while b"\r\n\r\n" not in req:
                req += conn.recv(4096)
            received["req"] = req
            key = ""
            for line in req.decode("latin1").split("\r\n"):
                if line.lower().startswith("sec-websocket-key:"):
                    key = line.split(":", 1)[1].strip()
            import hashlib
            accept = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
            conn.sendall(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                          f"Sec-WebSocket-Accept: {accept}\r\n\r\n").encode())
            op1, masked1, data1 = read_frame(conn)
            received["first"] = (op1, masked1, data1)
            send_frame(conn, 0x1, "回显:".encode() + data1)
            send_frame(conn, 0x9, b"pp")  # 服务端 ping → 客户端要回 pong
            op2, masked2, data2 = read_frame(conn)
            received["pong"] = (op2, data2)
            big = "x" * 70000
            send_frame(conn, 0x1, big.encode())
            try:
                conn.recv(1024)
            except Exception:
                pass
            conn.close()
            server.close()

        th = threading.Thread(target=serve, daemon=True)
        th.start()
        ws = DirectWebSocket(f"ws://127.0.0.1:{port}/m365Copilot/Chathub/oid@tenant?access_token=t", timeout=10)
        ws.send_text("你好")
        msg = ws.recv_text(timeout=5)
        self.assertEqual(msg, "回显:你好")
        self.assertEqual(received["first"][0], 0x1)
        self.assertTrue(received["first"][1])  # 客户端帧必须带掩码
        big = ws.recv_text(timeout=5)  # 读取大帧前会先处理缓冲里的服务端 ping 并回 pong
        self.assertEqual(received["pong"][0], 0xA)
        self.assertEqual(received["pong"][1], b"pp")
        self.assertEqual(len(big), 70000)
        ws.close()
        th.join(timeout=3)
        req_text = received["req"].decode("latin1")
        self.assertIn("Origin: https://copilot.com", req_text)

    def test_handshake_non_101_raises_with_status(self):
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        port = server.getsockname()[1]

        def serve():
            conn, _ = server.accept()
            conn.recv(4096)
            conn.sendall(b"HTTP/1.1 401 Unauthorized\r\nContent-Length: 0\r\n\r\n")
            conn.close()
            server.close()

        th = threading.Thread(target=serve, daemon=True)
        th.start()
        with self.assertRaises(WsError) as ctx:
            DirectWebSocket(f"ws://127.0.0.1:{port}/x", timeout=5)
        self.assertEqual(ctx.exception.status, 401)
        th.join(timeout=3)


class BackendChatTests(unittest.TestCase):
    def test_chat_success_and_prompt_flattened(self):
        with tempfile.TemporaryDirectory() as tmp:
            save_valid_token(tmp)
            frames = [
                "{}\x1e",
                encode_record({"type": 1, "target": "update", "arguments": [{"writeAtCursor": "你好"}]}),
                encode_record({"type": 1, "target": "update", "arguments": [{"writeAtCursor": "，世界"}]}),
                encode_record({"type": 2, "item": {"conversationId": "c1", "result": {"value": "Success"},
                                                  "messages": [{"author": "bot", "text": "你好，世界", "messageType": "Chat"}]}}),
                encode_record({"type": 3, "invocationId": "0"}),
            ]
            ws = FakeWebSocket(frames)
            factory = make_ws_factory([ws])
            backend = CopilotDirectBackend("copilot", {"name": "copilot", "type": "copilot"}, root=tmp, ws_factory=factory)
            res = backend.chat([{"role": "system", "content": "简短回答"}, {"role": "user", "content": "打个招呼"}])
            self.assertEqual(res.content, "你好，世界")
            self.assertEqual(res.raw["transport"], "direct_ws")
            self.assertEqual(res.raw["provider"], "copilot")
            # 第一帧是 SignalR 握手，第二帧 ping，第三帧 chat 调用
            self.assertEqual(json.loads(ws.sent[0].rstrip("\x1e"))["protocol"], "json")
            self.assertEqual(json.loads(ws.sent[1].rstrip("\x1e"))["type"], 6)
            sent_chat = json.loads(ws.sent[2].rstrip("\x1e"))
            text = sent_chat["arguments"][0]["message"]["text"]
            self.assertIn("简短回答", text)
            self.assertIn("打个招呼", text)
            # URL 带上了令牌与 oid
            self.assertIn("oid-12345678@84df9e7f-", factory.calls[0])
            self.assertIn("access_token=tok-1", factory.calls[0])
            self.assertTrue(ws.closed)

    def test_stream_chat_yields_incremental_deltas(self):
        with tempfile.TemporaryDirectory() as tmp:
            save_valid_token(tmp)
            frames = [
                encode_record({"type": 1, "target": "update", "arguments": [{"writeAtCursor": "一"}]}),
                encode_record({"type": 1, "target": "update", "arguments": [{"writeAtCursor": "二"}]}),
                encode_record({"type": 1, "target": "update", "arguments": [{"writeAtCursor": "三"}]}),
                encode_record({"type": 3, "invocationId": "0"}),
            ]
            ws = FakeWebSocket(frames)
            backend = CopilotDirectBackend("copilot", {"name": "copilot"}, root=tmp, ws_factory=make_ws_factory([ws]))
            chunks = list(backend.stream_chat([{"role": "user", "content": "数数"}]))
            text = "".join(c.delta for c in chunks if not c.done)
            self.assertEqual(text, "一二三")
            self.assertTrue(chunks[-1].done)

    def test_not_logged_in_raises_quickly(self):
        with tempfile.TemporaryDirectory() as tmp:
            backend = CopilotDirectBackend("copilot", {"name": "copilot"}, root=tmp,
                                           ws_factory=make_ws_factory([]))
            t0 = time.time()
            with self.assertRaises(BackendUnavailable) as ctx:
                backend.chat([{"role": "user", "content": "hi"}])
            self.assertLess(time.time() - t0, 5)
            self.assertIn("登录此微软帐号", str(ctx.exception))

    def test_auth_expired_refreshes_and_retries(self):
        with tempfile.TemporaryDirectory() as tmp:
            save_valid_token(tmp)
            ws2 = FakeWebSocket([
                encode_record({"type": 1, "target": "update", "arguments": [{"writeAtCursor": "收到"}]}),
                encode_record({"type": 3, "invocationId": "0"}),
            ])
            factory = make_ws_factory([WsError("401", status=401), ws2])
            renewed = {"access_token": "tok-2", "refresh_token": "ref-2", "expires_in": 3600,
                       "id_token": make_jwt({"oid": "oid-12345678", "preferred_username": "user@outlook.com"})}
            with mock.patch.object(cd, "_http_post_form", return_value=(200, renewed)) as http:
                backend = CopilotDirectBackend("copilot", {"name": "copilot"}, root=tmp, ws_factory=factory)
                res = backend.chat([{"role": "user", "content": "hi"}])
            self.assertEqual(res.content, "收到")
            http.assert_called_once()
            self.assertEqual(http.call_args[0][1]["grant_type"], "refresh_token")
            self.assertIn("access_token=tok-2", factory.calls[1])
            self.assertEqual(cd.load_token(tmp)["access_token"], "tok-2")

    def test_protocol_unauthorized_without_refresh_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            save_valid_token(tmp, refresh_token="")
            frames = [encode_record({"type": 2, "item": {"result": {"value": "Unauthorized", "message": "token expired"}}})]
            ws = FakeWebSocket(frames)
            backend = CopilotDirectBackend("copilot", {"name": "copilot"}, root=tmp, ws_factory=make_ws_factory([ws]))
            with self.assertRaises(CopilotAuthRequired):
                backend.chat([{"role": "user", "content": "hi"}])

    def test_socket_timeout_raises_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            save_valid_token(tmp)
            ws = FakeWebSocket([TimeoutError("timeout")])
            backend = CopilotDirectBackend("copilot", {"name": "copilot", "idle_timeout_s": 0.2, "timeout_s": 0.4},
                                           root=tmp, ws_factory=make_ws_factory([ws]))
            with self.assertRaises(BackendUnavailable):
                backend.chat([{"role": "user", "content": "hi"}])

    def test_captcha_error_raises_backend_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            save_valid_token(tmp)
            frames = [encode_record({"type": 2, "item": {"result": {"value": "ChallengeRequired", "message": "captcha required"}}})]
            ws = FakeWebSocket(frames)
            backend = CopilotDirectBackend("copilot", {"name": "copilot"}, root=tmp, ws_factory=make_ws_factory([ws]))
            with self.assertRaises(BackendUnavailable) as ctx:
                backend.chat([{"role": "user", "content": "hi"}])
            self.assertIn("人工验证", str(ctx.exception))


class StateTests(unittest.TestCase):
    def test_status_without_login(self):
        with tempfile.TemporaryDirectory() as tmp:
            info = cd.copilot_status(tmp, None)
            self.assertFalse(info["logged_in"])
            self.assertEqual(info["state"], "need_login")
            self.assertEqual(info["transport"], "direct_ws")
            self.assertEqual(info["login_mode"], "device_code")
            self.assertFalse(info["browser_running"])

    def test_sign_out_removes_token_and_pending(self):
        with tempfile.TemporaryDirectory() as tmp:
            save_valid_token(tmp)
            cd.start_device_login(tmp, None) if False else None
            (cd.Path(tmp) / cd.DEVICE_REL).parent.mkdir(parents=True, exist_ok=True)
            (cd.Path(tmp) / cd.DEVICE_REL).write_text(json.dumps({"device_code": "x", "expires_at": time.time() + 100}), encoding="utf-8")
            legacy = cd.Path(tmp) / cd.LEGACY_PROFILE_REL
            legacy.mkdir(parents=True, exist_ok=True)
            (legacy / "cookie").write_text("x", encoding="utf-8")
            res = ce.copilot_sign_out(tmp, None)
            self.assertTrue(res["ok"])
            self.assertTrue(res["signed_out"])
            self.assertFalse(cd._token_path(cd.Path(tmp)).exists())
            self.assertFalse((cd.Path(tmp) / cd.DEVICE_REL).exists())
            self.assertFalse(legacy.exists())
            self.assertEqual(cd.copilot_status(tmp, None)["state"], "need_login")

    def test_noop_compat_helpers(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertTrue(ce.close_browser(tmp, None)["ok"])
            self.assertFalse(ce.import_edge_login(tmp, None)["ok"])
            self.assertEqual(ce.flatten_messages([{"role": "user", "content": "x"}]), "x")

    def test_resolve_ctx_reads_provider(self):
        root, pcfg = ce._resolve_ctx(None, {"_config_path": os.path.join(tempfile.gettempdir(), "x", "config.json"),
                                            "providers": [{"name": "copilot", "type": "copilot", "url": "https://copilot.com/"}]})
        self.assertEqual(pcfg["name"], "copilot")
        self.assertEqual(root.name, "x")
        root2, pcfg2 = cd._resolve_ctx(None, {"name": "copilot", "type": "copilot"})
        self.assertEqual(pcfg2["type"], "copilot")
        self.assertTrue(str(root2))

    def test_backend_status_matches_copilot_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            backend = CopilotDirectBackend("copilot", {"name": "copilot"}, root=tmp)
            st = backend.status()
            self.assertEqual(st["type"], "copilot")
            self.assertFalse(st["logged_in"])
            save_valid_token(tmp)
            st2 = backend.status()
            self.assertTrue(st2["logged_in"])
            self.assertEqual(st2["account"], "user@outlook.com")


class IntegrationTests(unittest.TestCase):
    def test_router_creates_copilot_backend(self):
        from amika_ng.hardware import HardwareProfile
        from amika_ng.router import ProviderRouter
        hw = HardwareProfile(cpu_threads=4, ram_total_mb=8000, ram_available_mb=6000, gpus=[], npus=[])
        with tempfile.TemporaryDirectory() as tmp:
            cfg = {"_config_path": os.path.join(tmp, "config.json"), "local": {"enabled": False},
                   "providers": [{"name": "local", "type": "local_llama"},
                                 {"name": "copilot", "type": "copilot", "enabled": True,
                                  "url": "https://copilot.com/", "timeout_s": 180}]}
            router = ProviderRouter.from_config(cfg, hardware=hw)
            self.assertEqual(len(router.backends), 1)
            self.assertIsInstance(router.backends[0], CopilotDirectBackend)
            rows = router.list_models()
            self.assertEqual(rows[0]["id"], "copilot")
            self.assertEqual(rows[0]["type"], "copilot")
            self.assertTrue(router._owns(router.backends[0], "copilot"))
            router.close()

    def test_settings_form_copilot_roundtrip(self):
        from amika_ng import settings_ui
        cfg = {"providers": [{"name": "local", "type": "local_llama", "enabled": True},
                             {"name": "api", "type": "openai", "enabled": False}],
               "interpret": {"vad": {"engine": "auto"}}, "ui": {"locale": "auto", "winml_provider": "auto"}}
        form = settings_ui.form_from_config(cfg)
        self.assertEqual(form["mode"], "local")
        form.update({"mode": "copilot", "copilot_url": "https://copilot.com/", "copilot_account": "me@outlook.com"})
        settings_ui.apply_form(cfg, form)
        names = [p["name"] for p in cfg["providers"]]
        self.assertEqual(names[:3], ["local", "api", "copilot"])
        cop = cfg["providers"][2]
        self.assertEqual((cop["type"], cop["enabled"], cop["url"]), ("copilot", True, "https://copilot.com/"))
        self.assertEqual(cop["account"], "me@outlook.com")
        self.assertFalse(cfg["providers"][0]["enabled"])
        self.assertFalse(cfg["providers"][1]["enabled"])
        form_back = settings_ui.form_from_config(cfg)
        self.assertEqual(form_back["mode"], "copilot")
        self.assertEqual(form_back["copilot_account"], "me@outlook.com")
        # 切回本地
        form2 = settings_ui.form_from_config(cfg)
        form2["mode"] = "local"
        settings_ui.apply_form(cfg, form2)
        self.assertFalse(cfg["providers"][2]["enabled"])
        self.assertTrue(cfg["providers"][0]["enabled"])
        self.assertEqual(settings_ui.form_from_config(cfg)["mode"], "local")
        # 切外部 API
        form3 = settings_ui.form_from_config(cfg)
        form3.update({"mode": "api", "base_url": "https://api.example.com/v1", "api_model": "m"})
        settings_ui.apply_form(cfg, form3)
        self.assertTrue(cfg["providers"][1]["enabled"])
        self.assertFalse(cfg["providers"][0]["enabled"])
        self.assertEqual(settings_ui.form_from_config(cfg)["mode"], "api")


if __name__ == "__main__":
    unittest.main()