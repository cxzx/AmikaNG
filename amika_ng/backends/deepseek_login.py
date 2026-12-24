"""DeepSeek 网页版「自动重新登录 / 令牌续期」。

DeepSeek 网页版没有刷新令牌接口，登录态只能靠浏览器里那份会话续。
所以这里用一个**持久化浏览器档案**（Playwright persistent context）当"登录态保险箱"：

1. 需要令牌时，先用这个档案打开 chat.deepseek.com，直接读 `localStorage.userToken`；
   档案里的 cookie 还在，这一步就是零交互的（换机器/换 IP 也不用重登）。
2. 档案也过期了，但配置里存了账号密码（或环境变量 DEEPSEEK_EMAIL / DEEPSEEK_PASSWORD），
   就自动填表点"登录"，成功后再读令牌。
3. 两者都不行（需要短信/滑块验证），抛 `NeedManualLogin`；
   跑一次 `amika-ng dsweb login` 会有头浏览器打开，人工登一次，
   登录态就落进同一个档案，之后一直由第 1/2 步自动续。

用系统已装的 Edge/Chrome（channel=msedge/chrome），不额外下载 Chromium。
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Iterable, Optional

from .. import netguard


def _browser_args(extra: Optional[list[str]] = None) -> list[str]:
    """浏览器必须自带代理参数：Playwright 起的 Edge/Chrome 默认是直连，
    不显式传 --proxy-server 就会用真实 IP 登录，网页通道立刻被判异地。"""
    args = ["--no-first-run", "--no-default-browser-check"]
    args.extend(netguard.browser_args())
    if extra:
        args.extend(extra)
    return args

DEFAULT_PROFILE_NAME = "deepseek-profile"
DEFAULT_URL = "https://chat.deepseek.com/"
_VALIDATE_PATH = "/api/v0/users/current"
_DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0"
)
_LEVE_DB_FILE_LIMIT = 400  # 单个 leveldb 文件最多只看前 400MB
_TOKEN_IN_BLOB = re.compile(rb'"([A-Za-z0-9+/=_\-\.]{30,})"')
# Snappy 压缩块里键名会被压碎，值仍是明文；直抽引号内 60~90 位长串做候选，再用接口校验兜底。
_QUOTED_TOKEN = re.compile(rb'"([A-Za-z0-9+/=_\-]{60,90})"')
_MAX_CANDIDATES_PER_FILE = 12
_TOKEN_JS = (
    "() => { try { const raw = localStorage.getItem('userToken'); "
    "if (!raw) return ''; const v = JSON.parse(raw); return (v && v.value) || ''; } "
    "catch (e) { return ''; } }"
)


class NeedManualLogin(RuntimeError):
    """自动登录拿不到令牌，需要人工登录一次。"""


_LOCK_STALE_S = 180.0


def _pid_alive(pid: int) -> bool:
    """进程是否还活着（用于回收被强杀进程留下的档案锁）。"""
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes

        handle = ctypes.windll.kernel32.OpenProcess(0x1000, 0, int(pid))  # QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            ok = ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
            return bool(ok) and code.value == 259  # STILL_ACTIVE
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    try:
        os.kill(int(pid), 0)
        return True
    except Exception:
        return False


class _ProfileLock:
    """同一浏览器档案同一时刻只能有一个 Edge 实例，否则 Edge 直接退出(exitCode=21)。"""

    def __init__(self, profile: Path, *, wait_s: float = 25.0) -> None:
        self.path = profile.parent / (profile.name + ".lock")
        self.wait_s = wait_s
        self._fd: Optional[int] = None

    def __enter__(self):
        deadline = time.time() + self.wait_s
        self.path.parent.mkdir(parents=True, exist_ok=True)
        while True:
            try:
                self._fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_RDWR)
                os.write(self._fd, str(os.getpid()).encode())
                return self
            except FileExistsError:
                stale = False
                try:
                    age = time.time() - self.path.stat().st_mtime
                except Exception:
                    age = 0.0
                try:
                    owner = int(self.path.read_text(encoding="utf-8").strip() or 0)
                except Exception:
                    owner = 0
                if owner and not _pid_alive(owner):
                    stale = True   # 上次进程被强杀，锁没人管了
                elif age > _LOCK_STALE_S:
                    stale = True
                if stale:
                    try:
                        self.path.unlink()
                    except Exception:
                        pass
                    continue
                if time.time() >= deadline:
                    raise NeedManualLogin(
                        "登录窗口正开着（或上一次续登还没结束），等它关掉再试；"
                        "现在直接在窗口里登录即可，登录后令牌会自动写回配置。")
                time.sleep(1.0)

    def __exit__(self, *exc) -> None:
        if self._fd is not None:
            try:
                os.close(self._fd)
            finally:
                self._fd = None
        try:
            self.path.unlink()
        except Exception:
            pass


def _profile_dir(cfg: dict, base_dir: Optional[Path]) -> Path:
    raw = str(cfg.get("profile_dir") or "").strip()
    if raw:
        p = Path(raw)
        if not p.is_absolute() and base_dir is not None:
            p = Path(base_dir) / p
        return p
    root = Path(base_dir) if base_dir is not None else Path.cwd()
    return root / "data" / DEFAULT_PROFILE_NAME


def _credentials(cfg: dict) -> tuple[str, str]:
    email = str(cfg.get("email") or os.environ.get("DEEPSEEK_EMAIL") or "").strip()
    password = str(cfg.get("password") or os.environ.get("DEEPSEEK_PASSWORD") or "").strip()
    return email, password


def _pick_channel(prefer: str = "") -> str:
    if prefer:
        return prefer
    for ch in ("msedge", "chrome"):
        if _channel_installed(ch):
            return ch
    return "msedge"


def _channel_installed(channel: str) -> bool:
    candidates = {
        "msedge": [
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        ],
        "chrome": [
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        ],
    }.get(channel, [])
    if not candidates:
        return False
    if os.name != "nt":
        return True
    return any(Path(p).exists() for p in candidates)


def _read_token(page) -> str:
    try:
        val = page.evaluate(_TOKEN_JS)
    except Exception:
        return ""
    return str(val or "").strip()


def _try_password_login(page, email: str, password: str, *, timeout_s: float = 45.0) -> bool:
    """在登录页自动填表登录；成功返回 True。"""
    if not (email and password):
        return False
    try:
        box = page.locator('input[placeholder*="手机号"], input[placeholder*="邮箱"]').first
        box.wait_for(state="visible", timeout=15000)
        box.fill(email)
        pwd = page.locator('input[type="password"]').first
        pwd.fill(password)
        # 有的版本要先勾同意
        for sel in ('input[type="checkbox"]', 'label:has-text("同意")'):
            loc = page.locator(sel).first
            try:
                if loc.count() and loc.is_visible():
                    loc.click(timeout=2000)
                    break
            except Exception:
                continue
        page.locator('button:has-text("登录")').first.click(timeout=8000)
    except Exception:
        return False
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        time.sleep(1.5)
        if _read_token(page):
            return True
        try:
            text = page.inner_text("body")[:400]
        except Exception:
            text = ""
        if any(k in text for k in ("验证码", "滑块", "安全验证", "扫码")):
            return False
    return False


def _local_browser_roots(extra: Optional[Path] = None) -> list[Path]:
    """本机各浏览器（用户日常用的 Edge/Chrome + 我们的档案）的 User Data 根目录。"""
    roots: list[Path] = []
    local = os.environ.get("LOCALAPPDATA") or ""
    if local:
        roots.append(Path(local) / "Microsoft" / "Edge" / "User Data")
        roots.append(Path(local) / "Google" / "Chrome" / "User Data")
    roots.append(Path(os.environ.get("APPDATA") or "") / "Microsoft" / "Edge" / "User Data")
    if extra is not None:
        roots.append(Path(extra))
    seen: set[str] = set()
    out: list[Path] = []
    for r in roots:
        key = str(r).lower()
        if not key or key in seen or not r.is_dir():
            continue
        seen.add(key)
        out.append(r)
    return out


def _aha_local_storage_dirs() -> list[Path]:
    """豆包内置浏览器（aha / profile_*）的 Local Storage 目录。"""
    local = os.environ.get("LOCALAPPDATA") or ""
    if not local:
        return []
    base = Path(local) / "DoubaoWork" / "User Data" / "aha" / "users"
    out: list[Path] = []
    if not base.is_dir():
        return out
    try:
        users = sorted(p for p in base.iterdir() if p.is_dir())
    except Exception:
        return out
    for user_dir in users:
        try:
            profs = sorted(p for p in user_dir.glob("profile*") if p.is_dir())
        except Exception:
            continue
        for prof in profs:
            ls_dir = prof / "Local Storage" / "leveldb"
            if ls_dir.is_dir():
                out.append(ls_dir)
    return out


def _scan_local_storage_dirs(ls_dirs: Iterable[Path], found: list[tuple[float, str]]) -> None:
    for ls_dir in ls_dirs:
        if not ls_dir.is_dir():
            continue
        try:
            files = sorted(ls_dir.iterdir(), key=lambda p: -p.stat().st_mtime if p.is_file() else 0)
        except Exception:
            continue
        for f in files:
            if f.suffix.lower() not in (".log", ".ldb"):
                continue
            try:
                if f.stat().st_size > _LEVE_DB_FILE_LIMIT * 1024 * 1024:
                    continue
                data = f.read_bytes()
            except Exception:
                continue
            text = data.decode("latin1", "ignore")
            # LevelDB 的块是 Snappy 压缩的，键名 "userToken" 常被压成碎片，
            # 只剩值还是明文；所以先按"文件属于 deepseek"做闸门，再直抽引号里的长串。
            if "deepseek" not in text and "userToken" not in text:
                continue
            cands: list[str] = []
            for m in re.finditer(rb"userToken", data):
                window = data[m.end(): m.end() + 400]
                hit = _TOKEN_IN_BLOB.search(window)
                if hit:
                    cands.append(hit.group(1).decode("utf-8", "replace").strip())
            for hit in list(_QUOTED_TOKEN.finditer(data))[:_MAX_CANDIDATES_PER_FILE]:
                cands.append(hit.group(1).decode("utf-8", "replace").strip())
            for tok in cands:
                if tok and tok not in [t for _, t in found]:
                    found.append((f.stat().st_mtime, tok))


def tokens_from_local_browsers(extra: Optional[Path] = None) -> list[str]:
    """从本机浏览器 LocalStorage 里直接抠 chat.deepseek.com 的 userToken（只读，不启动浏览器）。

    用户日常浏览器里已经登录时，这就是"零交互重新登入"最快的来源。
    除了 Edge/Chrome 与本项目自己的档案，还会扫豆包内置浏览器（aha）的 profile，
    这样用户在内置浏览器里登录一次之后，令牌续期也能自动接上。
    """
    found: list[tuple[float, str]] = []
    ls_dirs: list[Path] = []
    for root in _local_browser_roots(extra):
        profiles = ["Default"] + sorted(p.name for p in root.glob("Profile *"))
        for prof in profiles:
            ls_dirs.append(root / prof / "Local Storage" / "leveldb")
    ls_dirs.extend(_aha_local_storage_dirs())
    _scan_local_storage_dirs(ls_dirs, found)
    found.sort(key=lambda x: -x[0])
    return [t for _, t in found]


def validate_token(token: str, *, base_url: str = DEFAULT_URL, timeout: float = 20.0,
                   user_agent: str = "") -> bool:
    """用 /api/v0/users/current 快速校验令牌真伪（便宜、无副作用）。"""
    token = str(token or "").strip()
    if not token:
        return False
    url = str(base_url or DEFAULT_URL).rstrip("/") + _VALIDATE_PATH
    req = urllib.request.Request(url, method="GET", headers={
        "Authorization": f"Bearer {token}",
        "User-Agent": user_agent or _DEFAULT_UA,
        "Accept": "application/json",
        "x-client-platform": "web",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
        obj = json.loads(raw)
    except Exception:
        return False
    return str(obj.get("code")) in ("0", "None", "") or obj.get("code") == 0


def first_valid_token(candidates: Iterable[str], *, base_url: str = DEFAULT_URL,
                      user_agent: str = "") -> str:
    for tok in candidates:
        tok = str(tok or "").strip()
        if tok and validate_token(tok, base_url=base_url, user_agent=user_agent):
            return tok
    return ""


def fetch_token(
    cfg: dict,
    *,
    base_dir: Optional[Path] = None,
    headless: bool = True,
    timeout_s: float = 60.0,
) -> str:
    """用持久化档案取一份可用的 userToken；取不到抛 NeedManualLogin。"""
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:  # noqa: BLE001
        raise NeedManualLogin(
            "未安装 playwright，无法自动续登：" + str(exc) + "（执行 pip install playwright）"
        ) from exc

    profile = _profile_dir(cfg, base_dir)
    profile.mkdir(parents=True, exist_ok=True)
    channel = _pick_channel(str(cfg.get("browser_channel") or ""))
    email, password = _credentials(cfg)
    url = str(cfg.get("login_url") or DEFAULT_URL)
    base_url = str(cfg.get("base_url") or DEFAULT_URL)
    ua = str(cfg.get("user_agent") or "")

    # 0) 先白拿：本机日常浏览器（用户已经登录过）里的 userToken，只读文件、不启动浏览器
    if bool(cfg.get("reuse_local_browsers", True)):
        tok = first_valid_token(tokens_from_local_browsers(profile.parent), base_url=base_url, user_agent=ua)
        if tok:
            return tok

    with _ProfileLock(profile), sync_playwright() as p:
        netguard.install()  # 先把进程级代理设好，后面的令牌校验也走代理
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=str(profile),
            channel=channel,
            headless=headless,
            args=_browser_args(["--disable-blink-features=AutomationControlled"]),
        )
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.set_default_timeout(30000)
            page.goto(url, wait_until="domcontentloaded", timeout=60000)
            deadline = time.time() + timeout_s
            while time.time() < deadline:
                token = _read_token(page)
                if token:
                    if validate_token(token, base_url=base_url, user_agent=ua):
                        return token
                    # 档案里是个过期令牌，清掉，避免每次都被它顶回 /sign_in
                    try:
                        page.evaluate("() => { try { localStorage.removeItem('userToken'); } catch (e) {} }")
                    except Exception:
                        pass
                if "sign_in" not in page.url:
                    page.wait_for_timeout(1500)
                    token = _read_token(page)
                    if token and validate_token(token, base_url=base_url, user_agent=ua):
                        return token
                    break
                if not (email and password):
                    # 没有账号密码，重试也是白等：立刻交给人工登录
                    raise NeedManualLogin(
                        "DeepSeek 网页版三路自动续登都失败（本机 Edge/Chrome 登录态、专用登录档案、账号密码），"
                        "现在需要一次人工登录：运行 `amika-ng dsweb login` 在弹出的窗口登录一次，"
                        "或把账号密码填进 providers['deepseek-web'].email/password（也可用 DEEPSEEK_EMAIL / "
                        "DEEPSEEK_PASSWORD），之后就会全自动续登。"
                    )
                if _try_password_login(page, email, password):
                    token = _read_token(page)
                    if token and validate_token(token, base_url=base_url, user_agent=ua):
                        return token
                page.wait_for_timeout(1500)
            raise NeedManualLogin(
                "DeepSeek 网页版三路自动续登都失败（本机 Edge/Chrome 登录态、专用登录档案、账号密码），"
                "现在需要一次人工登录：运行 `amika-ng dsweb login` 在弹出的窗口登录一次，"
                "或把账号密码填进 providers['deepseek-web'].email/password（也可用 DEEPSEEK_EMAIL / "
                "DEEPSEEK_PASSWORD），之后就会全自动续登。"
            )
        finally:
            try:
                ctx.close()
            except Exception:
                pass


def login_interactive(cfg: dict, *, base_dir: Optional[Path] = None, timeout_s: float = 900.0) -> str:
    """有头浏览器人工登录一次，登录态留在持久化档案里。"""
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:  # noqa: BLE001
        raise NeedManualLogin("未安装 playwright：" + str(exc)) from exc

    profile = _profile_dir(cfg, base_dir)
    profile.mkdir(parents=True, exist_ok=True)
    channel = _pick_channel(str(cfg.get("browser_channel") or ""))
    email, password = _credentials(cfg)
    url = str(cfg.get("login_url") or DEFAULT_URL)

    with _ProfileLock(profile, wait_s=0.0), sync_playwright() as p:
        netguard.install()  # 人工登录同样必须走代理，否则这次登录就把真实 IP 交给对方了
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=str(profile), channel=channel, headless=False,
            args=_browser_args(),
        )
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=60000)
            base_url = str(cfg.get("base_url") or DEFAULT_URL)
            ua = str(cfg.get("user_agent") or "")
            if email and password:
                _try_password_login(page, email, password)
            deadline = time.time() + timeout_s
            while time.time() < deadline:
                token = _read_token(page)
                if token and validate_token(token, base_url=base_url, user_agent=ua):
                    return token
                page.wait_for_timeout(2000)
            raise NeedManualLogin(f"{int(timeout_s)} 秒内没检测到登录成功，请重试 `amika-ng dsweb login`。")
        finally:
            try:
                ctx.close()
            except Exception:
                pass


def persist_token(cfg: dict, token: str, *, base_dir: Optional[Path] = None,
                  config_path: Optional[str] = None, provider: str = "deepseek-web") -> list[str]:
    """把新令牌写回 token_file 与 config.json（有就写），返回写过的位置说明。"""
    token = str(token or "").strip()
    if not token:
        return []
    written: list[str] = []
    token_file = str(cfg.get("token_file") or "").strip()
    if token_file:
        p = Path(token_file)
        if not p.is_absolute() and base_dir is not None:
            p = Path(base_dir) / p
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(token, encoding="utf-8")
            written.append(str(p))
        except Exception:
            pass
    cp = config_path or cfg.get("_config_path") or ""
    if cp:
        try:
            data = json.loads(Path(cp).read_text(encoding="utf-8"))
            providers = data.get("providers")
            if isinstance(providers, list):
                for item in providers:
                    if isinstance(item, dict) and str(item.get("name") or "") == provider:
                        item["token"] = token
                        break
            elif isinstance(providers, dict):
                entry = providers.get(provider)
                if isinstance(entry, dict):
                    entry["token"] = token
            Path(cp).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            written.append(str(cp))
        except Exception:
            pass
    try:
        cfg["token"] = token
    except Exception:
        pass
    return written