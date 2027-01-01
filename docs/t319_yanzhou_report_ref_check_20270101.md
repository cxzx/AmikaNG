# T319：砚舟 git_dirty 巡检报告引用缺失处置记录

来源：docs/DUTY-20261231-yanzhou_diagnose.md 引用了 `team/reports/duty-20261231-yanzhou-git_dirty.json`，自检发现该文件不存在（引用行在 L2 快照截断部分，具体行号待核实）。

## 处置路径（选定：补出文件，不改文档）

该 JSON 是探针报告产物，来源文档明确探针已落成可复算脚本 `scripts/duty_probe_git_dirty.py`（覆盖 D:\AmikaNG + 5 个拆分仓的 `git status --porcelain`，输出含 branch/HEAD/分类明细）。因此**重跑探针即可补出真实报告**，不手写 JSON（伪造实测数据违反「只记录实测值」口径）。

## 命令（等价 Test-Path 校验 + 缺失时补出）

```powershell
Test-Path "team\reports\duty-20261231-yanzhou-git_dirty.json"
python scripts\check_ref_yanzhou_gitdirty_report.py            # 只检查
python scripts\check_ref_yanzhou_gitdirty_report.py --regen    # 缺失时重跑探针补出
