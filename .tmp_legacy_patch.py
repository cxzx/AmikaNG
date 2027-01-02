from pathlib import Path

def patch(path, old, new):
    p = Path(path)
    s = p.read_text(encoding="utf-8")
    if new in s and old not in s:
        return
    assert old in s, f"pattern not found in {path}: {old[:80]!r}"
    p.write_text(s.replace(old, new, 1), encoding="utf-8")

patch("amika_ng/router.py",
'''            elif ptype in ("amika_self", "amika", "amika-self", "selfmodel", "self", "self_model"):
                # Amika 自研小模型（原创实现，纯 NumPy，进程内加载）
                from .selfmodel.backend import SelfModelBackend
                sc = dict(config.get("selfmodel") or {})
                sc.update({k: v for k, v in item.items() if k not in ("type", "name")})
                backends.append(SelfModelBackend(name or str(sc.get("provider_name") or "amika"), sc, full_config=config))''',
'''            elif ptype in ("amika_self", "amika", "amika-self", "selfmodel", "self", "self_model"):
                # 旧 SelfLM/SelfModelBackend（amika-tiny-1）已废弃，不再接线到旧 NumPy Transformer。
                log.warning("跳过已废弃的旧自研后端 provider: %s (%s)", name, ptype)''')

patch("amika_ng/router.py",
'''        # 自研模型自动接线：配置里 selfmodel.enabled=true 且没有显式声明 amika_self provider 时自动追加。
        # 不再有 complement/own/remote 之分：自研模型固定排在链末（它只做测评与训练，
        # 线上主链由第三方/本地算力承担，是否剔除见下方 product_line.self_serving）。
        sc = config.get("selfmodel") or {}
        sup = config.get("supermode") or {}''',
'''        # 旧 selfmodel（SelfLM / amika-tiny-1）已废弃：不再自动接线旧 NumPy Transformer。
        # 自研 LIF 神经元模型走独立训练/推理入口，不在这里回退到旧后端。
        sc = config.get("selfmodel") or {}
        sup = config.get("supermode") or {}''')

patch("amika_ng/router.py",
'''        if isinstance(sc, dict) and sc and sc.get("enabled", True) is not False:
            has_self = any(str(getattr(b, "provider_type", "")) in ("amika_self", "amika_super") for b in backends)
            if not has_self:
                from .selfmodel.backend import SelfModelBackend
                be = SelfModelBackend(str(sc.get("provider_name") or "amika"), sc, full_config=config)
                backends.append(be)''',
'''        if isinstance(sc, dict) and sc and sc.get("enabled", True) is not False:
            log.warning("旧 selfmodel 自动接线已下线（SelfModelBackend 已废弃）；请改用 LIF 神经元模型入口")''')

patch("amika_ng/serve_super.py",
'from .selfmodel.backend import BackendUnavailable, SelfModelBackend',
'''from .backends.base import BackendUnavailable

try:
    # 旧 SelfLM/SelfModelBackend 已废弃；只为旧测试/旧调用提供明确失败，不再加载旧 Transformer。
    from .selfmodel.backend import SelfModelBackend as _LegacySelfModelBackend
except Exception:  # pragma: no cover - 新布局下旧模块不存在
    _LegacySelfModelBackend = None


def _make_legacy_backend(*args, **kwargs):
    if _LegacySelfModelBackend is None:
        raise BackendUnavailable("旧 SelfModelBackend（amika-tiny-1）已废弃并移除；请改用 LIF 神经元模型入口")
    return _LegacySelfModelBackend(*args, **kwargs)''')

patch("amika_ng/serve_super.py",
'    backend: SelfModelBackend = None  # type: ignore[assignment]',
'    backend: object = None  # type: ignore[assignment]')

patch("amika_ng/serve_super.py",
'''    backend = SelfModelBackend(config=sc, store_dir=sc["store_dir"], full_config=cfg)
    t0 = time.time()''',
'''    try:
        backend = _make_legacy_backend(config=sc, store_dir=sc["store_dir"], full_config=cfg)
    except BackendUnavailable as exc:
        sys.stderr.write(f"[amika-super] {exc}\\n")
        return 2
    t0 = time.time()''')

patch("amika_ng/local_deps.py", '    "amika_ng.selfmodel.backend",\n', '')

patch("amika_ng/config.py",
'''    "selfmodel": {
        "enabled": True,                      # Amika 自研小语言模型（原创手写 NumPy Transformer，进程内）
        # 没有 mode / upgrade_logprob / log_escalations：自研模型只由自己作答，不升级给第三方，
        # 判「答得不好」的门槛是 amika_ng/selfmodel/brain.py 里的写死常数 _DEGRADED_LOGPROB。
        "provider_name": "amika",''',
'''    "selfmodel": {
        "enabled": False,                     # 旧 SelfLM（amika-tiny-1）已废弃；自研 LIF 神经元模型走独立训练/推理入口
        "provider_name": "amika",''')

print("legacy selfmodel wiring cleaned")
