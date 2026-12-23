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
import time
from pathlib import Path
from typing import Optional

DEFAULT_PROFILE_NAME = "deepseek-profile"
DEFAULT_URL = "https://chat.deepseek.com/"
_TOKEN_JS = (
    "() => { try { const raw = localStorage.getItem('userToken'); "
    "if (!raw) return ''; const v = JSON.parse(raw); return (v && v.value) || ''; } "
    "catch (e) { return ''; } }"
)


class NeedManualLogin(RuntimeError):
    """自动登录拿不到令牌，需要人工登录一次。"""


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
                os.write(self._fd, str(int(time.time())).encode())
                return self
            except FileExistsError:
                try:
                    age = time.time() - self.path.stat().st_mtime
                except Exception:
                    age = 0.0
                if age > 900:  # 上一个进程崩了留下的僵尸锁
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

    with _ProfileLock(profile), sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=str(profile),
            channel=channel,
            headless=headless,
            args=["--no-first-run", "--no-default-browser-check", "--disable-blink-features=AutomationControlled"],
        )
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.set_default_timeout(30000)
            page.goto(url, wait_until="domcontentloaded", timeout=60000)
            deadline = time.time() + timeout_s
            token = ""
            while time.time() < deadline:
                token = _read_token(page)
                if token:
                    return token
                if "sign_in" not in page.url:
                    page.wait_for_timeout(1500)
                    token = _read_token(page)
                    if token:
                        return token
                    break
                if _try_password_login(page, email, password):
                    token = _read_token(page)
                    if token:
                        return token
                page.wait_for_timeout(1500)
            raise NeedManualLogin(
                "DeepSeek 网页登录态已失效，且没有可用的账号密码来自动重登。"
                "先运行一次 `amika-ng dsweb login` 人工登录（登录态会存进浏览器档案），"
                "或在配置里填 providers['deepseek-web'].email / password "
                "（也可用环境变量 DEEPSEEK_EMAIL / DEEPSEEK_PASSWORD）。"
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
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=str(profile), channel=channel, headless=False,
            args=["--no-first-run", "--no-default-browser-check"],
        )
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=60000)
            if email and password:
                _try_password_login(page, email, password)
            deadline = time.time() + timeout_s
            while time.time() < deadline:
                token = _read_token(page)
                if token:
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