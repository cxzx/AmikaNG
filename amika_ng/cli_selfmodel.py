"""CLI 自研模型与深度思考命令组（从 cli.py 抽出，架构优化 ADR-006 第二阶段）。

包含：Amika 自研 AI 模型（cmd_selfmodel）与正常模式深度思考（cmd_think）。
仅依赖标准库、config.load_config 与 cli_util._cli_router；能力模块按需惰性导入。
cli.py 以 re-export 方式保留名称（build_parser 与既有测试无需改动）。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from .cli_util import _cli_router
from .config import load_config


def cmd_think(args) -> int:
    """正常模式深度思考：多阶段规划/推演/审查/整理（0.24.0）。"""
    from . import deepthink as dt
    config = load_config(args.config)
    as_json = bool(getattr(args, "json", False))
    mode_override = getattr(args, "mode", None)
    text = " ".join(getattr(args, "text", None) or []).strip()
    if getattr(args, "status", False) or not text:
        st = dt.deep_think_status(config, mode_override=mode_override)
        if as_json:
            print(json.dumps(st, ensure_ascii=False, indent=2))
        else:
            print(dt.format_deep_think_status(st))
        return 0
    router = _cli_router(config)
    if router is None:
        msg = "没有可用的推理后端（检查 config 的 providers / selfmodel / supermode）"
        print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False) if as_json else "错误: " + msg,
              file=sys.stderr if not as_json else sys.stdout)
        return 1
    try:
        res = dt.run_deep_think(text, config=config, backend=router, depth=getattr(args, "depth", None),
                                show_stages=bool(getattr(args, "trace", False)) or as_json)
    finally:
        try:
            router.close()
        except Exception:
            pass
    if as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
    else:
        print(res.get("answer") or "")
        if res.get("error"):
            print("错误: " + str(res["error"]), file=sys.stderr)
        if getattr(args, "trace", False):
            for s in res.get("stages") or []:
                print(f"[{s.get('stage')}] ok={s.get('ok')} {s.get('elapsed_ms')}ms {s.get('content') or ''}")
    return 0 if res.get("ok") else 1



def cmd_selfmodel(args) -> int:
    """Amika 自研 AI 模型：status / train / chat / ask / evolve / evolve-code。"""
    from . import selfmodel as sm
    from .selfmodel import evolve as ev, train as tr
    config = load_config(args.config)
    action = args.sm_action
    as_json = bool(getattr(args, "json", False))
    if action in ("speech-asr", "speech-asr-train", "speech-asr-transcribe"):
        from .selfmodel.speech_asr import AmikaSpeechAsr, asr_status, train_asr
        asr_dir = getattr(args, "asr_dir", None) or "data/speech_multi/pro_asr"
        if action == "speech-asr":
            st = asr_status(asr_dir)
            print(json.dumps(st, ensure_ascii=False, indent=2) if as_json else
                  (f"自研 ASR: {'✓' if st.get('ok') else '✗'} {st.get('engine')} "
                   f"参数 {st.get('params')} 词表 {st.get('vocab_size')} eval_CER {st.get('eval_cer')}"))
            return 0
        if action == "speech-asr-train":
            corpus = getattr(args, "corpus", None) or "data/speech_multi/corpus_all"
            out_dir = getattr(args, "out", None) or asr_dir
            meta = train_asr(corpus, out_dir, epochs=int(getattr(args, "epochs", None) or 12), verbose=not as_json)
            print(json.dumps(meta, ensure_ascii=False, indent=2) if as_json else
                  f"自研 ASR 训练完成: {out_dir} 行数 {meta.get('rows_train')} eval_CER {meta.get('eval_cer')}")
            return 0
        wav = getattr(args, "wav", None)
        if not wav:
            print("错误: speech-asr-transcribe 需要 --wav <wav>", file=sys.stderr)
            return 2
        m = AmikaSpeechAsr(asr_dir)
        hyp = m.transcribe_wav(wav)
        print(json.dumps({"ok": True, "wav": wav, "text": hyp}, ensure_ascii=False, indent=2) if as_json else hyp)
        return 0
    if action == "speech":
        from .selfmodel.speech import AmikaSpeech, speech_status
        text = " ".join(getattr(args, "text", None) or []).strip()
        if not text:
            st = speech_status()
            if as_json:
                print(json.dumps(st, ensure_ascii=False, indent=2))
            else:
                print("【自研声学模型（阶段1）】")
                print(f"  可用={st.get('ok')} 引擎={st.get('engine')} 参数量={st.get('params')} 权重={st.get('weights')}")
                print(f"  边界：{st.get('boundary')}")
            return 0
        model = AmikaSpeech()
        try:
            path = model.synthesize(text, out_wav=getattr(args, "out", None))
        except Exception as exc:
            print(f"错误: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 1
        info = {"ok": True, "engine": model.name, "audio": str(path), "bytes": Path(path).stat().st_size,
                "params": (model.meta or {}).get("params"), "boundary": (model.meta or {}).get("boundary")}
        if as_json:
            print(json.dumps(info, ensure_ascii=False, indent=2))
        else:
            print(f"自研声学模型已合成：{info['audio']} ({info['bytes']} 字节) | 参数 {info['params']}")
        return 0
    if action == "speech3":
        from .selfmodel.speech_corpus import AmikaSpeechMel, mel_speech_status
        text = " ".join(getattr(args, "text", None) or []).strip()
        if not text:
            st = mel_speech_status()
            if as_json:
                print(json.dumps(st, ensure_ascii=False, indent=2))
            else:
                print("【自研声学模型·阶段3 帧级声码器】")
                print(f"  可用={st.get('ok')} 引擎={st.get('engine')} 参数量={st.get('params')} 权重={st.get('weights')}")
                print(f"  边界：{st.get('boundary')}")
            return 0
        model = AmikaSpeechMel()
        try:
            path = model.synthesize(text, out_wav=getattr(args, "out", None))
        except Exception as exc:
            print(f"错误: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 1
        info = {"ok": True, "engine": model.name, "audio": str(path), "bytes": Path(path).stat().st_size,
                "params": (model.meta or {}).get("params"), "boundary": (model.meta or {}).get("boundary")}
        if as_json:
            print(json.dumps(info, ensure_ascii=False, indent=2))
        else:
            print(f"阶段3自研声码器已合成：{info['audio']} ({info['bytes']} 字节) | 参数 {info['params']}")
        return 0
    if action == "speech6":
        from .selfmodel.speech_pro import AmikaSpeechPro, pro_speech_status
        text = " ".join(getattr(args, "text", None) or []).strip()
        if not text:
            st = pro_speech_status(getattr(args, "weights", None))
            if as_json:
                print(json.dumps(st, ensure_ascii=False, indent=2))
            else:
                print(f"【自研语音·阶段6 上下文声学模型】可用={st.get('ok')} 引擎={st.get('engine')} 参数={st.get('params')} 权重={st.get('weights')}")
                print(f"  边界：{st.get('boundary')}")
            return 0
        model = AmikaSpeechPro(weights_path=getattr(args, "weights", None) or None,
                               voice=getattr(args, "voice", None))
        try:
            path = model.synthesize(text, getattr(args, "lang", "zh-CN") or "zh-CN",
                                    out_wav=getattr(args, "out", None), voice=getattr(args, "voice", None))
        except Exception as exc:
            print(f"错误: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 1
        info = {"ok": True, "engine": model.name, "audio": str(path), "bytes": Path(path).stat().st_size,
                "params": (model.meta or {}).get("params"), "boundary": (model.meta or {}).get("boundary")}
        if as_json:
            print(json.dumps(info, ensure_ascii=False, indent=2))
        else:
            print(f"阶段6自研模型已合成：{info['audio']} ({info['bytes']} 字节) | 参数 {info['params']}")
        return 0
    if action == "speech6-train":
        from .selfmodel.speech_pro import train_pro_speech
        corpus = getattr(args, "corpus", None)
        if not corpus:
            print("错误: speech6-train 需要 --corpus <语料目录>", file=sys.stderr)
            return 2
        meta = train_pro_speech(corpus, getattr(args, "out", None),
                                epochs=int(getattr(args, "epochs", None) or 60), verbose=not as_json)
        if as_json:
            print(json.dumps(meta, ensure_ascii=False, indent=2))
        else:
            print(f"阶段6训练完成：{meta['weights']} | 参数 {meta['params']} | acoustic_loss={meta['loss_acoustic']} | vocoder_loss={meta['loss_vocoder']}")
            print(f"边界：{meta.get('boundary')}")
        return 0
    if action == "speech3-eval":
        from .selfmodel.speech_eval import evaluate_model
        ev = evaluate_model(voice=getattr(args, "voice", None))
        if as_json:
            print(json.dumps(ev, ensure_ascii=False, indent=2))
        else:
            print(f"自研语音质量代理分：{ev['mean_proxy_score']}（1~5，非真人 MOS）")
            print(f"边界：{ev['boundary']}")
        return 0
    if action == "speech3-auto":
        from .selfmodel.speech_eval import auto_train
        rep = auto_train(getattr(args, "corpus", None), getattr(args, "out", None),
                         target_score=float(getattr(args, "target_score", 4.0) or 4.0),
                         max_rounds=int(getattr(args, "max_rounds", 4) or 4),
                         epochs_first=int(getattr(args, "epochs", None) or 30),
                         deploy_builtin=bool(getattr(args, "deploy_builtin", False)),
                         verbose=not as_json)
        if as_json:
            print(json.dumps(rep, ensure_ascii=False, indent=2))
        else:
            print(f"自研语音自动迭代：最佳代理分 {rep['best_score']} / 目标 {rep['target_score']} | 达标={rep['reached_target']} | 最佳权重 {rep['weights']}")
            print(f"边界：{rep['boundary']}")
        return 0
    if action == "speech3-train":
        from .selfmodel.speech_corpus import train_mel_speech
        meta = train_mel_speech(getattr(args, "corpus", None), getattr(args, "out", None),
                                epochs=int(getattr(args, "epochs", None) or 80), verbose=not as_json)
        if as_json:
            print(json.dumps(meta, ensure_ascii=False, indent=2))
        else:
            print(f"阶段3训练完成：{meta['weights']} | 参数 {meta['params']} | acoustic_loss={meta['loss_acoustic']} | vocoder_loss={meta['loss_vocoder']}")
        return 0
    if action == "speech-train":
        from .selfmodel.speech import train_speech_model
        meta = train_speech_model(getattr(args, "out", None), epochs=int(getattr(args, "epochs", None) or 260),
                                  verbose=not as_json)
        if as_json:
            print(json.dumps(meta, ensure_ascii=False, indent=2))
        else:
            print(f"自研声学模型训练完成：{meta['weights']} | 参数 {meta['params']} | acoustic_loss={meta['loss_acoustic']} | vocoder_loss={meta['loss_vocoder']}")
        return 0
    if action == "supertrain":
        from .supertrain import train_supermodel
        rep = train_supermodel(config, distill_steps=int(getattr(args, "steps", None) or 160),
                               finetune_steps=200, target_val_loss=0.38, max_rounds=2,
                               verbose=not as_json)
        if as_json:
            print(json.dumps(rep, ensure_ascii=False, indent=2, default=str))
        else:
            best = rep.get("best") or {}
            print(f"超模训练完成：轮数 {len(rep.get('rounds') or [])} | 验证损失 {best.get('val_loss')} | "
                  f"参数 {best.get('params')} | 报告 {((config.get('selfmodel') or {}).get('store_dir') or 'data/supermodel')}/supertrain_report.json")
        return 0
    if action == "status":
        brain = sm.AmikaBrain(config, router=None)
        st = brain.status()
        st["history"] = ev.read_history(tr.model_paths(config)["dir"], limit=10)
        if as_json:
            print(json.dumps(st, ensure_ascii=False, indent=2))
            return 0
        be = st.get("backend") or {}
        print("【Amika 自研模型】")
        print(f"  模式: {st.get('mode')}  enabled={st.get('enabled')}  已训练={st.get('self_ready')}")
        print(f"  存储目录: {st.get('store_dir')}")
        if be.get("loaded"):
            print(f"  模型: {be.get('model_id')}  参数={be.get('params')}  词表={be.get('vocab_size')}  层数={be.get('n_layers')}  头数={be.get('n_heads')}  上下文={be.get('max_seq')}")
            print(f"  训练步数={be.get('steps')}  验证损失={be.get('val_loss')}  实现={be.get('origin')}")
        else:
            print(f"  状态: {be.get('last_error') or '未训练'}")
        for h in st["history"][-5:]:
            print(f"  历史: {h.get('time')} {h.get('kind')}/{h.get('status')} prev={h.get('prev_val')} new={h.get('new_val')} {h.get('summary') or h.get('goal') or ''}")
        return 0
    if action == "train":
        steps = args.steps or int(((config.get("selfmodel") or {}).get("train") or {}).get("steps") or 900)
        summary = tr.train_from_config(config, steps=steps, fresh=bool(args.fresh), verbose=not as_json)
        if as_json:
            print(json.dumps(summary, ensure_ascii=False, indent=2))
            return 0
        print(f"训练完成: 参数 {summary['params']} 词表 {summary['vocab_size']} 验证损失 {summary['val_loss']:.4f} 用时 {summary['elapsed_s']}s → {summary['model_path']}")
        return 0
    if action == "chat":
        text = " ".join(args.text or []).strip()
        images = list(getattr(args, "image", None) or [])
        if not text and not images:
            print("错误: 请提供对话内容，例如: amika-ng selfmodel chat \"你是谁\"，或加 --image 图片路径")
            return 1
        sc = dict(config.get("selfmodel") or {})
        backend = sm.SelfModelBackend("amika", sc, full_config=config)
        if images:
            content = [{"type": "text", "text": text or "请识别这张图片"}]
            content += [{"type": "image_url", "image_url": {"url": p}} for p in images]
            res = backend.chat([{"role": "user", "content": content}],
                               max_tokens=args.max_tokens or 128,
                               temperature=0.0 if args.greedy else args.temperature)
            raw = getattr(res, "raw", None) or {}
            print(res.content)
            print(f"[model={res.model} multimodal={raw.get('multimodal')} condition={str(raw.get('image_condition') or '')[:80]} logprob={raw.get('mean_logprob')}]")
            return 0
        if args.raw:
            out = backend.answer(text, temperature=0.0 if args.greedy else args.temperature, max_new_tokens=args.max_tokens)
            print(out["text"])
            print(f"(raw) logprob={out['mean_logprob']:.3f} tokens={out['tokens']} latency={out['latency_ms']}ms finish={out['finish']}")
            return 0
        router = _cli_router(config) if not args.no_router else None
        brain = sm.AmikaBrain(config, router=router, backend=backend)
        if args.mode:
            brain.sc["mode"] = args.mode
        res = brain.chat([{"role": "user", "content": text}], max_tokens=args.max_tokens, temperature=args.temperature)
        raw = getattr(res, "raw", None) or {}
        print(res.content)
        print(f"[model={res.model} source={raw.get('source', 'router')} logprob={raw.get('mean_logprob')}]")
        if router is not None:
            try:
                router.close()
            except Exception:
                pass
        return 0
    if action == "evolve":
        steps = args.steps
        router = _cli_router(config) if getattr(args, "research", False) else None
        if getattr(args, "research", False):
            rec = ev.self_research_evolve(config, router=router, steps=steps, verbose=not as_json)
        else:
            rec = ev.evolve_data(config, steps=steps, verbose=not as_json)
        if router is not None:
            try:
                router.close()
            except Exception:
                pass
        if as_json:
            print(json.dumps(rec, ensure_ascii=False, indent=2, default=str))
        else:
            print(f"自进化: {rec.get('status')}  val {rec.get('prev_val')} → {rec.get('new_val')}  steps={rec.get('steps')}")
            if rec.get("self_research"):
                sr = rec["self_research"]
                print(f"  自科研: 失败样本 {sr.get('failures')} 条，合成对话 {sr.get('pairs')} 条；假设：{sr.get('hypothesis')}")
        return 0 if rec.get("status") != "train_error" else 1
    if action == "distill":
        import re as _re
        from .selfmodel import distill as di
        src = getattr(args, "file", None)
        sources = [src] if src else []
        topics_raw = getattr(args, "topics", None) or " ".join(args.text or []).strip()
        topics = [t.strip() for t in _re.split(r"[,，;；\n]+", topics_raw) if t.strip()] if topics_raw else []
        if not sources and not topics:
            print("错误: 请提供教师数据文件/目录（--file），或用 --topics \"主题1,主题2\" 让配置的教师模型合成数据")
            return 1
        router = None
        teacher_provider = getattr(args, "teacher", None)
        if topics and not teacher_provider and not getattr(args, "no_router", False):
            router = _cli_router(config)
            if router is None:
                print("提示: 当前配置没有可用的教师模型后端，已跳过主题合成（可用 --teacher copilot / --teacher deepseek-web 指定教师，或只用 --file）", file=sys.stderr)
        try:
            rec = di.distill_data(
                config, sources=sources or None, synthesize_topics=topics or None, router=router,
                pairs_per_topic=int(getattr(args, "pairs", None) or 3),
                steps=args.steps, dry_run=bool(getattr(args, "dry_run", False)),
                verbose=not as_json, model=getattr(args, "teacher_model", None),
                teacher_provider=teacher_provider,
                teacher_thinking=getattr(args, "teacher_thinking", None),
            )
        except di.DistillError as exc:
            print(f"错误: {exc}", file=sys.stderr)
            return 1
        finally:
            if router is not None:
                try:
                    router.close()
                except Exception:
                    pass
        if as_json:
            print(json.dumps(rec, ensure_ascii=False, indent=2, default=str))
        else:
            for line in di.distill_summary_lines(rec):
                print(line)
        return 0 if rec.get("status") != "train_error" else 1
    if action == "teachers":
        from .selfmodel import teacher as teacher_mod
        rows = teacher_mod.teacher_catalog()
        filt = teacher_mod.canonical_provider(getattr(args, "teacher", None) or "")
        if filt:
            rows = [r for r in rows if r["provider"] == filt]
        if as_json:
            print(json.dumps(rows, ensure_ascii=False, indent=2))
            return 0
        cur = ""
        for r in rows:
            if r["provider_label"] != cur:
                cur = r["provider_label"]
                print(f"\n【{cur}】")
            extra = []
            if r.get("thinking_levels"):
                extra.append("思考强度: " + "/".join(r["thinking_levels"]))
            if r.get("credits"):
                extra.append("消耗 Copilot Credits")
            if r.get("tone"):
                extra.append(f"tone={r['tone']}")
            print(f"  {r['model']:<24} {r['label']}  ({'; '.join(extra)})")
        print("\n蒸馏示例: amika-ng selfmodel distill --teacher copilot --teacher-model claude-opus-5.5 --topics \"图文识别,定价策略\" --pairs 3")
        print("          amika-ng selfmodel distill --teacher deepseek-web --teacher-model deepseek-reasoner --topics \"现金流管理\" --pairs 3")
        return 0
    if action == "evolve-code":
        goal = " ".join(args.text or []).strip()
        if not goal:
            print("错误: 请给出改进目标，例如: amika-ng selfmodel evolve-code \"增加词表统计命令\"")
            return 1
        router = _cli_router(config)
        if router is None:
            print("错误: 代码进化需要可用的推理后端（配置 providers）")
            return 1
        rec = ev.evolve_code(config, goal, router=router, apply=bool(args.apply), test=bool(args.test),
                             tests=args.tests or "tests", store_dir=None, verbose=not as_json)
        try:
            router.close()
        except Exception:
            pass
        if as_json:
            print(json.dumps(rec, ensure_ascii=False, indent=2, default=str))
        else:
            print(f"代码进化: {rec.get('status')}  {rec.get('summary') or rec.get('error') or ''}")
            if rec.get("proposal_path"):
                print(f"  提案: {rec['proposal_path']}")
            if rec.get("errors"):
                print("  校验问题: " + "；".join(rec["errors"]))
            if rec.get("sandbox_tail"):
                print("  沙盒测试输出（末尾）:\n" + rec["sandbox_tail"])
            if rec.get("backup_dir"):
                print(f"  已备份原文件到: {rec['backup_dir']}")
        return 0 if rec.get("status") in ("proposed", "applied", "no_change") else 1
    print("错误: 未知的 selfmodel 动作")
    return 1

