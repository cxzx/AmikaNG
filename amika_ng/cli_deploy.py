"""CLI 部署命令组：``amika-ng deploy <action>``（amika-deploy/v1 自研超模部署）。

动作：
  manifest  扫描模型目录生成部署清单
  plan      生成硬件自适应部署计划
  apply     落盘 deployment.json + 启动脚本 + systemd + docker-compose
  doctor    部署自检（环境/权重/端口/资源）
  serve     按部署记录启动 OpenAI 兼容网关（支持 --dry-run）
  pull      流式下载模型/运行时并校验 SHA-256
  verify    校验已落盘部署与权重摘要
  status    查看部署摘要
  uninstall 卸载生成物（可选 --purge 删除权重）
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Optional

from . import deploy as D


def _print_json(obj: Any) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2, default=str))


def _read_manifest_file(path: str) -> dict[str, Any]:
    p = Path(path).expanduser()
    if p.is_dir():
        p = p / "manifest.json"
    doc = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(doc, dict):
        raise ValueError(f"清单不是 JSON 对象: {p}")
    return doc


def _resolve_manifest(args) -> tuple[Optional[dict[str, Any]], Optional[str]]:
    """返回 (manifest, model_dir)。"""
    if getattr(args, "manifest", None):
        return _read_manifest_file(args.manifest), getattr(args, "model_dir", None)
    path = getattr(args, "path", None)
    if path:
        p = Path(path).expanduser()
        if p.is_file() and p.suffix.lower() == ".json":
            return _read_manifest_file(str(p)), getattr(args, "model_dir", None)
        if p.is_dir():
            return D.build_manifest(p, name=args.name, version=args.version,
                                    arch=getattr(args, "arch", None)), str(p)
    mdir = getattr(args, "model_dir", None)
    if mdir:
        return D.build_manifest(mdir, name=args.name, version=args.version,
                                arch=getattr(args, "arch", None)), str(mdir)
    return None, None


def cmd_deploy(args) -> int:
    act = args.action
    as_json = bool(getattr(args, "json", False))
    out_dir = getattr(args, "out", None) or ".amika-deploy"

    if act == "manifest":
        manifest, _ = _resolve_manifest(args)
        if not manifest:
            print("错误: manifest 需要 --model-dir <目录> 或位置参数目录", file=sys.stderr)
            return 2
        if as_json:
            _print_json(manifest)
        else:
            print(f"已生成清单: {manifest['name']} {manifest['version']} · schema={manifest['schema']}")
            print(f"  主模型: {manifest['model']['name']} ({manifest['model']['format']}, {manifest['model']['bytes']} bytes)")
            print(f"  文件数: {len(manifest['files'])} · 总大小: {manifest['total_bytes']} bytes")
            print(f"  摘要: {manifest['digest']}")
        return 0

    if act in ("plan", "apply"):
        manifest, model_dir = _resolve_manifest(args)
        if not manifest:
            print("错误: 需要 --manifest <json> 或 --model-dir <目录>", file=sys.stderr)
            return 2
        errs = D.validate_manifest(manifest)
        if errs:
            print("错误: 清单无效: " + "; ".join(errs), file=sys.stderr)
            return 1
        plan = D.plan_deployment(
            manifest, tier=args.tier, host_addr=args.host or D.DEFAULT_HOST, port=args.port,
            out_dir=out_dir, model_dir=model_dir, config_path=args.config,
        )
        if act == "plan":
            if as_json:
                _print_json(plan)
            else:
                print(D.format_plan(plan))
            return 0 if plan.get("ready") else 3
        res = D.write_deployment(plan, out_dir, manifest=manifest)
        if as_json:
            _print_json(res)
        else:
            print(D.format_plan(plan))
            print(f"部署文件已写入 {res['out_dir']}:")
            for f in res["written"]:
                print(f"  + {f}")
            print(f"下一步: python -m amika_ng deploy serve {res['out_dir']}")
        return 0 if plan.get("ready") else 3

    if act == "doctor":
        plan = None
        manifest = None
        model_dir = getattr(args, "model_dir", None)
        target = getattr(args, "path", None)
        if target and Path(target).expanduser().exists():
            tp = Path(target).expanduser()
            if tp.is_file() and tp.suffix.lower() == ".json":
                manifest = _read_manifest_file(str(tp))
            else:
                try:
                    doc = D.load_deployment(tp)
                    plan = doc.get("plan")
                    manifest = doc.get("manifest")
                    model_dir = model_dir or (plan or {}).get("model_dir")
                except Exception as exc:
                    print(f"错误: 无法读取部署记录: {exc}", file=sys.stderr)
                    return 1
        else:
            manifest, model_dir = _resolve_manifest(args)
        report = D.doctor_deployment(plan, manifest=manifest, model_dir=model_dir,
                                     port=getattr(args, "port", None))
        if as_json:
            _print_json(report)
        else:
            print(D.format_doctor(report))
        return 0 if report.get("ok") else 3

    if act == "serve":
        target = getattr(args, "path", None) or out_dir
        try:
            doc = D.load_deployment(target)
            cmd = D.serve_command(target)
        except Exception as exc:
            print(f"错误: {exc}", file=sys.stderr)
            return 1
        env = dict(os.environ)
        env.update({str(k): str(v) for k, v in ((doc.get("plan") or {}).get("serve") or {}).get("env", {}).items()})
        if as_json:
            _print_json({"command": cmd, "env": env, "dry_run": bool(args.dry_run)})
        else:
            print("+ " + " ".join(cmd))
        if args.dry_run:
            return 0
        try:
            return int(subprocess.call(cmd, env=env))
        except KeyboardInterrupt:
            return 130

    if act == "pull":
        url = getattr(args, "url", None)
        dest = getattr(args, "path", None)
        if not url or not dest:
            print("错误: pull 需要 <目标文件> 与 --url <地址>", file=sys.stderr)
            return 2

        def _progress(done: int, total: int) -> None:
            if as_json:
                return
            if total:
                pct = min(100, int(done * 100 / total))
                print(f"\r  {done / 1048576:.1f}/{total / 1048576:.1f} MB ({pct}%)", end="", flush=True)
            else:
                print(f"\r  {done / 1048576:.1f} MB", end="", flush=True)

        try:
            res = D.pull_artifact(url, dest, expected_sha256=getattr(args, "sha256", None), progress=_progress)
            if not as_json:
                print()
            if as_json:
                _print_json(res)
            else:
                print(f"已下载: {res['path']} ({res['bytes']} bytes, sha256={res['sha256']}, 校验={'通过' if res['verified'] else '未要求/未通过'})")
            return 0
        except Exception as exc:
            print(f"\n错误: 下载失败: {exc}", file=sys.stderr)
            return 1

    if act == "verify":
        target = getattr(args, "path", None) or out_dir
        res = D.verify_deployment(target)
        if as_json:
            _print_json(res)
        else:
            print(f"校验 {res['root']}: {'通过' if res['ok'] else '失败'}")
            for e in res.get("errors") or []:
                print(f"  !! {e}")
        return 0 if res["ok"] else 3

    if act == "status":
        target = getattr(args, "path", None) or out_dir
        try:
            doc = D.load_deployment(target)
        except Exception as exc:
            print(f"错误: {exc}", file=sys.stderr)
            return 1
        plan = doc.get("plan") or {}
        summary = {
            "deployment_dir": target,
            "name": plan.get("name"), "version": plan.get("version"),
            "tier": plan.get("tier"), "device": plan.get("device"),
            "service": plan.get("service"),
            "ready": plan.get("ready"),
            "manifest_digest": plan.get("manifest_digest"),
        }
        if as_json:
            _print_json(summary)
        else:
            svc = summary.get("service") or {}
            print(f"部署: {summary['name']} {summary['version']} · 档位 {summary['tier']} / {summary['device']}")
            print(f"  目录: {target}")
            print(f"  服务: {svc.get('base_url')}  健康检查: {svc.get('health')}")
            print(f"  就绪: {'是' if summary['ready'] else '否'} · 清单摘要: {summary['manifest_digest']}")
        return 0

    if act == "uninstall":
        target = getattr(args, "path", None) or out_dir
        res = D.uninstall_deployment(target, purge_model=bool(args.purge))
        if as_json:
            _print_json(res)
        else:
            print(f"卸载 {res['root']}: 移除 {len(res['removed'])} 个文件")
            for f in res["removed"]:
                print(f"  - {f}")
            for e in res["errors"]:
                print(f"  !! {e}")
        return 0 if res["ok"] else 1

    print(f"错误: 未知 deploy 动作 {act}", file=sys.stderr)
    return 2


def register_deploy_subparser(sub) -> None:
    """由 cli.build_parser() 调用，注册 deploy 子命令组。"""
    p = sub.add_parser("deploy", help="自研超模部署引擎（amika-deploy/v1）：manifest/plan/apply/doctor/serve/pull/verify/status/uninstall")
    p.add_argument("action", choices=["manifest", "plan", "apply", "doctor", "serve", "pull", "verify", "status", "uninstall"])
    p.add_argument("path", nargs="?", default=None, help="模型目录 / 清单 JSON / 部署目录 / pull 目标文件")
    p.add_argument("--model-dir", dest="model_dir", default=None, help="模型权重目录")
    p.add_argument("--manifest", default=None, help="已有部署清单 JSON 路径")
    p.add_argument("--out", default=".amika-deploy", help="部署产物目录（默认 .amika-deploy）")
    p.add_argument("--tier", choices=[*D.TIER_ORDER, "auto"], default="auto", help="运行档位（默认按硬件自动选择）")
    p.add_argument("--host", default=None, help="服务监听地址（默认 127.0.0.1）")
    p.add_argument("--port", type=int, default=D.DEFAULT_PORT, help=f"服务端口（默认 {D.DEFAULT_PORT}）")
    p.add_argument("--name", default=D.DEFAULT_NAME, help="部署名称")
    p.add_argument("--version", default=None, help="部署版本标签")
    p.add_argument("--arch", default=None, help="模型架构标签（默认 selflm；P1 权重可传 p1）")
    p.add_argument("--config", default=None, help="传给 amika_ng serve 的 config.json")
    p.add_argument("--url", default=None, help="pull 的下载地址")
    p.add_argument("--sha256", default=None, help="pull 期望的 SHA-256")
    p.add_argument("--dry-run", dest="dry_run", action="store_true", help="serve 只打印命令不启动")
    p.add_argument("--purge", action="store_true", help="uninstall 同时删除清单中的模型文件")
    p.add_argument("--json", action="store_true", help="JSON 输出")
    p.set_defaults(func=cmd_deploy)