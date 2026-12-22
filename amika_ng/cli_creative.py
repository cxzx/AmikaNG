"""CLI 创作命令组（从 cli.py 抽出，架构优化 ADR-006 第一步）。

包含：图像生成(image)、语音工作室(voice)、设计(design)、故事(story)、CAD(cad)。
仅依赖 config.load_config / config.resolve_config_path 与标准库，其余能力模块按需惰性导入；
cli.py 以 re-export 方式保留对外的 cmd_* 名称（build_parser 与既有测试无需改动）。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from .config import load_config, resolve_config_path


def cmd_image(args) -> int:
    """图像生成（dsh-image-gen 能力）：status / generate / batch / edit。"""
    from . import image_gen as ig
    config = load_config(args.config)
    action = args.img_action
    out_dir = None
    if getattr(args, "out_dir", None):
        out_dir = str(resolve_config_path(config, args.out_dir))
    try:
        if action == "status":
            out = ig.status(config)
        elif action == "generate":
            prompt = " ".join(args.prompt or []).strip()
            if not prompt:
                raise ig.ImageGenError("请提供提示词")
            out = ig.generate_images(prompt, count=int(args.count or 1), size=args.size, provider=args.provider,
                                     model=args.model, config=config, output_dir=out_dir)
        elif action == "batch":
            prompts = [str(p).strip() for p in (args.prompt or []) if str(p).strip()]
            if getattr(args, "prompts_file", None):
                raw = Path(args.prompts_file).expanduser().read_text(encoding="utf-8", errors="replace")
                try:
                    loaded = json.loads(raw)
                    if isinstance(loaded, list):
                        prompts.extend(str(x) for x in loaded if str(x).strip())
                except Exception:
                    prompts.extend(line.strip() for line in raw.splitlines() if line.strip())
            if not prompts:
                raise ig.ImageGenError("请提供提示词，或用 --prompts-file 指定每行一条的文本/JSON 数组")
            out = ig.generate_batch(prompts, size=args.size, provider=args.provider, model=args.model,
                                    config=config, output_dir=out_dir)
        elif action == "edit":
            prompt = " ".join(args.prompt or []).strip()
            if not prompt:
                raise ig.ImageGenError("请提供改图提示词")
            image = getattr(args, "image", None)
            if not image:
                raise ig.ImageGenError("edit 需要 --image <参考图片路径>")
            out = ig.edit_image(prompt, Path(image).expanduser().resolve(), count=int(args.count or 1), size=args.size,
                                provider=args.provider, model=args.model, config=config, output_dir=out_dir)
        else:
            raise ig.ImageGenError(f"未知操作: {action}")
    except ig.ImageGenError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    if action == "status":
        print(f"图像生成: 提供商={out.get('provider')} 模型={out.get('model') or '(按提供商默认)'} "
              f"Key={'✓' if out.get('api_key_configured') else '✗'} 输出={out.get('output_dir')}")
        ready = out.get("providers_ready") or {}
        print("可用: " + ", ".join(k for k, v in ready.items() if v))
    elif action == "batch":
        print(f"批量生成: 成功 {out.get('succeeded')}/{out.get('requested')} 条提示词")
        for it in out.get("items") or []:
            if it.get("ok"):
                for im in it.get("images") or []:
                    print(f"  ✓ {im['path']}  {im.get('width')}x{im.get('height')}  {im.get('bytes')}B")
            else:
                print(f"  ✗ {it.get('prompt')}: {it.get('error')}")
    else:
        print(f"生成成功: 提供商={out.get('provider')} 模型={out.get('model')} 张数={out.get('count')} 尺寸={out.get('size')}")
        for im in out.get("images") or []:
            print(f"  - {im['path']}  {im.get('width')}x{im.get('height')}  {im.get('bytes')}B")
    return 0


def cmd_voice(args) -> int:
    """语音工作室（VoiceStudio 后端 + 本地回退）：status / voices / speech / transcribe / profile。"""
    from . import voice_studio as vs
    config = load_config(args.config)
    action = args.voice_action
    try:
        if action == "status":
            out = vs.status(config)
        elif action == "voices":
            client = vs.VoiceStudioClient(config)
            obj = client.voices()
            rows = obj.get("voices") if isinstance(obj, dict) else obj
            out = {"backend": client.base_url, "voices": rows if isinstance(rows, list) else list((rows or {}).values()),
                   "profiles": vs.list_profiles(config)}
        elif action == "speech":
            text = " ".join(args.text or []).strip() or getattr(args, "text_value", "") or ""
            if not text:
                raise vs.VoiceStudioError("请提供要合成的文本")
            out_path = Path(args.out).expanduser().resolve() if args.out else None
            out = vs.synthesize(text, voice=args.voice, model=args.model, lang=args.lang, response_format=args.format or "wav",
                                speed=args.speed, backend=args.backend, out_path=out_path, config=config)
        elif action == "transcribe":
            audio = args.audio or (args.text[0] if args.text else None)
            if not audio:
                raise vs.VoiceStudioError("请提供要转写的音频路径（--audio 文件，或作为位置参数）")
            out = vs.transcribe(Path(audio).expanduser().resolve(), model=args.model or "whisper-1",
                                response_format=args.format or "verbose_json", language=args.transcribe_lang or None,
                                backend=args.backend, config=config)
        elif action == "profile":
            pa = args.profile_action or "list"
            if pa == "list":
                out = {"profiles": vs.list_profiles(config)}
            elif pa == "add":
                if not args.profile_name or not args.voice_id:
                    raise vs.VoiceStudioError("profile add 需要 --profile-name 与 --voice-id")
                out = {"ok": True, "profile": vs.add_profile(args.profile_name, args.voice_id,
                                                             model=args.model or "tts-1",
                                                             description=args.description or "", config=config)}
            elif pa == "remove":
                if not args.profile_name:
                    raise vs.VoiceStudioError("profile remove 需要 --profile-name")
                out = {"ok": vs.remove_profile(args.profile_name, config=config), "name": args.profile_name}
            else:
                raise vs.VoiceStudioError(f"未知 profile 操作: {pa}")
        else:
            raise vs.VoiceStudioError(f"未知操作: {action}")
    except vs.VoiceStudioError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    if action == "status":
        be = out.get("backend") or {}
        print(f"VoiceStudio: {out.get('base_url')} {'✓ 可达' if be.get('reachable') else '✗ 不可达'}"
              + (f"（{be.get('error')}）" if be.get("error") else ""))
        if be.get("voices"):
            print("  VoiceStudio 声音: " + ", ".join(str(v) for v in be["voices"][:20]))
        loc = out.get("local") or {}
        print(f"  本地回退 TTS: {'✓' if (loc.get('tts') or {}).get('available') else '✗'} | ASR: {'✓' if (loc.get('asr') or {}).get('available') else '✗'}")
        print(f"  声音档案: {len(out.get('profiles') or [])} 个 | 输出: {out.get('output_dir')}")
    elif action == "voices":
        rows = out.get("voices") or []
        print(f"VoiceStudio 声音（{len(rows)}）:")
        for r in rows:
            if isinstance(r, dict):
                print(f"  - {r.get('id') or r.get('voice_id') or r.get('name')}: {r.get('name') or ''} {r.get('description') or ''}".rstrip())
            else:
                print(f"  - {r}")
        if out.get("profiles"):
            print("本地声音档案: " + ", ".join(f"{p['name']}→{p['voice_id']}" for p in out["profiles"]))
    elif action == "speech":
        print(f"语音合成成功（{out.get('backend')}）: {out.get('audio')} "
              f"{out.get('bytes')}B {out.get('duration_s') or '?'}s")
        if out.get("fallback_reason"):
            print(f"  回退原因: {out['fallback_reason']}", file=sys.stderr)
    elif action == "transcribe":
        print(f"转写完成（{out.get('backend')}）: {out.get('text')}")
        if out.get("fallback_reason"):
            print(f"  回退原因: {out['fallback_reason']}", file=sys.stderr)
    else:
        if "profile" in out:
            p = out["profile"]
            print(f"已保存声音档案: {p['name']} → {p['voice_id']} ({p.get('model')})")
        elif "profiles" in out:
            rows = out["profiles"] or []
            print(f"声音档案（{len(rows)}）:")
            for p in rows:
                print(f"  - {p['name']} → {p['voice_id']} ({p.get('model')}) {p.get('description') or ''}".rstrip())
        else:
            print("已删除声音档案" if out.get("ok") else "未找到该声音档案")
    return 0


def cmd_design(args) -> int:
    """设计工作台（dsh-design-studio 能力）：kinds/guide/tokens/frames/scaffold/lint/list/status。"""
    from . import design_studio as ds
    config = load_config(args.config)
    action = args.design_action
    try:
        if action == "kinds":
            out = {"kinds": ds.list_kinds()}
        elif action == "guide":
            out = ds.design_guide(args.kind or "web", include_skill=not args.no_skill, max_chars=args.max_chars or 14000)
        elif action == "tokens":
            txt = ds.tokens_css(args.variant or "default")
            out = {"variant": args.variant or "default", "text": txt, "length": len(txt)}
        elif action == "frames":
            out = {"frames": ds.list_frames()}
        elif action == "scaffold":
            if not args.name:
                raise ds.DesignStudioError("请提供设计工程名称")
            out = ds.scaffold_project(args.name, kind=args.kind, width=args.width, height=args.height,
                                      title=args.title, config=config, force=args.force)
        elif action == "lint":
            if args.project:
                out = ds.lint_project(args.project, config=config)
            elif args.html:
                out = ds.lint_html(args.html, kind=args.kind)
            else:
                target = args.path or args.name
                if not target:
                    raise ds.DesignStudioError("lint 需要 --project 名称、--path 文件或 --html 文本")
                p = Path(target).expanduser()
                if p.is_file():
                    out = ds.lint_html(p, kind=args.kind)
                else:
                    out = ds.lint_project(target, config=config)
        elif action == "list":
            out = {"projects": ds.list_projects(config)}
        elif action == "status":
            out = ds.status(config)
        else:
            raise ds.DesignStudioError(f"未知操作: {action}")
    except ds.DesignStudioError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    if action == "kinds":
        for k in out["kinds"]:
            print(f"  {k['kind']:<14} {k['label']:<14} {k['width']}x{k['height']}  references/{k['reference']}")
    elif action == "guide":
        print(f"界面类型: {out['kind']}（{out['label']}，建议 {out['width']}x{out['height']}，参考 {out['reference']}）\n")
        print(out["text"])
        if out.get("truncated"):
            print("\n（内容过长已截断，可用 --max-chars 调大）", file=sys.stderr)
    elif action == "tokens":
        print(out["text"])
    elif action == "frames":
        print("随包设备框文件: " + (", ".join(out["frames"]) or "（无）"))
    elif action == "scaffold":
        print(f"已创建设计工程「{out['title']}」[{out['kind_label']} {out['width']}x{out['height']}]")
        print(f"  目录: {out['project_dir']}")
        print(f"  入口: {out['index']}")
        print("  文件: " + ", ".join(out["files"]))
    elif action == "lint":
        files = out.get("files")
        if files is not None:
            print(f"设计工程检查: {'✓ 通过' if out.get('ok') else '✗ 有错误'} | HTML {out.get('html_count')} 个 | "
                  f"错误 {out.get('errors')} 警告 {out.get('warnings')}")
            items = files
        else:
            print(f"HTML 检查: {'✓ 通过' if out.get('ok') else '✗ 有错误'} | 错误 {len(out.get('errors') or [])} 警告 {len(out.get('warnings') or [])}")
            items = [out]
        for r in items:
            label = r.get("file") or "(内联 HTML)"
            print(f"  {label}")
            for e in r.get("errors") or []:
                print(f"    [错误] {e}")
            for w in r.get("warnings") or []:
                print(f"    [警告] {w}")
    elif action == "list":
        rows = out.get("projects") or []
        print(f"设计工程（{len(rows)}）:")
        for p in rows:
            print(f"  - {p.get('name')} [{p.get('kind')} {p.get('width')}x{p.get('height')}] {p.get('project_dir')}")
    else:
        print(f"设计工作台: 技能目录 {'✓' if out.get('skill_exists') else '✗'} {out.get('skill_dir')}")
        print(f"  规范 {len(out.get('references') or [])} 篇 | 界面类型 {len(out.get('kinds') or [])} 种 | 模板变量 {', '.join(out.get('tokens_variants') or [])}")
        print(f"  工程 {out.get('projects')} 个 | 输出 {out.get('output_dir')}")
    return 0


def cmd_story(args) -> int:
    """故事创作（inkos 能力）：项目/大纲/逐章写作/审稿/改写/导出。"""
    from . import inkos_story as st
    config = load_config(args.config)
    action = args.story_action
    name = (args.name or "").strip()
    try:
        if action == "genres":
            out = {"genres": st.genres()}
        elif action == "list":
            out = {"projects": st.list_projects(config)}
        elif action == "create":
            if not name:
                raise st.StoryError("请提供书名")
            out = st.create_project(name, genre=args.genre or "", premise=args.premise or "",
                                    target_chapters=args.target_chapters or 10,
                                    target_chars=args.target_chars, config=config, force=args.force)
        elif action == "status":
            if not name:
                raise st.StoryError("请提供项目名")
            out = st.story_status(name, config)
        elif action == "outline":
            if not name:
                raise st.StoryError("请提供项目名")
            out = st.plan_outline(name, chapters=args.chapters, config=config, force=args.force)
        elif action == "outline-set":
            if not name or not args.outline_file:
                raise st.StoryError("outline-set 需要项目名与 --outline-file")
            text = sys.stdin.read() if args.outline_file == "-" else Path(args.outline_file).expanduser().read_text(encoding="utf-8")
            out = st.set_outline(name, text, config=config)
        elif action == "style":
            if not name or not args.style_file:
                raise st.StoryError("style 需要项目名与 --style-file")
            text = sys.stdin.read() if args.style_file == "-" else Path(args.style_file).expanduser().read_text(encoding="utf-8")
            out = st.set_style_rules(name, text, config=config)
        elif action == "write":
            if not name:
                raise st.StoryError("请提供项目名")
            out = st.write_chapter(name, args.chapter, instructions=args.instructions or "", config=config,
                                   word_count=args.word_count)
        elif action == "review":
            if not name or not args.chapter:
                raise st.StoryError("review 需要项目名与 --chapter N")
            out = st.review_chapter(name, args.chapter, focus=args.focus or "", config=config)
        elif action == "rewrite":
            if not name or not args.chapter:
                raise st.StoryError("rewrite 需要项目名与 --chapter N")
            out = st.rewrite_chapter(name, args.chapter, instructions=args.instructions or "", config=config,
                                     word_count=args.word_count)
        elif action == "export":
            if not name:
                raise st.StoryError("请提供项目名")
            out = st.export_story(name, fmt=args.fmt or "txt",
                                  output=str(Path(args.out).expanduser().resolve()) if args.out else None,
                                  include_outline=args.include_outline, config=config)
        else:
            raise st.StoryError(f"未知操作: {action}")
    except st.StoryError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"错误: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    if action == "genres":
        for g in out["genres"]:
            print(f"  {g['name']}: {g['hint']}")
    elif action == "list":
        rows = out.get("projects") or []
        print(f"故事项目（{len(rows)}）:")
        for p in rows:
            print(f"  - {p['title']} [{p.get('genre') or '未分类'}] {p['chapter_count']} 章 / {p['total_words']} 字"
                  f" | 大纲 {'✓' if p.get('has_outline') else '✗'}")
    elif action == "create":
        print(f"已创建故事项目《{out['title']}》（标识 {out['name']}，目标 {out['target_chapters']} 章）")
        print(f"  目录: {out['project_dir']}")
        print(f"  下一步: amika_ng story outline {out['name']}  →  amika_ng story write {out['name']}")
    elif action == "status":
        print(f"《{out['title']}》 [{out.get('genre') or '未分类'}] {out['chapters']} 章 / {out['total_words']} 字 "
              f"| 大纲 {out['outline_chapters']}/{out['target_chapters']} 章 | 下一章 {out['next_chapter']}")
        if out.get("latest_review"):
            lr = out["latest_review"]
            print(f"  最近审稿: 第 {lr.get('number')} 章 评分 {lr.get('score')} → {lr.get('path')}")
    elif action == "outline":
        print(f"已生成《{out.get('title')}》大纲: {out.get('outline_path')}（{out.get('chars')} 字，识别 {out.get('chapters_detected')} 章）")
        for c in out.get("chapters") or []:
            print(f"  第{c['number']}章 {c.get('title') or ''}".rstrip())
    elif action == "outline-set":
        print(f"已写入大纲: {out.get('outline_path')}（识别 {out.get('chapters_detected')} 章）")
    elif action == "style":
        print(f"已更新文风规则: {out.get('style_path')}（{out.get('chars')} 字）")
    elif action == "write":
        print(f"已写第 {out['number']} 章 {out.get('title') or ''}（{out['words']} 字）→ {out['path']}")
        print(f"  预览: {out.get('preview')}")
    elif action == "review":
        print(f"第 {out['number']} 章审稿评分: {out.get('score') if out.get('score') is not None else '未给出'} | 已保存: {out.get('path')}\n")
        print(out.get("review") or "")
    elif action == "rewrite":
        print(f"已改写第 {out['number']} 章（{out['words']} 字）→ {out['path']}；原稿备份 {out.get('backup')}")
    elif action == "export":
        print(f"已导出 {out.get('format')}（{out['chapters']} 章 / {out['words']} 字）→ {out['path']}")
    return 0


def cmd_cad(args) -> int:
    """CAD 图纸（NewbimAI-CADViewer 能力）：状态/读图/图层/图块/文字/测量/对比/导出/打开。"""
    from . import cad_viewer as cv
    config = load_config(args.config)
    action = args.cad_action
    pos = list(args.paths or [])
    try:
        if action == "status":
            out = cv.status(config)
        elif action == "doctor":
            out = cv.doctor(config)
        elif action == "summary":
            if not pos:
                raise cv.CADViewerError("请提供图纸路径")
            out = cv.summary(pos[0], config)
        elif action == "readout":
            if not pos:
                raise cv.CADViewerError("请提供图纸路径")
            out = cv.readout(pos[0], limit=args.limit or 500, config=config)
        elif action == "layers":
            if not pos:
                raise cv.CADViewerError("请提供图纸路径")
            out = cv.layers(pos[0], include_all=bool(args.all), config=config)
        elif action == "blocks":
            if not pos:
                raise cv.CADViewerError("请提供图纸路径")
            out = cv.blocks(pos[0], min_ref=args.min_ref or 0, limit=args.limit or 200, config=config)
        elif action == "text":
            if not pos:
                raise cv.CADViewerError("请提供图纸路径")
            out = cv.text_info(pos[0], find=args.find or "", layer=args.layer or "", limit=args.limit or 100, config=config)
        elif action == "stats":
            if not pos:
                raise cv.CADViewerError("请提供图纸路径")
            out = cv.get_stats(pos[0], config)
        elif action == "measure":
            kind = args.kind or (pos[0] if pos else "")
            points = args.points or (pos[1] if len(pos) > 1 else "")
            out = cv.measure(kind, points)
        elif action == "compare":
            base = args.base or (pos[0] if pos else "")
            target = args.target or (pos[1] if len(pos) > 1 else "")
            if args.target and len(pos) >= 1 and not args.base:
                base = args.base or pos[0]
            if not base or not target:
                raise cv.CADViewerError("compare 需要两份图纸路径（base target），或 --base/--target")
            out = cv.compare(base, target, config, tolerance=args.tolerance if args.tolerance is not None else 0.001,
                             max_changes=args.max_changes or 5000)
        elif action == "export":
            if not pos:
                raise cv.CADViewerError("请提供图纸路径")
            out = cv.export_drawing(pos[0], fmt=args.fmt or "json", out=args.out or None, config=config)
        elif action == "open":
            if not pos:
                raise cv.CADViewerError("请提供图纸路径")
            out = cv.open_drawing(pos[0], config)
        else:
            raise cv.CADViewerError(f"未知操作: {action}")
    except cv.CADViewerError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"错误: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    if action == "status":
        print(f"CAD 图纸模块: 原生 DXF ✓ | DWG {'✓' if (out.get('capabilities') or {}).get('dwg') else '✗（需上游仓库或 CADViewer 服务）'}")
        print(f"  随包 Skill: {'✓' if out.get('skill_exists') else '✗'} {out.get('skill_dir')}")
        print(f"  CADViewer 服务: {out.get('base_url')} {'✓ 可达' if (out.get('service') or {}).get('ok') else '✗ 不可达'}")
        print(f"  Node: {out.get('node_version') or '未安装'} | 上游仓库: {out.get('repo_path') or '未配置'}")
        print(f"  降级项: {', '.join(out.get('degraded') or []) or '无'}")
    elif action == "doctor":
        print(f"CAD 自检: {'✓' if out.get('ok') else '✗'} | 降级: {', '.join(out.get('degraded') or []) or '无'}")
        for c in out.get("checks") or []:
            print(f"  {'✓' if c.get('ok') else '✗'} {c.get('check')}")
        if out.get("node_doctor_error"):
            print(f"  Node doctor 失败: {out['node_doctor_error']}")
        else:
            print(f"  {out.get('hint')}")
    elif action == "summary":
        if out.get("engine") == "node-cadviewer" and isinstance(out.get("data"), dict):
            print(json.dumps(out["data"], ensure_ascii=False, indent=2))
        elif out.get("engine") == "cadviewer-service":
            print(json.dumps(out.get("service"), ensure_ascii=False, indent=2))
        else:
            ent = out.get("entities") or {}
            print(f"《{out.get('name')}》 DXF {out.get('version')} | 实体 {ent.get('total', 0)}（INSERT {ent.get('inserts', 0)}）| 单位代码 {out.get('insunits', 0)}")
            print("  实体类型: " + ", ".join(f"{k} {v}" for k, v in list((ent.get("byType") or {}).items())[:10]))
            lt = (out.get("layers") or {}).get("top") or []
            print(f"  图层 {((out.get('layers') or {}).get('total', 0))} 个；Top: " + ", ".join(f"{x['name']}({x['entityCount']})" for x in lt[:6]))
            bt = (out.get("blocks") or {}).get("top") or []
            print(f"  图块 {((out.get('blocks') or {}).get('total', 0))} 个；Top: " + ", ".join(f"{x['name']}×{x['refCount']}" for x in bt[:6]))
            tx = out.get("text") or {}
            print(f"  文字 {tx.get('total', 0)} 条；示例: " + " / ".join(str(s) for s in (tx.get("samples") or [])[:5]))
            ext = out.get("extents")
            if ext:
                print(f"  范围: ({ext['minX']:.2f},{ext['minY']:.2f}) ~ ({ext['maxX']:.2f},{ext['maxY']:.2f})")
            for w in out.get("warnings") or []:
                print(f"  [!] {w}")
    elif action == "layers":
        rows = out.get("layers") or []
        print(f"图层（{out.get('count', len(rows))}/{out.get('totalLayers', len(rows))}）：")
        for r in rows:
            print(f"  {r.get('name'):<24} {r.get('colorHex', ''):<8} 实体 {r.get('entityCount', 0):<6}"
                  + (" [冻结]" if r.get("frozen") else "") + (" [关闭]" if r.get("off") else ""))
    elif action == "blocks":
        rows = out.get("blocks") or []
        print(f"图块（{len(rows)}）：")
        for b in rows:
            tag = f" [{b.get('anonymousKind')}]" if b.get("anonymous") else ""
            print(f"  {b.get('name')}{tag:<12} 引用 {b.get('refCount', 0):<4} 定义实体 {b.get('entityCount', 0)}")
    elif action == "text":
        print(f"文字：共 {out.get('total', 0)} 条，匹配 {out.get('matched', 0)} 条，去重 {out.get('unique', 0)} 条")
        for s in out.get("samples") or []:
            print(f"  [{s.get('layer')}] ({s.get('x', 0):.1f},{s.get('y', 0):.1f}) {s.get('text')}")
        if out.get("byLayer"):
            print("  按图层: " + ", ".join(f"{k} {v}" for k, v in out["byLayer"].items()))
    elif action == "stats":
        print(json.dumps(out, ensure_ascii=False, indent=2))
    elif action == "measure":
        if out.get("kind") == "distance":
            print(f"距离 {out['distance']}（dx {out['dx']}, dy {out['dy']}, 方位角 {out['azimuth_deg']}°）")
        elif out.get("kind") == "length":
            print(f"连续长度 {out['total_length']}（{out['segments']} 段）")
        elif out.get("kind") == "area":
            print(f"面积 {out['area']} | 周长 {out['perimeter']} | 顶点 {out['vertices']} | 质心 {out['centroid']}")
        elif out.get("kind") == "angle":
            print(f"角度 {out['angle_deg']}°（{out['radians']} rad）")
        elif out.get("kind") == "radius":
            print(f"半径 {out['radius']} | 直径 {out['diameter']} | 圆心 {out['center']}")
        else:
            print(json.dumps(out, ensure_ascii=False, indent=2))
    elif action == "compare":
        data = out.get("data") if isinstance(out.get("data"), dict) else out
        sm = (data.get("summary") or {})
        print(f"对比（{out.get('engine')}）：新增 {sm.get('added', 0)} · 删除 {sm.get('removed', 0)} · "
              f"修改 {sm.get('modified', 0)} · 未变 {sm.get('unchanged', 0)} · 未比较 {sm.get('notCompared', 0)}")
        if sm.get("truncated"):
            print("  [!] 变更数量超过上限，结果已截断")
        for w in data.get("warnings") or []:
            print(f"  [!] {w}")
    elif action == "export":
        if out.get("engine") == "node-cadviewer":
            print("上游导出完成: " + json.dumps(out.get("data"), ensure_ascii=False))
        else:
            print(f"导出成功（{out.get('format')}）: {out.get('out')} {out.get('bytes')}B")
    elif action == "open":
        if out.get("preview"):
            print(f"已生成静态预览: {out['preview']}")
            print("  " + str(out.get("note") or ""))
        elif out.get("urlMarkdown"):
            print(f"已打开: {out.get('urlMarkdown')}")
        else:
            print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0
