"""CLI 成长命令组：``amika-ng growth <status|plan|record>``（东方青龙·龙女学期成长账本）。

动作：
  status  查看当前学期、能力评分、门禁与最近记录
  plan    查看当前学期缺口与下一步自研训练/评测计划
  record  记录一次能力评测（--metrics JSON 或 --metrics-file），满足门禁自动晋级

身份口径：产品实体仅东方青龙（龙女），不称「虚拟学生」，不做第三方人物/项目化身或复刻。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from .selfmodel import growth as G


def _print_json(obj: Any) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2, default=str))


def _read_metrics(args) -> dict[str, Any]:
    metrics: dict[str, Any] = {}
    path = getattr(args, "metrics_file", None)
    if path:
        p = Path(path).expanduser()
        doc = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(doc, dict):
            raise ValueError(f"metrics 文件不是 JSON 对象: {p}")
        metrics.update(doc)
    inline = getattr(args, "metrics", None)
    if inline:
        doc = json.loads(inline)
        if not isinstance(doc, dict):
            raise ValueError("--metrics 必须是 JSON 对象字符串")
        metrics.update(doc)
    return metrics


def _print_status(out: dict[str, Any]) -> None:
    sem = out.get("semester") or {}
    latest = out.get("latest")
    print(f"身份: {out.get('identity', '东方青龙（龙女）')}")
    print(f"学期: {sem.get('id', '?')}（第 {int(out.get('semester_index', 0)) + 1}/{out.get('total_semesters', '?')} 学期）")
    print(f"阶段: {sem.get('label', '')}")
    print(f"历史记录: {len(out.get('history') or [])} 条；能力均分: {out.get('average_score', 0.0)}")
    if latest:
        print(f"最近评测: passed={latest.get('passed')} retention_ratio={latest.get('retention_ratio')} "
              f"missing={[m.get('capability') for m in latest.get('missing', [])]}")
    else:
        print("最近评测: 尚无")


def _print_plan(out: dict[str, Any]) -> None:
    sem = out.get("semester") or {}
    print(f"当前学期: {sem.get('id', '?')} · {sem.get('label', '')}")
    missing = out.get("missing") or []
    print(f"待补能力: {', '.join(missing) if missing else '无'}")
    for i, act in enumerate(out.get("actions") or [], 1):
        print(f"{i}. {act}")
    hint = out.get("curriculum_hint") or {}
    if hint:
        print(f"课程建议: stages={hint.get('stages')} replay_ratio={hint.get('replay_ratio')} "
              f"snapshot_steps={hint.get('snapshot_steps')}")


def _print_record(out: dict[str, Any]) -> None:
    rec = out.get("record") or {}
    print(f"记录完成: passed={rec.get('passed')} retention_ok={rec.get('retention_ok')} "
          f"semester={rec.get('semester_id')}")
    if out.get("advanced_to"):
        print(f"晋级下一学期: {out['advanced_to']}")
    elif out.get("graduated"):
        print("已满足全部学期门禁（毕业）")
    else:
        missing = [m.get("capability") for m in rec.get("missing", [])]
        if missing:
            print(f"未晋级，待补能力: {', '.join(missing)}")


def cmd_growth(args) -> int:
    action = args.action
    store_dir = getattr(args, "store_dir", None)
    as_json = bool(getattr(args, "json", False))
    if action == "status":
        out = G.growth_status(store_dir=store_dir)
        if as_json:
            _print_json(out)
        else:
            _print_status(out)
        return 0
    if action == "plan":
        out = G.growth_plan(store_dir=store_dir)
        if as_json:
            _print_json(out)
        else:
            _print_plan(out)
        return 0
    if action == "record":
        metrics = _read_metrics(args)
        out = G.growth_record(metrics, notes=str(getattr(args, "notes", "") or ""), store_dir=store_dir)
        if as_json:
            _print_json(out)
        else:
            _print_record(out)
        return 0 if out.get("ok") else 1
    if action in ("ingest", "ingest-meta", "ingest-p1"):
        meta_file = getattr(args, "meta_file", None)
        if not meta_file:
            print("错误: ingest-meta 需要 --meta-file <best.meta.json>", file=sys.stderr)
            return 2
        out = G.growth_record_from_meta(meta_file, notes=str(getattr(args, "notes", "") or ""),
                                        store_dir=store_dir)
        if as_json:
            _print_json(out)
        else:
            _print_record(out)
            rec = out.get("record") or {}
            print(f"已自动回填: {out.get('source')} · metrics={rec.get('metrics')}")
        return 0 if out.get("ok") else 1
    raise ValueError(f"未知 growth 动作: {action}")


def register_growth_subparser(sub) -> None:
    """由 cli.build_parser() 调用，注册 growth 子命令组。"""
    p = sub.add_parser("growth", help="成长账本（东方青龙·龙女）：status/plan/record/ingest-meta 学期门禁与自研训练计划")
    p.add_argument("action", choices=["status", "plan", "record", "ingest-meta", "ingest-p1"])
    p.add_argument("--store-dir", dest="store_dir", default=None, help="账本目录（默认 data/growth）")
    p.add_argument("--meta-file", dest="meta_file", default=None, help="训练/评测 meta 文件（自动回填）")
    p.add_argument("--metrics", default=None, help='能力评测 JSON 对象，例如 \'{"creation":0.5,"knowledge":0.45,"retention_ratio":1.05}\'')
    p.add_argument("--metrics-file", dest="metrics_file", default=None, help="能力评测 JSON 文件路径")
    p.add_argument("--notes", default="", help="本次评测备注")
    p.add_argument("--json", action="store_true", help="JSON 输出")
    p.set_defaults(func=cmd_growth)