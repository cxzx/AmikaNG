# -*- coding: utf-8 -*-
"""从线上 10M v3 生成 80M 档候选初始化权重（不覆盖线上）。"""
import json, sys
from pathlib import Path
import numpy as np
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from amika_ng.selfmodel.model import SelfLM
from amika_ng.selfmodel.growth_80m import growth_10m_to_80m_params, save_growth_report, NEW_80M_CFG

def main():
    src = ROOT / "data" / "supermodel" / "model.npz"
    out_dir = ROOT / "data" / "supermodel_80m" / "candidate_init"
    out_dir.mkdir(parents=True, exist_ok=True)
    model = SelfLM.load(src)
    params, report = growth_10m_to_80m_params(model.params, model.cfg, NEW_80M_CFG)
    assert report["params"] == 78_536_448, report["params"]
    cand = out_dir / "model.npz"
    arrs = {k: v.astype(np.float32) for k, v in params.items()}
    meta = dict(NEW_80M_CFG)
    meta["rope_base"] = report["to"]["rope_base"]
    meta.update({"n_kv_heads": 6, "candidate": True, "trained": False,
                 "source": str(src), "note": "10M→80M candidate init only; not accepted"})
    arrs["__meta__"] = np.array(json.dumps(meta, ensure_ascii=False))
    np.savez_compressed(str(cand), **arrs)
    report["candidate_path"] = str(cand)
    report["candidate_bytes"] = cand.stat().st_size
    report_path = ROOT / "data" / "supermodel_80m" / "growth_map_10m_to_80m.json"
    save_growth_report(report, report_path)
    print(json.dumps({"params": report["params"], "candidate": str(cand),
                      "bytes": report["candidate_bytes"], "report": str(report_path)}, ensure_ascii=False))

if __name__ == "__main__":
    main()
