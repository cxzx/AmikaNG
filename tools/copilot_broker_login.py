"""Copilot 直连通道的 broker 授权码（PKCE）登录工具。

为什么需要它（2026-12-26 实测结论，详见 docs/copilot_channel_recovery.md）：

* 用设备码公共客户端 d3590ed6-…（Office）能正常登录、能拿到 access_token，
  也能用 refresh_token 续期，但 **连 substrate.office.com 的 Copilot 聊天通道会被 403**；
* copilot.com 网页自身用的是 broker 客户端 4765445b-…（SPA）+ PKCE 授权码，
  只有它换来的令牌才能连上 Chathub。

所以本工具的流程是：`start` 打印一条 authorize 链接 → 在**已登录微软账号的浏览器**里
打开并同意 → 浏览器跳回 https://copilot.com/spalanding?code=… → 把那条回跳地址
（或其中的 code）交给 `finish` → 写成网关读的 token.json。

用法（在本仓库根目录）：

    python tools/copilot_broker_login.py start
    python tools/copilot_broker_login.py finish "https://copilot.com/spalanding?code=M.C5..."

默认把令牌写到网关根目录（AMIKA_ROOT，或本机 runtime/amika_cp；可用 --root 指定）。
令牌只落本地文件，不打印、不进仓库。
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import secrets
import sys
import time
import urllib.parse
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from amika_ng.backends import copilot_direct as cp  # noqa: E402

_FALLBACK_ROOT = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\runtime\amika_cp")
# 网关由 gateway_launcher 启动时会设 AMIKA_ROOT，优先用它，避免把令牌写到别的根。
DEFAULT_ROOT = Path(os.environ.get("AMIKA_ROOT") or _FALLBACK_ROOT)
STATE_FILE = Path(os.environ.get("TEMP") or "/tmp") / "amika_cp_broker_pkce.json"


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def build_authorize_url(verifier: str) -> str:
    """按 broker 客户端参数拼授权链接（PKCE S256）。"""
    challenge = _b64(hashlib.sha256(verifier.encode("ascii")).digest())
    query = {
        "client_id": cp.BROKER_CLIENT_ID,
        "response_type": "code",
        "redirect_uri": cp.BROKER_REDIRECT_URI,
        "scope": cp.CHAT_SCOPE,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "prompt": "select_account",
        "response_mode": "query",
    }
    return cp.BROKER_AUTHORITY + "/oauth2/v2.0/authorize?" + urllib.parse.urlencode(query)


def cmd_start(_args: argparse.Namespace) -> int:
    verifier = _b64(secrets.token_bytes(48))
    url = build_authorize_url(verifier)
    STATE_FILE.write_text(json.dumps({"verifier": verifier}, ensure_ascii=False), encoding="utf-8")
    print("1) 在已登录微软账号的浏览器里打开下面这条链接并同意：\n")
    print(url + "\n")
    print("2) 浏览器会跳到 https://copilot.com/spalanding?code=… ，把整条回跳地址复制下来，")
    print("   然后执行：python tools/copilot_broker_login.py finish \"<回跳地址>\"\n")
    print(f"（PKCE verifier 已暂存到 {STATE_FILE}，15 分钟内有效）")
    return 0


def extract_code(payload: str) -> str:
    """接受回跳整址或裸 code。"""
    payload = payload.strip().strip('"')
    if payload.lower().startswith("http"):
        vals = urllib.parse.parse_qs(urllib.parse.urlsplit(payload).query).get("code")
        if not vals:
            raise SystemExit("回跳地址里没有 code 参数")
        return vals[0]
    return payload


def cmd_finish(args: argparse.Namespace) -> int:
    if not STATE_FILE.exists():
        raise SystemExit(f"找不到 PKCE 状态文件 {STATE_FILE}，请先运行 start")
    verifier = json.loads(STATE_FILE.read_text(encoding="utf-8"))["verifier"]
    if args.root:
        root = Path(args.root)
    else:
        root = DEFAULT_ROOT
        if not (root / "config.json").exists():
            root = Path.cwd()
    code = extract_code(args.payload)
    status, body = cp._http_post_form(
        cp.BROKER_AUTHORITY + "/oauth2/v2.0/token",
        {
            "client_id": cp.BROKER_CLIENT_ID,
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": cp.BROKER_REDIRECT_URI,
            "code_verifier": verifier,
            "scope": cp.CHAT_SCOPE,
        },
    )
    if status != 200 or not body.get("access_token"):
        print(f"换取令牌失败：HTTP {status} {body.get('error')} {str(body.get('error_description'))[:200]}")
        return 2
    token = cp.parse_token_response(body)
    token["client_id"] = cp.BROKER_CLIENT_ID
    cp.save_token(root, token)
    remaining = int(float(token.get("expires_at") or 0) - time.time())
    print(f"已保存令牌：account={token.get('account')} 剩余 {remaining} 秒；"
          f"client_id={cp.BROKER_CLIENT_ID}（broker，聊天通道可用）")
    try:
        STATE_FILE.unlink()
    except OSError:
        pass
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    root = Path(args.root) if args.root else DEFAULT_ROOT
    token = cp.load_token(root)
    if not token.get("access_token"):
        print(f"{root} 下没有令牌")
        return 1
    kind = "broker（可连聊天通道）" if token.get("client_id") == cp.BROKER_CLIENT_ID else "设备码（聊天通道会 403）"
    print(f"root={root} account={token.get('account')} 类型={kind} "
          f"剩余={int(float(token.get('expires_at') or 0) - time.time())} 秒")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Copilot broker(PKCE) 登录")
    parser.add_argument("--root", help="令牌落地根目录（默认 AMIKA_ROOT 或 runtime/amika_cp）")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("start", help="生成授权链接")
    finish = sub.add_parser("finish", help="用回跳地址换令牌")
    finish.add_argument("payload", help="浏览器回跳的整条地址或其中的 code")
    sub.add_parser("check", help="查看当前令牌类型与有效期")
    args = parser.parse_args(argv)
    return {"start": cmd_start, "finish": cmd_finish, "check": cmd_check}[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
