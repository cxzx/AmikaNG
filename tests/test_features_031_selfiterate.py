"""0.31.0 自我完善维护与自我版本升级迭代功能测试。"""
import shutil
from pathlib import Path
from amika_ng import selfiterate as si


def test_semver():
    assert si.parse_semver("0.31.0") == (0, 31, 0)
    assert si.bump_semver("0.31.0", "patch") == "0.31.1"
    assert si.bump_semver("0.31.0", "minor") == "0.32.0"
    assert si.bump_semver("0.31.0", "major") == "1.0.0"


def test_iteration_preview_apply_rollback(tmp_path):
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    shutil.copy2(Path(si.__file__).with_name("__init__.py"), pkg / "__init__.py")
    old = si._pkg_root
    si._pkg_root = lambda: pkg
    cfg = {"state_dir": str(tmp_path / "state")}
    try:
        st = si.iteration_status(cfg)
        assert st["ok"] and st["version"]
        plan = si.plan_iteration(cfg, bump="minor", note="test")
        assert plan["ok"] and plan["preview"]
        before = si._read_version(pkg / "__init__.py")
        preview = si.apply_iteration(cfg, bump="minor", note="preview", refresh_golden=False)
        assert preview["preview"] and not preview["applied"]
        assert si._read_version(pkg / "__init__.py") == before
        res = si.apply_iteration(cfg, bump="minor", note="apply", apply=True, confirm=True,
                                 refresh_golden=False)
        assert res["ok"] and res["applied"]
        assert si._read_version(pkg / "__init__.py") == plan["next"]
        rb = si.rollback_iteration(cfg, confirm=True, refresh_golden=False)
        assert rb["ok"] and rb["rolled_back"]
        assert si._read_version(pkg / "__init__.py") == before
    finally:
        si._pkg_root = old


def test_requires_confirmation(tmp_path):
    cfg = {"state_dir": str(tmp_path / "state")}
    r = si.apply_iteration(cfg, bump="patch", apply=True, confirm=False, refresh_golden=False)
    assert r["ok"] and r.get("preview")
    assert not r.get("applied")
