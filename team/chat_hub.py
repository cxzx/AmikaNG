"""青龙研发组 · 老板直聊台（浏览器多模态聊天入口）。

解决「成员没有与老板直接沟通、老板也没法跟他们交流」：
* 浏览器打开 http://127.0.0.1:8765 就能看到 29 位成员，点谁跟谁聊；
* 文字/图片/语音/文件四种输入：图片走本地 OCR+结构/人脸/二维码分析，语音走 vosk 离线转写；
  文件（PDF/Word/Excel/PPT/CSV/JSON/代码/文本/图片/WAV/ZIP）在本机解析后把真实内容交给成员；
* 成员回复后自动用他自己的固定音色合成 wav，浏览器直接播放；
* 对话按成员分别存到 D:\\AmikaNG\\memory\\team\\chat\\<id>.jsonl，编排器记忆同步累积；
* 只监听 127.0.0.1（默认），不向公网暴露；需要同 Wi-Fi 手机访问时显式 --host 0.0.0.0。
* 注意：上传文件只在本机落盘解析；为生成回复，解析出的文字会随对话发给当前推理通道。

用法：
    python chat_hub.py [--host 127.0.0.1] [--port 8765] [--no-open]
"""
from __future__ import annotations

import argparse
import base64
import json
import mimetypes
import re
import sys
import threading
import time
import traceback
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import lang as L  # noqa: E402
import multimodal as MM  # noqa: E402
import voice as V  # noqa: E402

MAX_BODY = 22 * 1024 * 1024
MAX_FILES_PER_MSG = 4
MAX_FILE_BYTES = MM.MAX_FILE_BYTES
_lock = threading.Lock()


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _members() -> list[dict]:
    out = []
    for m in MM.roster():
        mid = str(m.get("id") or "")
        if not mid:
            continue
        try:
            vc = MM.voice_card(mid)
        except Exception:  # noqa: BLE001
            vc = {}
        out.append({
            "id": mid,
            "name": m.get("name") or mid,
            "post": m.get("post") or "",
            "gender": m.get("gender") or "",
            "persona": m.get("persona") or "",
            "voice": {
                "base": str(vc.get("base") or "").replace("Microsoft ", ""),
                "semi": vc.get("semi", 0),
                "formant": vc.get("formant_dev", 1),
            },
        })
    return out


def _history_path(mid: str) -> Path:
    MM.CHAT_DIR.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^0-9a-zA-Z_-]+", "_", mid)
    return MM.CHAT_DIR / f"{safe}.jsonl"


def load_history(mid: str, limit: int = 80) -> list[dict]:
    p = _history_path(mid)
    if not p.exists():
        return []
    rows = []
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            rows.append(json.loads(line))
        except Exception:  # noqa: BLE001
            continue
    return rows[-limit:]


def append_history(mid: str, rec: dict) -> None:
    rec = dict(rec)
    rec.setdefault("ts", _now())
    with _lock:
        p = _history_path(mid)
        with p.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


def _context_block(mid: str, rows: list[dict], max_turns: int = 8) -> str:
    if not rows:
        return "（这是你们第一次直聊）"
    name = next((m["name"] for m in _members() if m["id"] == mid), mid)
    lines = []
    for r in rows[-max_turns:]:
        who = "老板" if r.get("role") == "user" else name
        txt = str(r.get("text") or "").replace("\n", " ").strip()[:320]
        fs = r.get("files") or []
        if fs and isinstance(fs, list):
            names = "、".join(str(f.get("name") or "") for f in fs[:4] if isinstance(f, dict))
            if names:
                txt = (txt + f" [文件：{names}]").strip()
        if txt:
            lines.append(f"{who}：{txt}")
    return "\n".join(lines) if lines else "（这是你们第一次直聊）"


def _decode_data_url(data_url: str) -> tuple[bytes, str]:
    if not data_url:
        return b"", ""
    m = re.match(r"^data:([^;,]+)?(?:;[^,]*)?;base64,(.*)$", data_url, re.S)
    if not m:
        # 也允许直接传纯 base64
        return base64.b64decode(data_url), ""
    mime = m.group(1) or "application/octet-stream"
    return base64.b64decode(m.group(2)), mime


def _save_attachment(mid: str, raw: bytes, ext: str) -> Path:
    MM.ATTACH_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    safe_mid = re.sub(r"[^0-9a-zA-Z_-]+", "_", mid)
    p = MM.ATTACH_DIR / f"{stamp}-{safe_mid}-{int(time.time()*1000)%100000}{ext}"
    p.write_bytes(raw)
    return p


def _safe_upload_name(name: str) -> str:
    """只保留文件名本身，去掉路径与控制字符，避免目录穿越和非法名字。"""
    base = Path(str(name or "").replace("\\", "/")).name
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", base).strip(" .")
    if not base:
        base = "file.bin"
    if len(base) > 100:
        stem, suffix = Path(base).stem, Path(base).suffix
        base = stem[: max(8, 96 - len(suffix))] + suffix[:12]
    return base


def _save_attachment_named(mid: str, raw: bytes, name: str) -> Path:
    """保存老板上传的文件（保留原文件名便于成员识别与下载）。"""
    MM.ATTACH_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    safe_mid = re.sub(r"[^0-9a-zA-Z_-]+", "_", mid)
    safe = _safe_upload_name(name)
    p = MM.ATTACH_DIR / f"{stamp}-{safe_mid}-{int(time.time()*1000)%100000}-{safe}"
    p.write_bytes(raw)
    return p


def _clean_member_text(mid: str) -> str:
    # 给提示词兜底：禁止成员泄露本机敏感路径之外的东西不需要，系统已有规则
    return mid


def _direct_system(mid: str) -> str:
    """直聊专用轻量系统提示：保留本人性格/人生/情绪，不塞全团队花名册。"""
    import mood as M
    import persona as P

    m = next((x for x in MM.roster() if x.get("id") == mid), {}) or {}
    name = m.get("name") or mid
    parts = [
        f"你是「{name}」，青龙研发组的{m.get('post') or '成员'}。团队只有东方青龙（龙女）这一对外身份，"
        "你不是第三方模型或虚拟学生；不要自称 Claude/GPT/模型型号。",
        f"你的性格：{m.get('persona') or ''}；工作习惯：{m.get('style') or ''}。",
    ]
    try:
        parts.append(P.prompt_block(mid, name)[:1400])
    except Exception:  # noqa: BLE001
        pass
    try:
        parts.append(M.prompt_block(mid, name)[:700])
    except Exception:  # noqa: BLE001
        pass
    parts.append(MM.chat_system_block(mid))
    parts.append(MM.capability_brief(mid))
    return "\n".join(x for x in parts if x)


def _call_chat_model(mid: str, prompt: str, system: str, max_tokens: int = 600) -> str:
    """直聊模型调用：Copilot 优先、短超时，失败立刻切 glm-flash/kimi，不拖满 180 秒。"""
    import orchestrator as O

    cands = [("copilot", 35), ("glm-5.3-flash", 45), ("kimi-k3.2-flash", 35)]
    last = ""
    for model, to in cands:
        try:
            extra = {"thinking": {"type": "disabled"}} if model.startswith("glm") else None
            sem = getattr(O, "_COPILOT_SEM", None)
            if model == "copilot" and sem is not None:
                with sem:
                    txt = O.call_model(model, [
                        {"role": "system", "content": system},
                        {"role": "user", "content": prompt},
                    ], max_tokens=max_tokens, temperature=0.55, retries=1, timeout=to,
                        member=mid, tag="chat", extra_body=extra)
            else:
                txt = O.call_model(model, [
                    {"role": "system", "content": system},
                    {"role": "user", "content": prompt},
                ], max_tokens=max_tokens, temperature=0.55, retries=1, timeout=to,
                    member=mid, tag="chat", extra_body=extra)
            if txt and txt.strip():
                return txt.strip()
        except Exception as exc:  # noqa: BLE001
            last = f"{model}: {type(exc).__name__}: {exc}"[:240]
            MM._journal("chat_model_fail", member=mid, model=model, err=last)
    raise RuntimeError(last or "直聊所有模型通道均失败")


def _direct_reply(mid: str, prompt: str) -> str:
    """直聊回复（不占 worker 派单队列；支持一次 [[screen:]]/[[look:]] 工具回贴）。"""
    import orchestrator as O
    import mood as M

    system = _direct_system(mid)
    reply = _call_chat_model(mid, prompt, system, max_tokens=650)
    if re.search(r"\[\[(?:screen|look|image):", reply):
        try:
            obs = O.repo_observe(reply, Path(O.CODE_ROOT), tag="chat", member=mid)
        except Exception as exc:  # noqa: BLE001
            obs = f"[工具执行失败] {type(exc).__name__}: {exc}"
        if obs:
            reply2 = _call_chat_model(
                mid,
                prompt + "\n\n【系统执行工具后的真实返回（不要再说看不到，基于它回答）】\n" + obs[:6000]
                + "\n\n请只给老板最终回答，不要再请求工具。",
                system, max_tokens=650,
            )
            reply = reply2
    try:
        O.remember(mid, "chat", prompt[:600], reply[:1200])
    except Exception as exc:  # noqa: BLE001
        MM._journal("chat_remember_fail", member=mid, err=repr(exc)[:160])
    try:
        M.feel(mid, "dispatch", "chat")
    except (Exception, SystemExit):  # noqa: BLE001
        pass
    MM._journal("direct_chat", member=mid, chars=len(reply))
    return reply


def process_chat(payload: dict) -> dict:
    import orchestrator as O

    mid = str(payload.get("member") or "").strip()
    if mid not in O.MEMBERS:
        raise ValueError(f"没有这个成员：{mid}")
    user_text = str(payload.get("text") or "").strip()
    history = load_history(mid, limit=40)
    history_ctx = _context_block(mid, history)
    image_info_line = ""
    image_detail = ""
    image_path = ""
    image_url = ""
    heard = ""

    # 图片：保存 → 本地视觉分析 → 把真实结果附给成员
    img_b64 = payload.get("image_base64") or ""
    if img_b64:
        raw, mime = _decode_data_url(img_b64)
        if len(raw) > MM.MAX_IMAGE_BYTES:
            return {"ok": False, "error": "图片太大（超过 30MB），请压缩后再发"}
        ext_map = {"image/png": ".png", "image/jpeg": ".jpg", "image/jpg": ".jpg",
                   "image/webp": ".webp", "image/bmp": ".bmp", "image/gif": ".gif"}
        ext = ext_map.get(mime.lower(), ".png")
        p = _save_attachment(mid, raw, ext)
        image_path = str(p)
        try:
            info = MM._analyze_image(p)
            image_detail = MM.format_image(info, user_text or "老板发来的图片")
            image_info_line = MM.image_summary(info)
            MM._journal("image_look", path=str(p), kind=info.get("kind"),
                        chars=info.get("ocr_chars", 0), faces=len(info.get("faces") or []),
                        qr=len(info.get("qr_codes") or []))
        except Exception as exc:  # noqa: BLE001
            image_detail = f"[识图失败] {type(exc).__name__}: {exc}"
            image_info_line = image_detail[:200]

    # 语音：保存 wav → vosk 离线转写 → 作为老板的话
    audio_b64 = payload.get("audio_base64") or ""
    audio_err = ""
    if audio_b64:
        raw, mime = _decode_data_url(audio_b64)
        if mime and "wav" not in mime.lower() and not raw.startswith(b"RIFF"):
            audio_err = f"语音格式不支持：{mime}（需要 wav）"
        else:
            p = _save_attachment(mid, raw, ".wav")
            try:
                heard = MM.listen(p, "auto").strip()
            except Exception as exc:  # noqa: BLE001
                audio_err = f"离线语音转写失败：{type(exc).__name__}: {exc}"
    # 文件：保存 → 本机解析 → 把真实摘要与正文附给成员（支持多文件）
    file_metas: list[dict] = []
    file_details: list[str] = []
    files_in = payload.get("files") or []
    if not isinstance(files_in, list):
        files_in = []
    for idx, item in enumerate(files_in[:MAX_FILES_PER_MSG]):
        if not isinstance(item, dict):
            continue
        fname = _safe_upload_name(str(item.get("name") or f"file-{idx + 1}"))
        data_url = str(item.get("data_url") or item.get("base64") or "")
        if not data_url:
            file_metas.append({"name": fname, "kind": "未知", "size": 0, "path": "",
                               "summary": "没有收到文件内容", "ok": False})
            file_details.append(f"[文件] {fname}\n解析状态：没有收到文件内容")
            continue
        try:
            raw, _mime = _decode_data_url(data_url)
        except Exception as exc:  # noqa: BLE001
            file_metas.append({"name": fname, "kind": "未知", "size": 0, "path": "",
                               "summary": f"文件解码失败：{exc}", "ok": False})
            file_details.append(f"[文件] {fname}\n解析状态：文件解码失败 {exc}")
            continue
        if not raw:
            file_metas.append({"name": fname, "kind": "未知", "size": 0, "path": "",
                               "summary": "空文件", "ok": False})
            file_details.append(f"[文件] {fname}\n解析状态：空文件")
            continue
        if len(raw) > MAX_FILE_BYTES:
            msg = f"文件太大（{len(raw)/1024/1024:.1f}MB，单文件上限 12MB）"
            file_metas.append({"name": fname, "kind": "未知", "size": len(raw), "path": "",
                               "summary": msg, "ok": False})
            file_details.append(f"[文件] {fname}\n解析状态：{msg}")
            continue
        try:
            p = _save_attachment_named(mid, raw, fname)
            res = MM.extract_file(p)
            meta = {"name": fname, "path": str(p), "size": len(raw),
                    "kind": res.get("kind") or "文件",
                    "summary": res.get("summary") or "",
                    "ok": bool(res.get("ok"))}
            file_metas.append(meta)
            file_details.append(res.get("detail") or f"[文件] {fname}\n{meta['summary']}")
            MM._journal("chat_file", member=mid, name=fname, kind=meta["kind"],
                        size=len(raw), ok=meta["ok"])
        except Exception as exc:  # noqa: BLE001
            err = f"{type(exc).__name__}: {exc}"
            file_metas.append({"name": fname, "kind": "未知", "size": len(raw), "path": "",
                               "summary": f"解析失败：{err}", "ok": False})
            file_details.append(f"[文件] {fname}\n解析状态：解析失败 {err}")
    file_summary = "；".join(f"{m['name']}（{m.get('kind') or '文件'}）：{m.get('summary') or ''}"
                             for m in file_metas)[:600]

    if not user_text and heard:
        user_text = heard
    if not user_text and not image_detail and not file_metas:
        msg = audio_err or "没有收到文字、图片、语音或文件"
        return {"ok": False, "error": msg, "audio_error": audio_err}

    if not user_text:
        names = "、".join(str(m["name"]) for m in file_metas)
        if image_detail and file_metas:
            hist_text = f"（发来一张图片和文件：{names}）"
        elif file_metas:
            hist_text = f"（发来文件：{names}）"
        else:
            hist_text = "（发来一张图片）"
    else:
        hist_text = user_text

    # 先存用户消息（持久会话）
    append_history(mid, {
        "role": "user",
        "text": hist_text,
        "heard": heard,
        "image_path": image_path,
        "image_summary": image_info_line,
        "files": file_metas,
        "audio_error": audio_err or None,
    })

    prompt_parts = [MM.capability_brief(mid), f"【老板在直聊台对你说】\n{hist_text}"]
    if heard and heard != user_text:
        prompt_parts.append(f"【老板语音转写】{heard}")
    if image_detail:
        prompt_parts.append("【老板发来的图片（本地视觉已分析，基于这些真实内容回答，不要编造没识别到的）】\n" + image_detail)
    if file_details:
        joined = "\n\n".join(file_details)
        if len(joined) > 9000:
            joined = joined[:9000] + f"\n…（文件解析内容共 {len(joined)} 字，已截断）"
        prompt_parts.append("【老板发来的文件（本机已解析，基于这些真实内容回答；没解析到的不要编造）】\n" + joined)
    if history_ctx:
        prompt_parts.append("【最近对话（续上，不要重复）】\n" + history_ctx)
    prompt = "\n\n".join(prompt_parts)

    reply = _direct_reply(mid, prompt)
    display = MM.clean_reply(reply) or reply.strip()
    spoken = MM.extract_speak(reply) or MM.clean_for_speech(display)
    audio_url = ""
    wav_name = ""
    if spoken:
        try:
            wav = MM.speak(mid, spoken)
            wav_name = wav.name
            audio_url = "/api/audio/" + urllib.parse.quote(wav.name)
        except Exception as exc:  # noqa: BLE001
            MM._journal("chat_tts_fail", member=mid, err=repr(exc)[:160])

    append_history(mid, {
        "role": "assistant",
        "text": display,
        "audio": wav_name,
        "image_summary": image_info_line or None,
        "files_seen": [m.get("name") for m in file_metas] or None,
    })
    return {
        "ok": True,
        "member": mid,
        "text": display,
        "audio_url": audio_url,
        "heard": heard,
        "image_summary": image_info_line,
        "file_summary": file_summary,
        "files": file_metas,
        "audio_error": audio_err or None,
        "ts": _now(),
    }


HTML = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1">
<title>青龙研发组 · 老板直聊台</title>
<style>
:root{--bg:#06151a;--panel:#0b2229;--panel2:#103039;--line:#1d4b55;--cyan:#4fe3e0;--cyan2:#1aa6b2;--text:#e8fbfb;--muted:#87aeb3;--user:#0f5f6b;--err:#ff7b7b}
*{box-sizing:border-box}
html,body{height:100%;margin:0;font-family:"Segoe UI","Microsoft YaHei",system-ui,sans-serif;background:radial-gradient(1200px 700px at 15% 0%,#0d3038 0%,var(--bg) 55%,#041014 100%);color:var(--text)}
.app{height:100%;display:flex;overflow:hidden}
.sidebar{width:300px;min-width:240px;background:rgba(8,29,35,.92);border-right:1px solid var(--line);display:flex;flex-direction:column}
.brand{padding:16px 16px 10px;border-bottom:1px solid var(--line)}
.brand h1{font-size:17px;margin:0 0 4px;letter-spacing:.5px}
.brand .sub{font-size:12px;color:var(--muted)}
.statusline{padding:8px 14px;font-size:11.5px;color:var(--cyan);border-bottom:1px solid var(--line);line-height:1.5}
.search{padding:10px 12px;border-bottom:1px solid var(--line)}
.search input{width:100%;background:#082027;border:1px solid var(--line);color:var(--text);border-radius:10px;padding:9px 11px;outline:none;font-size:13px}
.search input:focus{border-color:var(--cyan2)}
.members{flex:1;overflow:auto;padding:8px}
.member{display:flex;gap:10px;align-items:center;padding:9px 10px;border-radius:12px;cursor:pointer;margin-bottom:4px;border:1px solid transparent;transition:.15s}
.member:hover{background:#0e2d35}
.member.active{background:linear-gradient(90deg,rgba(79,227,224,.16),rgba(26,166,178,.06));border-color:var(--cyan2)}
.avatar{width:36px;height:36px;border-radius:50%;display:flex;align-items:center;justify-content:center;font-size:15px;font-weight:700;background:linear-gradient(135deg,#1b7f89,#0c3e47);color:#cfffff;flex:0 0 auto;border:1px solid #2b8e98}
.meta{min-width:0;flex:1}
.meta .name{font-size:13.5px;font-weight:600;display:flex;justify-content:space-between;gap:6px}
.meta .post{font-size:11px;color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin-top:2px}
.dot{width:7px;height:7px;border-radius:50%;background:#34d399;display:inline-block;margin-right:5px}
.main{flex:1;min-width:0;display:flex;flex-direction:column}
.topbar{padding:12px 18px;border-bottom:1px solid var(--line);background:rgba(8,29,35,.7);display:flex;align-items:center;gap:12px;flex-wrap:wrap}
.topbar .who{font-size:16px;font-weight:700}
.topbar .role{font-size:12px;color:var(--muted)}
.badges{display:flex;gap:6px;flex-wrap:wrap;margin-left:auto}
.badge{font-size:11px;padding:4px 8px;border-radius:999px;border:1px solid var(--line);background:#0a262d;color:#a9f2ef}
.chat{flex:1;overflow:auto;padding:18px 22px;display:flex;flex-direction:column;gap:14px}
.empty{margin:auto;text-align:center;color:var(--muted);font-size:14px;line-height:1.9;max-width:500px}
.msg{max-width:78%;display:flex;flex-direction:column;gap:6px}
.msg.user{align-self:flex-end;align-items:flex-end}
.msg.assistant{align-self:flex-start}
.bubble{padding:11px 14px;border-radius:16px;line-height:1.65;font-size:14px;white-space:pre-wrap;word-break:break-word}
.msg.user .bubble{background:linear-gradient(135deg,#127482,#0b4e59);border:1px solid #1d8f9a;border-bottom-right-radius:4px}
.msg.assistant .bubble{background:rgba(14,45,53,.88);border:1px solid var(--line);border-bottom-left-radius:4px}
.msg .who{font-size:11px;color:var(--muted);padding:0 4px}
.msg .img{max-width:260px;max-height:220px;border-radius:12px;border:1px solid var(--line);display:block}
.msg audio{height:34px;max-width:280px}
.files{display:flex;flex-wrap:wrap;gap:6px;max-width:100%}
.fchip{display:inline-flex;align-items:center;gap:4px;max-width:100%;font-size:11.5px;color:#bfeff0;background:rgba(26,166,178,.13);border:1px solid #1a5a64;border-radius:9px;padding:5px 9px;text-decoration:none;word-break:break-all}
.fchip:hover{border-color:var(--cyan)}
.fchip.x{cursor:pointer;background:#12272d;color:#9fc9cd;border-color:#21454d;padding:2px 6px}
#filesPreview{margin-bottom:8px}
.chip{font-size:11px;color:#9fe8e4;background:rgba(26,166,178,.12);border:1px solid #1a5a64;border-radius:9px;padding:5px 8px;margin-top:4px}
.typing{font-size:12px;color:var(--muted);padding-left:6px}
.composer{border-top:1px solid var(--line);padding:12px 16px 14px;background:rgba(8,29,35,.88)}
.preview{display:none;align-items:center;gap:8px;margin-bottom:8px;font-size:12px;color:var(--muted)}
.preview img{height:46px;border-radius:8px;border:1px solid var(--line)}
.preview button{background:transparent;border:1px solid var(--line);color:var(--muted);border-radius:8px;padding:3px 8px;cursor:pointer}
.inputrow{display:flex;gap:8px;align-items:flex-end}
textarea{flex:1;resize:none;min-height:44px;max-height:140px;background:#082027;border:1px solid var(--line);color:var(--text);border-radius:12px;padding:11px 12px;font-size:14px;font-family:inherit;outline:none;line-height:1.5}
textarea:focus{border-color:var(--cyan2)}
.btn{height:44px;padding:0 14px;border-radius:12px;border:1px solid var(--line);background:#0c2a32;color:var(--text);cursor:pointer;font-size:13px;white-space:nowrap}
.btn:hover{border-color:var(--cyan2)}
.btn.primary{background:linear-gradient(135deg,#1aa6b2,#11727e);border-color:#37c4ca;font-weight:700}
.btn.rec{background:#3b1c20;border-color:#7a3540;color:#ffc6cc}
.btn:disabled{opacity:.45;cursor:not-allowed}
.hint{font-size:11px;color:var(--muted);margin-top:6px}
@media(max-width:850px){.sidebar{width:210px;min-width:170px}.brand h1{font-size:14px}.badges{display:none}.chat{padding:12px}.msg{max-width:92%}}
</style>
</head>
<body>
<div class="app">
  <aside class="sidebar">
    <div class="brand">
      <h1>青龙研发组 · 直聊台</h1>
      <div class="sub">29 位成员 · 每人独立音色 · 能听能看能读文件</div>
    </div>
    <div class="statusline" id="statusline">正在读取多模态状态…</div>
    <div class="search"><input id="search" placeholder="搜索姓名 / 岗位…"></div>
    <div class="members" id="members"></div>
  </aside>
  <main class="main">
    <div class="topbar">
      <div class="avatar" id="topAvatar">青</div>
      <div>
        <div class="who" id="topName">选择一位成员开始对话</div>
        <div class="role" id="topRole"></div>
      </div>
      <div class="badges" id="topBadges"></div>
    </div>
    <div class="chat" id="chat">
      <div class="empty" id="empty">
        点左边任意一位成员，直接跟他们说话。<br>
        支持文字、语音（离线转写）、图片（OCR + 结构/人脸/二维码分析）、<br>
        以及任意文件（PDF / Word / Excel / PPT / CSV / 代码 / 文本 / ZIP 等，本机解析）；<br>
        他们回你时会用自己固定的嗓音朗读。
      </div>
    </div>
    <div class="composer">
      <div class="preview" id="preview">
        <img id="previewImg" alt="待发送图片">
        <span id="previewText">准备发送图片</span>
        <button type="button" id="clearImg">移除</button>
      </div>
      <div class="files" id="filesPreview" style="display:none"></div>
      <div class="inputrow">
        <button class="btn" id="imgBtn" type="button" title="发送图片">🖼 图片</button>
        <input type="file" id="fileInput" accept="image/*" style="display:none">
        <button class="btn" id="docBtn" type="button" title="上传文件（PDF/Word/Excel/PPT/代码/文本/表格/压缩包等，最多 4 个）">📎 文件</button>
        <input type="file" id="docInput" multiple style="display:none">
        <button class="btn rec" id="recBtn" type="button" title="按一下开始录音，再按一下发送">🎙 语音</button>
        <textarea id="textInput" placeholder="跟他说点什么…（Enter 发送，Shift+Enter 换行）"></textarea>
        <button class="btn primary" id="sendBtn" type="button">发送</button>
      </div>
      <div class="hint" id="hint">语音本机离线转写；图片与文件只在本机解析，解析出的文字会随对话发给当前推理通道以生成回复。</div>
    </div>
  </main>
</div>
<script>
let members=[], current=null, histories={}, pendingImage=null, pendingFiles=[], langCount=19;
const $=id=>document.getElementById(id);
const chatEl=$('chat'), emptyEl=$('empty');

function esc(s){return String(s||'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
function avatarChar(name){return (name||'?').trim().slice(0,1);}
function fmtSize(n){n=Number(n||0); return n<1024?n+' B':(n<1024*1024?(n/1024).toFixed(n<10240?1:0)+' KB':(n/1024/1024).toFixed(1)+' MB');}
function fileChip(f){
  const chip=document.createElement(f.path?'a':'span'); chip.className='fchip';
  const nm=f.name||'文件', kd=f.kind||'文件';
  let label='📄 '+nm+' · '+kd+(f.size?' · '+fmtSize(f.size):'')+(f.summary?' · '+f.summary:'');
  if(!f.summary && f.ok===false && f.error) label+=' · '+f.error;
  chip.textContent=label;
  if(f.path){ chip.href='/api/file?path='+encodeURIComponent(f.path); chip.title='点击下载/打开原文件'; }
  return chip;
}

async function api(path,opt){
  const r=await fetch(path,opt||{});
  const data=await r.json().catch(()=>({ok:false,error:'服务器返回非 JSON'}));
  if(!r.ok) throw new Error(data.error||('HTTP '+r.status));
  return data;
}

async function boot(){
  try{
    const st=await api('/api/status');
    const v=st.multimodal||{};
    langCount=v.languages||19;
    $('statusline').textContent=`成员 ${v.members||0} · 独立嗓音 ${v.unique_voices||0} · 语音模型 ${(v.audio_models||[]).length} 种 · OCR ${(v.ocr_langs||[]).length} 语种 · 视觉：${v.vision&&v.vision.ocr?'OCR':'无'}/${v.vision&&v.vision.cv2?'结构/人脸/二维码':'基础'}`;
    const d=await api('/api/members');
    members=d.members||[];
    renderMembers();
    if(!current && members.length){ selectMember(members[0].id); }
  }catch(e){ $('statusline').textContent='连接失败：'+e.message; }
}

function renderMembers(){
  const q=($('search').value||'').trim().toLowerCase();
  const box=$('members'); box.innerHTML='';
  members.filter(m=>!q||(m.name+' '+m.post+' '+m.id).toLowerCase().includes(q)).forEach(m=>{
    const div=document.createElement('div');
    div.className='member'+(current===m.id?' active':'');
    div.innerHTML=`<div class="avatar">${esc(avatarChar(m.name))}</div>
      <div class="meta"><div class="name"><span><span class="dot"></span>${esc(m.name)}</span><span style="font-size:10px;color:#6e9aa0">${esc(m.id)}</span></div>
      <div class="post">${esc(m.post)}</div></div>`;
    div.onclick=()=>selectMember(m.id);
    box.appendChild(div);
  });
}

async function selectMember(mid){
  current=mid; renderMembers();
  const m=members.find(x=>x.id===mid); if(!m) return;
  $('topName').textContent=m.name; $('topRole').textContent=m.post+' · '+m.id;
  $('topAvatar').textContent=avatarChar(m.name);
  $('topBadges').innerHTML=`<span class="badge">🎙 ${esc(m.voice.base||'独立音色')} ${Number(m.voice.semi||0)>=0?'+':''}${Number(m.voice.semi||0).toFixed(1)} 半音</span>
    <span class="badge">👁 识图/识屏</span><span class="badge">🌐 ${langCount} 语种</span><span class="badge">🧠 岗位技能·独立派单</span>`;
  chatEl.innerHTML=''; emptyEl.style.display='none';
  try{
    const d=await api('/api/history?member='+encodeURIComponent(mid));
    histories[mid]=d.messages||[];
    histories[mid].forEach(renderMessage);
    if(!histories[mid].length){ chatEl.innerHTML='<div class="empty">还没有对话。发一句话、一张图、一段语音或一个文件，开始和 '+esc(m.name)+' 直接交流。</div>'; }
  }catch(e){ chatEl.innerHTML='<div class="empty">读取历史失败：'+esc(e.message)+'</div>'; }
  chatEl.scrollTop=chatEl.scrollHeight;
}

function renderMessage(r){
  const wrap=document.createElement('div');
  wrap.className='msg '+(r.role==='user'?'user':'assistant');
  const m=members.find(x=>x.id===current)||{name:'成员'};
  const who=document.createElement('div'); who.className='who';
  who.textContent=(r.role==='user'?'老板':m.name)+' · '+(r.ts||'');
  wrap.appendChild(who);
  if(r.image_path && r.role==='user'){
    const img=document.createElement('img'); img.className='img';
    img.src='/api/attachment?path='+encodeURIComponent(r.image_path);
    img.onerror=()=>{img.style.display='none'};
    wrap.appendChild(img);
  }
  if(Array.isArray(r.files) && r.files.length){
    const box=document.createElement('div'); box.className='files';
    r.files.forEach(f=>box.appendChild(fileChip(f)));
    wrap.appendChild(box);
  }
  const b=document.createElement('div'); b.className='bubble'; b.textContent=r.text||'';
  wrap.appendChild(b);
  if(r.heard){ const c=document.createElement('div'); c.className='chip'; c.textContent='语音转写：'+r.heard; wrap.appendChild(c); }
  if(r.image_summary){ const c=document.createElement('div'); c.className='chip'; c.textContent='识图：'+r.image_summary; wrap.appendChild(c); }
  if(r.audio){
    const a=document.createElement('audio'); a.controls=true; a.src='/api/audio/'+encodeURIComponent(r.audio); a.autoplay=(r.role==='assistant');
    wrap.appendChild(a);
  }
  chatEl.appendChild(wrap);
  chatEl.scrollTop=chatEl.scrollHeight;
  return wrap;
}

function appendLocal(role,text,extra){
  const r=Object.assign({role:role,text:text,ts:new Date().toLocaleTimeString('zh-CN',{hour12:false})},extra||{});
  return renderMessage(r);
}

async function sendMessage(audioB64, isVoice){
  if(!current){ alert('先选择一位成员'); return; }
  const ta=$('textInput'); let text=ta.value.trim();
  if(!text && !pendingImage && !pendingFiles.length && !audioB64) return;
  const m=members.find(x=>x.id===current)||{name:'成员'};
  if(!audioB64){ ta.value=''; ta.style.height='44px'; }
  const localFiles=pendingFiles.map(f=>({name:f.name,size:f.size,kind:f.kind||'文件'}));
  const outgoingFiles=pendingFiles.map(f=>({name:f.name,data_url:f.dataUrl}));
  const hadFiles=outgoingFiles.length>0;
  appendLocal('user', isVoice?(text||'（语音）'):(text||(hadFiles?'（发来文件）':'')), {image_summary:pendingImage?pendingImage.summary:null, files:localFiles.length?localFiles:null});
  if(pendingImage){
    const img=document.createElement('img'); img.className='img'; img.src=pendingImage.dataUrl;
    const last=chatEl.lastElementChild; last.insertBefore(img,last.querySelector('.bubble'));
  }
  const typing=document.createElement('div'); typing.className='typing'; typing.textContent=m.name+(hadFiles?' 正在读取文件并回复…（可能需要 10–40 秒）':' 正在听/看并回复…（可能需要 10–40 秒）');
  chatEl.appendChild(typing); chatEl.scrollTop=chatEl.scrollHeight;
  $('sendBtn').disabled=true; $('recBtn').disabled=true;
  const payload={member:current,text:text,image_base64:pendingImage?pendingImage.dataUrl:null,audio_base64:audioB64||null,files:outgoingFiles};
  const hadImage=!!pendingImage;
  pendingImage=null; pendingFiles=[]; clearPreview(); renderPendingFiles();
  try{
    const d=await api('/api/chat',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
    typing.remove();
    if(!d.ok){ appendLocal('assistant','[没成功] '+(d.error||'未知错误')); return; }
    const div=renderMessage({role:'assistant',text:d.text,ts:d.ts,audio:(d.audio_url||'').split('/').pop()||'',image_summary:null});
    if(d.heard){ const c=document.createElement('div'); c.className='chip'; c.textContent='听到：'+d.heard; div.appendChild(c); }
    if(hadImage && d.image_summary){ const c=document.createElement('div'); c.className='chip'; c.textContent='识图：'+d.image_summary; div.appendChild(c); }
    if(hadFiles && Array.isArray(d.files) && d.files.length){
      const box=document.createElement('div'); box.className='files';
      d.files.forEach(f=>box.appendChild(fileChip({name:f.name,kind:f.kind,size:f.size,summary:f.summary,path:f.path,ok:f.ok})));
      div.appendChild(box);
    }
    const a=div.querySelector('audio'); if(a){ a.play().catch(()=>{}); }
  }catch(e){
    typing.remove(); appendLocal('assistant','[连接失败] '+e.message);
  }finally{ $('sendBtn').disabled=false; $('recBtn').disabled=false; }
}

function clearPreview(){ $('preview').style.display='none'; $('previewImg').src=''; $('previewText').textContent=''; }

function renderPendingFiles(){
  const box=$('filesPreview'); box.innerHTML='';
  if(!pendingFiles.length){ box.style.display='none'; return; }
  box.style.display='flex';
  pendingFiles.forEach((f,i)=>{
    const chip=document.createElement('span'); chip.className='fchip';
    const icon=(f.kind==='图片')?'🖼':'📄';
    chip.textContent=icon+' '+f.name+' · '+fmtSize(f.size);
    const x=document.createElement('span'); x.className='fchip x'; x.textContent='×'; x.title='移除';
    x.onclick=()=>{ pendingFiles.splice(i,1); renderPendingFiles(); };
    chip.appendChild(x); box.appendChild(chip);
  });
}

$('imgBtn').onclick=()=>$('fileInput').click();
$('fileInput').onchange=async e=>{
  const f=e.target.files[0]; if(!f) return;
  if(f.size>12*1024*1024){ alert('图片请小于 12MB'); e.target.value=''; return; }
  const dataUrl=await new Promise((res,rej)=>{const fr=new FileReader();fr.onload=()=>res(fr.result);fr.onerror=rej;fr.readAsDataURL(f);});
  pendingImage={dataUrl:dataUrl,summary:'待发送'};
  $('previewImg').src=dataUrl; $('previewText').textContent=f.name+'（'+(f.size/1024).toFixed(0)+' KB）'; $('preview').style.display='flex';
  e.target.value='';
};
$('clearImg').onclick=()=>{pendingImage=null;clearPreview();};

$('docBtn').onclick=()=>$('docInput').click();
$('docInput').onchange=async e=>{
  const picked=[...e.target.files]; e.target.value='';
  if(!picked.length) return;
  if(pendingFiles.length+picked.length>4){ alert('单条消息最多上传 4 个文件'); return; }
  let total=pendingFiles.reduce((a,f)=>a+f.size,0);
  for(const f of picked){
    if(f.size>12*1024*1024){ alert(f.name+' 超过 12MB，请压缩或拆分后再传'); continue; }
    if(total+f.size>14*1024*1024){ alert('单条消息文件合计不能超过 14MB'); break; }
    const dataUrl=await new Promise((res,rej)=>{const fr=new FileReader();fr.onload=()=>res(fr.result);fr.onerror=rej;fr.readAsDataURL(f);});
    pendingFiles.push({name:f.name,size:f.size,dataUrl:dataUrl,kind:(f.type&&f.type.startsWith('image/'))?'图片':'文件'});
    total+=f.size;
  }
  renderPendingFiles();
};

// 浏览器端录制 16k 单声道 WAV（不依赖云端 STT）
let recCtx=null, recStream=null, recProc=null, recBufs=[], recording=false, recStart=0, recSr=16000;
async function toggleRec(){
  if(recording){ stopRec(); return; }
  if(!current){ alert('先选择一位成员'); return; }
  try{
    recStream=await navigator.mediaDevices.getUserMedia({audio:true});
    recCtx=new (window.AudioContext||window.webkitAudioContext)({sampleRate:16000});
    recSr=recCtx.sampleRate||16000;
    const src=recCtx.createMediaStreamSource(recStream);
    recProc=recCtx.createScriptProcessor(4096,1,1);
    const gain=recCtx.createGain(); gain.gain.value=0;
    recBufs=[]; recStart=Date.now(); recording=true;
    recProc.onaudioprocess=e=>{ const d=e.inputBuffer.getChannelData(0); recBufs.push(new Float32Array(d)); };
    src.connect(recProc); recProc.connect(gain); gain.connect(recCtx.destination);
    $('recBtn').textContent='⏹ 停止并发送'; $('recBtn').classList.add('primary');
  }catch(e){ alert('无法打开麦克风：'+e.message+'（可改用文字或图片）'); }
}
function stopRec(){
  if(!recording) return;
  recording=false;
  try{ recProc.disconnect(); recCtx.close(); recStream.getTracks().forEach(t=>t.stop()); }catch(e){}
  $('recBtn').textContent='🎙 语音'; $('recBtn').classList.remove('primary');
  const total=recBufs.reduce((a,b)=>a+b.length,0);
  if(total<1600){ alert('录音太短，再说一次'); return; }
  if((Date.now()-recStart)>55000){ alert('语音最长 55 秒，本次已取消'); return; }
  const merged=new Float32Array(total); let off=0; for(const b of recBufs){merged.set(b,off);off+=b.length;}
  const wav=encodeWav(merged,recSr);
  const b64=bufToB64(wav);
  sendMessage(b64,true);
}
function encodeWav(samples,sr){
  const buf=new ArrayBuffer(44+samples.length*2); const v=new DataView(buf);
  const w=(o,s)=>{for(let i=0;i<s.length;i++)v.setUint8(o+i,s.charCodeAt(i));};
  w(0,'RIFF'); v.setUint32(4,36+samples.length*2,true); w(8,'WAVE'); w(12,'fmt ');
  v.setUint32(16,16,true); v.setUint16(20,1,true); v.setUint16(22,1,true);
  v.setUint32(24,sr,true); v.setUint32(28,sr*2,true); v.setUint16(32,2,true); v.setUint16(34,16,true);
  w(36,'data'); v.setUint32(40,samples.length*2,true);
  let o=44; for(let i=0;i<samples.length;i++){ const s=Math.max(-1,Math.min(1,samples[i])); v.setInt16(o,s<0?s*0x8000:s*0x7fff,true); o+=2; }
  return buf;
}
function bufToB64(buf){ let bin=''; const bytes=new Uint8Array(buf); const chunk=0x8000;
  for(let i=0;i<bytes.length;i+=chunk) bin+=String.fromCharCode.apply(null,bytes.subarray(i,i+chunk));
  return 'data:audio/wav;base64,'+btoa(bin); }
$('recBtn').onclick=toggleRec;

$('sendBtn').onclick=()=>sendMessage(null,false);
$('textInput').addEventListener('keydown',e=>{ if(e.key==='Enter'&&!e.shiftKey){ e.preventDefault(); sendMessage(null,false); } });
$('textInput').addEventListener('input',e=>{ e.target.style.height='auto'; e.target.style.height=Math.min(140,e.target.scrollHeight)+'px'; });
$('search').addEventListener('input',renderMembers);
boot();
</script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    server_version = "AmikaChatHub/1.0"

    def log_message(self, fmt: str, *args) -> None:  # noqa: ARG002
        # 只记错误，不刷屏；真正的聊天日志在 chat/<id>.jsonl
        return

    def _send_json(self, obj: dict, code: int = 200) -> None:
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _send_bytes(self, raw: bytes, ctype: str) -> None:
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:  # noqa: N802
        u = urllib.parse.urlparse(self.path)
        path = u.path
        qs = urllib.parse.parse_qs(u.query)
        try:
            if path in ("/", "/index.html"):
                self._send_bytes(HTML.encode("utf-8"), "text/html; charset=utf-8")
                return
            if path == "/api/status":
                import orchestrator as O
                b = json.loads((HERE / "board.json").read_text(encoding="utf-8"))
                tasks = b.get("tasks") if isinstance(b, dict) else b
                stat = {}
                for t in tasks or []:
                    stat[t.get("status")] = stat.get(t.get("status"), 0) + 1
                self._send_json({"ok": True, "multimodal": MM.status(),
                                 "team_members": len(O.MEMBERS), "board": stat,
                                 "server_time": _now()})
                return
            if path == "/api/members":
                self._send_json({"ok": True, "members": _members()})
                return
            if path == "/api/history":
                mid = (qs.get("member") or [""])[0]
                if not mid:
                    self._send_json({"ok": False, "error": "缺少 member"}, 400)
                    return
                self._send_json({"ok": True, "member": mid, "messages": load_history(mid, limit=120)})
                return
            if path == "/api/audio":
                name = (qs.get("name") or [""])[0]
                # 兼容 /api/audio/<file> 与 ?name=<file>
                self._serve_audio(name)
                return
            if path.startswith("/api/audio/"):
                name = urllib.parse.unquote(path[len("/api/audio/"):])
                self._serve_audio(name)
                return
            if path == "/api/file":
                # 只允许下载老板直聊台上传并落盘到 ATTACH_DIR 的文件，防目录穿越
                raw_path = (qs.get("path") or [""])[0]
                try:
                    rp = Path(raw_path).resolve()
                    base = MM.ATTACH_DIR.resolve()
                except Exception:  # noqa: BLE001
                    self._send_json({"ok": False, "error": "文件不可用"}, 404)
                    return
                if not rp.is_file() or base not in rp.parents or rp.stat().st_size > MAX_FILE_BYTES:
                    self._send_json({"ok": False, "error": "文件不可用"}, 404)
                    return
                raw = rp.read_bytes()
                ctype = mimetypes.guess_type(str(rp))[0] or "application/octet-stream"
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Content-Disposition",
                                 "attachment; filename*=UTF-8''" + urllib.parse.quote(rp.name))
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(raw)
                return
            if path == "/api/attachment":
                p = Path((qs.get("path") or [""])[0])
                if not p.exists() or not MM._allowed_image(p):
                    self._send_json({"ok": False, "error": "文件不可用"}, 404)
                    return
                ctype = mimetypes.guess_type(str(p))[0] or "application/octet-stream"
                self._send_bytes(p.read_bytes(), ctype)
                return
            self._send_json({"ok": False, "error": "not found"}, 404)
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            self._send_json({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, 500)

    def _serve_audio(self, name: str) -> None:
        safe = Path(name).name
        p = V.OUTBOX / safe
        if not safe.lower().endswith(".wav") or not p.exists():
            self._send_json({"ok": False, "error": "音频不存在"}, 404)
            return
        self._send_bytes(p.read_bytes(), "audio/wav")

    def do_POST(self) -> None:  # noqa: N802
        u = urllib.parse.urlparse(self.path)
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_BODY:
                self._send_json({"ok": False, "error": "请求太大（上限 22MB）"}, 413)
                return
            raw = self.rfile.read(length) if length else b"{}"
            payload = json.loads(raw.decode("utf-8") or "{}")
        except Exception as exc:  # noqa: BLE001
            self._send_json({"ok": False, "error": f"请求解析失败：{exc}"}, 400)
            return
        if u.path == "/api/chat":
            try:
                res = process_chat(payload)
                self._send_json(res, 200 if res.get("ok") else 400)
            except Exception as exc:  # noqa: BLE001
                traceback.print_exc()
                MM._journal("chat_error", err=f"{type(exc).__name__}: {exc}"[:300])
                self._send_json({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, 500)
            except SystemExit as exc:
                MM._journal("chat_error", err=f"SystemExit: {exc}"[:300])
                self._send_json({"ok": False, "error": f"SystemExit: {exc}"}, 500)
            return
        if u.path == "/api/tts":
            try:
                mid = str(payload.get("member") or "moyan")
                text = str(payload.get("text") or "")
                p = MM.speak(mid, text)
                self._send_json({"ok": True, "audio_url": "/api/audio/" + urllib.parse.quote(p.name)})
            except Exception as exc:  # noqa: BLE001
                self._send_json({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, 400)
            return
        if u.path == "/api/vision":
            try:
                raw_b64 = str(payload.get("image_base64") or "")
                raw, mime = _decode_data_url(raw_b64)
                ext = ".png" if "png" in mime else ".jpg"
                p = _save_attachment("vision", raw, ext)
                text = MM.see_image(p, str(payload.get("question") or ""), check_roots=False)
                info = MM._analyze_image(p)
                self._send_json({"ok": True, "summary": MM.image_summary(info), "text": text, "path": str(p)})
            except Exception as exc:  # noqa: BLE001
                self._send_json({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, 400)
            return
        self._send_json({"ok": False, "error": "not found"}, 404)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-open", action="store_true")
    a = ap.parse_args(argv)
    try:
        MM.ensure_profiles()
    except Exception as exc:  # noqa: BLE001
        print(f"[warn] 嗓音卡初始化失败：{exc}", file=sys.stderr)
    httpd = ThreadingHTTPServer((a.host, a.port), Handler)
    url = f"http://{a.host if a.host != '0.0.0.0' else '127.0.0.1'}:{a.port}/"
    print(f"青龙研发组直聊台已启动：{url}")
    if not a.no_open:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())